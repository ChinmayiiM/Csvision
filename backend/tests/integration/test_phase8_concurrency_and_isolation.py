"""Concurrency, RBAC permission matrix, deletion block & tenant isolation tests for Phase 8."""

from __future__ import annotations

import io
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from app.api.deps import get_current_actor
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.repositories.user_repository import UserRepository
from app.services.permission_service import ActorIdentity
from fastapi.testclient import TestClient

from tests.conftest import drop_all_tables


@contextmanager
def _as_user(app, email: str) -> Generator[TestClient, None, None]:
    with app.state.session_factory() as db:
        user = UserRepository.get_by_email(db, email)
        assert user is not None
        actor = ActorIdentity(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            status=user.status,
            auth_mode="development_fixed",
        )
    previous = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: actor
    try:
        with TestClient(app) as client:
            yield client
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = previous


def test_phase8_concurrent_transitions_and_stale_revision_locks(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as c:
            ws = c.post("/api/v1/workspaces", json={"name": "P8 Conc WS"}).json()
            proj = c.post(
                f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P8 Conc Proj"}
            ).json()
            u1 = c.post(
                f"/api/v1/projects/{proj['id']}/datasets/upload",
                data={"name": "Conc DS"},
                files={"file": ("c1.csv", io.BytesIO(b"k,v\nA,1\n"), "text/csv")},
            ).json()
            ds_id, v1_id = u1["dataset"]["id"], u1["version"]["id"]
            u2 = c.post(
                f"/api/v1/projects/{proj['id']}/datasets/upload",
                data={"dataset_id": ds_id},
                files={"file": ("c2.csv", io.BytesIO(b"k,v\nA,2\n"), "text/csv")},
            ).json()
            v2_id = u2["version"]["id"]

            # Stale expected_lifecycle_revision rejected cleanly
            assert (
                c.post(
                    f"/api/v1/datasets/{ds_id}/versions/{v1_id}/promote",
                    json={"expected_lifecycle_revision": 99},
                ).status_code
                == 409
            )

            # Concurrent promotions with identical expected_lifecycle_revision=1:
            # At most one wins atomically; DB preserves exactly ONE active version!
            def _race(ver_id: str) -> int:
                with TestClient(app) as tc:
                    return tc.post(
                        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/promote",
                        json={"expected_lifecycle_revision": 1},
                    ).status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(_race, v1_id)
                f2 = pool.submit(_race, v2_id)
                codes = sorted([f1.result(), f2.result()])
            assert codes == [200, 409]

            active_state = c.get(f"/api/v1/datasets/{ds_id}/active-version").json()
            assert active_state["has_active_version"] is True
            all_vers = c.get(f"/api/v1/datasets/{ds_id}/versions").json()["items"]
            assert sum(1 for v in all_vers if v["lifecycle_status"] == "ACTIVE") == 1
    finally:
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()


def test_phase8_rbac_cross_tenant_isolation_and_deletion_blocking(
    test_settings: Settings,
) -> None:
    app = create_app(
        settings_override=test_settings.model_copy(
            update={"DATASET_ALLOW_DESTRUCTIVE_DELETE": True}
        )
    )
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner:
            ws_a = owner.post("/api/v1/workspaces", json={"name": "P8 Sec WS A"}).json()
            ws_b = owner.post("/api/v1/workspaces", json={"name": "P8 Sec WS B"}).json()

            pa = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects", json={"name": "P8 Proj A"}
            ).json()
            pb = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/projects", json={"name": "P8 Proj B"}
            ).json()

            adm_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p8admin@a.com", "full_name": "P8 Admin"},
            ).json()
            ed_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p8editor@a.com", "full_name": "P8 Editor"},
            ).json()
            vw_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p8viewer@a.com", "full_name": "P8 Viewer"},
            ).json()
            out_u = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/members",
                json={"email": "p8out@b.com", "full_name": "P8 Outsider"},
            ).json()

            owner.post(
                f"/api/v1/projects/{pa['id']}/members",
                json={"user_id": adm_u["user_id"], "role": "ADMIN"},
            )
            owner.post(
                f"/api/v1/projects/{pa['id']}/members",
                json={"user_id": ed_u["user_id"], "role": "EDITOR"},
            )
            owner.post(
                f"/api/v1/projects/{pa['id']}/members",
                json={"user_id": vw_u["user_id"], "role": "VIEWER"},
            )
            owner.post(
                f"/api/v1/projects/{pb['id']}/members",
                json={"user_id": out_u["user_id"], "role": "ADMIN"},
            )

            up_a1 = owner.post(
                f"/api/v1/projects/{pa['id']}/datasets/upload",
                data={"name": "DS A"},
                files={"file": ("a1.csv", io.BytesIO(b"k,v\nX,10\n"), "text/csv")},
            ).json()
            ds_a, ver_a1 = up_a1["dataset"]["id"], up_a1["version"]["id"]
            up_a2 = owner.post(
                f"/api/v1/projects/{pa['id']}/datasets/upload",
                data={"dataset_id": ds_a},
                files={"file": ("a2.csv", io.BytesIO(b"k,v\nX,20\n"), "text/csv")},
            ).json()
            ver_a2 = up_a2["version"]["id"]

            up_b = owner.post(
                f"/api/v1/projects/{pb['id']}/datasets/upload",
                data={"name": "DS B"},
                files={"file": ("b1.csv", io.BytesIO(b"k,v\nY,30\n"), "text/csv")},
            ).json()
            ds_b, ver_b = up_b["dataset"]["id"], up_b["version"]["id"]

            # Create a SECRET DRAFT dashboard + a PUBLISHED dashboard in Project A
            draft_dash = owner.post(
                f"/api/v1/projects/{pa['id']}/dashboards",
                json={
                    "name": "Confidential Draft Roadmap",
                    "widgets": [
                        {
                            "title": "Secret Draft KPI",
                            "widget_type": "kpi",
                            "position_x": 0,
                            "position_y": 0,
                            "width": 4,
                            "height": 2,
                            "data_source": {"dataset_id": ds_a, "dataset_version_id": ver_a1},
                            "configuration": {"metric": {"column": "v", "function": "SUM"}},
                        }
                    ],
                },
            ).json()
            pub_dash = owner.post(
                f"/api/v1/projects/{pa['id']}/dashboards",
                json={
                    "name": "Public Project KPI",
                    "widgets": [
                        {
                            "title": "V1 Sum",
                            "widget_type": "kpi",
                            "position_x": 0,
                            "position_y": 0,
                            "width": 4,
                            "height": 2,
                            "data_source": {"dataset_id": ds_a, "dataset_version_id": ver_a1},
                            "configuration": {"metric": {"column": "v", "function": "SUM"}},
                        }
                    ],
                },
            ).json()
            owner.post(f"/api/v1/dashboards/{pub_dash['id']}/publish")

        # 1. EDITOR: read/compare/lineage/dependencies/audit/rebind ok; mutations denied
        with _as_user(app, "p8editor@a.com") as editor:
            assert editor.get(f"/api/v1/datasets/{ds_a}/versions").status_code == 200
            assert (
                editor.get(
                    f"/api/v1/datasets/{ds_a}/versions/compare"
                    f"?source_version_id={ver_a1}&target_version_id={ver_a2}"
                ).status_code
                == 200
            )
            assert editor.get(f"/api/v1/datasets/{ds_a}/lifecycle-events").status_code == 200
            assert (
                editor.post(
                    f"/api/v1/dashboards/{draft_dash['id']}/rebind-sources",
                    json={"dataset_id": ds_a, "target_version_id": ver_a2},
                ).status_code
                == 200
            )

            assert (
                editor.post(
                    f"/api/v1/datasets/{ds_a}/versions/{ver_a1}/promote", json={}
                ).status_code
                == 403
            )
            assert (
                editor.post(
                    f"/api/v1/datasets/{ds_a}/rollback", json={"target_version_id": ver_a1}
                ).status_code
                == 403
            )
            assert editor.post(f"/api/v1/datasets/{ds_a}/archive", json={}).status_code == 403
            assert editor.post(f"/api/v1/datasets/{ds_a}/restore", json={}).status_code == 403
            assert editor.delete(f"/api/v1/datasets/{ds_a}").status_code == 403

        # 2. VIEWER: read endpoints ONLY, draft names hidden, mutations & audit denied
        with _as_user(app, "p8viewer@a.com") as viewer:
            assert viewer.get(f"/api/v1/datasets/{ds_a}/versions").status_code == 200
            assert viewer.get(f"/api/v1/datasets/{ds_a}/active-version").status_code == 200
            deps_v = viewer.get(f"/api/v1/datasets/{ds_a}/dependencies")
            assert deps_v.status_code == 200
            assert "Confidential Draft Roadmap" not in deps_v.text
            assert deps_v.json()["redacted_draft_dashboards_count"] == 1
            assert len(deps_v.json()["published_dashboard_revisions"]) == 1

            lin_v = viewer.get(f"/api/v1/datasets/{ds_a}/versions/{ver_a2}/lineage")
            assert lin_v.status_code == 200
            assert "Confidential Draft Roadmap" not in lin_v.text
            assert lin_v.json()["redacted_draft_widget_count"] == 1

            assert viewer.get(f"/api/v1/datasets/{ds_a}/lifecycle-events").status_code == 403
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{draft_dash['id']}/rebind-sources",
                    json={"dataset_id": ds_a, "target_version_id": ver_a1},
                ).status_code
                == 403
            )
            assert (
                viewer.post(
                    f"/api/v1/datasets/{ds_a}/versions/{ver_a1}/promote", json={}
                ).status_code
                == 403
            )
            assert viewer.delete(f"/api/v1/datasets/{ds_a}").status_code == 403

        # 3. ADMIN promotes and sees deletion blocked with audit log when enabled
        with _as_user(app, "p8admin@a.com") as admin:
            assert (
                admin.post(
                    f"/api/v1/datasets/{ds_a}/versions/{ver_a1}/promote", json={}
                ).status_code
                == 200
            )
            del_blk = admin.delete(f"/api/v1/datasets/{ds_a}")
            assert del_blk.status_code == 409
            assert del_blk.json()["error"]["details"]["code"] == "DATASET_HAS_DEPENDENCIES"
            evts = admin.get(
                f"/api/v1/datasets/{ds_a}/lifecycle-events?event_type=DATASET_DELETION_BLOCKED"
            ).json()
            assert evts["meta"]["total"] == 1

        # 4. Cross-workspace / foreign-version IDOR blocked cleanly
        with _as_user(app, "p8out@b.com") as outsider:
            assert outsider.get(f"/api/v1/datasets/{ds_a}/active-version").status_code == 403
            assert (
                outsider.get(
                    f"/api/v1/datasets/{ds_a}/versions/compare"
                    f"?source_version_id={ver_a1}&target_version_id={ver_a2}"
                ).status_code
                == 403
            )
            assert (
                outsider.get(
                    f"/api/v1/datasets/{ds_b}/versions/compare"
                    f"?source_version_id={ver_b}&target_version_id={ver_a1}"
                ).status_code
                == 404
            )
            assert (
                outsider.post(
                    f"/api/v1/datasets/{ds_a}/versions/{ver_a1}/promote", json={}
                ).status_code
                == 403
            )
            assert outsider.post(f"/api/v1/datasets/{ds_a}/archive", json={}).status_code == 403
            assert (
                outsider.post(
                    f"/api/v1/dashboards/{draft_dash['id']}/rebind-sources",
                    json={"dataset_id": ds_a, "target_version_id": ver_a1},
                ).status_code
                == 403
            )
            assert outsider.get(f"/api/v1/datasets/{ds_b}/active-version").status_code == 200
    finally:
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()
