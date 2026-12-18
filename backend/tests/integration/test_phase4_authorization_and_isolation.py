"""Authorization and cross-tenant isolation tests for Phase 4 profiling & cleaning APIs."""

from __future__ import annotations

import io
from collections.abc import Generator
from contextlib import contextmanager

from app.api.deps import get_current_actor
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.repositories.user_repository import UserRepository
from app.services.permission_service import ActorIdentity
from fastapi.testclient import TestClient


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


def test_phase4_rbac_viewer_restrictions_and_cross_tenant_isolation(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner:
            ws_a = owner.post("/api/v1/workspaces", json={"name": "P4 WS A"}).json()
            ws_b = owner.post("/api/v1/workspaces", json={"name": "P4 WS B"}).json()

            proj_a = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects", json={"name": "P4 Proj A"}
            ).json()
            proj_b = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/projects", json={"name": "P4 Proj B"}
            ).json()

            admin_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p4admin@a.com", "full_name": "Admin A"},
            ).json()
            editor_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p4editor@a.com", "full_name": "Editor A"},
            ).json()
            viewer_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p4viewer@a.com", "full_name": "Viewer A"},
            ).json()
            outsider_u = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/members",
                json={"email": "p4outsider@b.com", "full_name": "Outsider B"},
            ).json()

            owner.post(
                f"/api/v1/projects/{proj_a['id']}/members",
                json={"user_id": admin_u["user_id"], "role": "ADMIN"},
            )
            owner.post(
                f"/api/v1/projects/{proj_a['id']}/members",
                json={"user_id": editor_u["user_id"], "role": "EDITOR"},
            )
            owner.post(
                f"/api/v1/projects/{proj_a['id']}/members",
                json={"user_id": viewer_u["user_id"], "role": "VIEWER"},
            )
            owner.post(
                f"/api/v1/projects/{proj_b['id']}/members",
                json={"user_id": outsider_u["user_id"], "role": "ADMIN"},
            )

            up_a1 = owner.post(
                f"/api/v1/projects/{proj_a['id']}/datasets/upload",
                data={"name": "Dataset A1"},
                files={"file": ("a1.csv", io.BytesIO(b"k,v\n1, x \n2,y\n"), "text/csv")},
            ).json()
            up_a2 = owner.post(
                f"/api/v1/projects/{proj_a['id']}/datasets/upload",
                data={"name": "Dataset A2"},
                files={"file": ("a2.csv", io.BytesIO(b"k,v\n10,z\n"), "text/csv")},
            ).json()

        ds_a1_id = up_a1["dataset"]["id"]
        ver_a1_id = up_a1["version"]["id"]
        ds_a2_id = up_a2["dataset"]["id"]
        ver_a2_id = up_a2["version"]["id"]

        # EDITOR can profile, preview, apply (and trigger a FAILED run too)
        with _as_user(app, "p4editor@a.com") as editor_client:
            assert (
                editor_client.post(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/profile"
                ).status_code
                == 200
            )
            assert (
                editor_client.post(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/cleaning/preview",
                    json={"operations": [{"op": "trim_whitespace"}]},
                ).status_code
                == 200
            )
            ok_run = editor_client.post(
                f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/cleaning/apply",
                json={"operations": [{"op": "trim_whitespace"}]},
            )
            assert ok_run.status_code == 201
            ok_run_id = ok_run.json()["id"]

            fail_run = editor_client.post(
                f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/cleaning/apply",
                json={
                    "operations": [
                        {
                            "op": "cast_column_type",
                            "column": "v",
                            "target_type": "INTEGER",
                            "mode": "strict",
                        }
                    ]
                },
            )
            assert fail_run.status_code == 422
            fail_run_id = fail_run.json()["error"]["details"]["run_id"]

        # ADMIN can inspect runs, quality, profile, and run cleaning
        with _as_user(app, "p4admin@a.com") as admin_client:
            assert (
                admin_client.get(f"/api/v1/datasets/{ds_a1_id}/cleaning-runs").json()["meta"][
                    "total"
                ]
                == 2
            )
            # Cross-dataset version & run mismatches rejected with 404
            assert (
                admin_client.get(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a2_id}/profile"
                ).status_code
                == 404
            )
            assert (
                admin_client.get(
                    f"/api/v1/datasets/{ds_a2_id}/cleaning-runs/{ok_run_id}"
                ).status_code
                == 404
            )

        # VIEWER can inspect profile, quality, and COMPLETED runs only; denied mutations/FAILED runs
        with _as_user(app, "p4viewer@a.com") as viewer_client:
            assert (
                viewer_client.get(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/profile"
                ).status_code
                == 200
            )
            assert (
                viewer_client.get(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/quality"
                ).status_code
                == 200
            )
            assert (
                viewer_client.get(
                    f"/api/v1/datasets/{ds_a1_id}/cleaning-runs/{ok_run_id}/summary"
                ).status_code
                == 200
            )
            runs_for_viewer = viewer_client.get(f"/api/v1/datasets/{ds_a1_id}/cleaning-runs").json()
            assert runs_for_viewer["meta"]["total"] == 1
            assert runs_for_viewer["items"][0]["id"] == ok_run_id

            assert (
                viewer_client.get(
                    f"/api/v1/datasets/{ds_a1_id}/cleaning-runs/{fail_run_id}"
                ).status_code
                == 403
            )
            assert (
                viewer_client.post(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/profile"
                ).status_code
                == 403
            )
            assert (
                viewer_client.post(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/cleaning/preview",
                    json={"operations": [{"op": "trim_whitespace"}]},
                ).status_code
                == 403
            )
            assert (
                viewer_client.post(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/cleaning/apply",
                    json={"operations": [{"op": "trim_whitespace"}]},
                ).status_code
                == 403
            )

        # Cross-workspace outsider blocked on all Phase 4 endpoints
        with _as_user(app, "p4outsider@b.com") as outsider_client:
            assert (
                outsider_client.get(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/profile"
                ).status_code
                == 403
            )
            assert (
                outsider_client.get(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/quality"
                ).status_code
                == 403
            )
            assert (
                outsider_client.post(
                    f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}/cleaning/preview",
                    json={"operations": [{"op": "trim_whitespace"}]},
                ).status_code
                == 403
            )
            assert (
                outsider_client.get(
                    f"/api/v1/datasets/{ds_a1_id}/cleaning-runs/{ok_run_id}"
                ).status_code
                == 403
            )
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()
