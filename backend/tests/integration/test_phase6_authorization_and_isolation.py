"""Authorization, RBAC, publication isolation, and SQLi defense tests for Phase 6."""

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


def test_phase6_rbac_draft_visibility_publication_cross_tenant_and_sqli(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner:
            ws_a = owner.post("/api/v1/workspaces", json={"name": "P6 Sec WS A"}).json()
            ws_b = owner.post("/api/v1/workspaces", json={"name": "P6 Sec WS B"}).json()

            proj_a = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects", json={"name": "P6 Sec Proj A"}
            ).json()
            proj_b = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/projects", json={"name": "P6 Sec Proj B"}
            ).json()

            admin_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p6admin@a.com", "full_name": "Admin A"},
            ).json()
            editor_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p6editor@a.com", "full_name": "Editor A"},
            ).json()
            viewer_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p6viewer@a.com", "full_name": "Viewer A"},
            ).json()
            outsider_u = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/members",
                json={"email": "p6outsider@b.com", "full_name": "Outsider B"},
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

            # Dataset with SQL syntax column name
            up_a = owner.post(
                f"/api/v1/projects/{proj_a['id']}/datasets/upload",
                data={"name": "Sec DS A"},
                files={
                    "file": (
                        "sec_a.csv",
                        io.BytesIO(b'dept"; DROP TABLE dashboards; --,amt\nEng,10\nSales,20\n'),
                        "text/csv",
                    )
                },
            ).json()
            up_b = owner.post(
                f"/api/v1/projects/{proj_b['id']}/datasets/upload",
                data={"name": "Sec DS B"},
                files={"file": ("sec_b.csv", io.BytesIO(b"k,v\nX,5\n"), "text/csv")},
            ).json()

            ds_a, ver_a = up_a["dataset"]["id"], up_a["version"]["id"]
            ds_b, ver_b = up_b["dataset"]["id"], up_b["version"]["id"]
            pa_id, pb_id = proj_a["id"], proj_b["id"]

        # 1. EDITOR can create, generate, preview, edit widgets, duplicate (cannot publish)
        with _as_user(app, "p6editor@a.com") as editor:
            gen_ed = editor.post(
                f"/api/v1/projects/{pa_id}/dashboards/generate",
                json={"dataset_id": ds_a, "dataset_version_id": ver_a, "name": "Editor Draft"},
            )
            assert gen_ed.status_code == 201
            draft_dash_id = gen_ed.json()["id"]
            draft_widget_id = gen_ed.json()["widgets"][0]["id"]

            # SQLi column inside bar chart widget works cleanly via quote_ident
            sqli_w = editor.post(
                f"/api/v1/dashboards/{draft_dash_id}/widgets",
                json={
                    "title": "Malicious Identifier Bar",
                    "widget_type": "chart",
                    "chart_type": "bar",
                    "position_x": 0,
                    "position_y": 15,
                    "width": 6,
                    "height": 4,
                    "data_source": {
                        "dataset_id": ds_a,
                        "dataset_version_id": ver_a,
                        "allowed_filter_columns": ['dept"; DROP TABLE dashboards; --'],
                    },
                    "configuration": {
                        "dimension_column": 'dept"; DROP TABLE dashboards; --',
                        "measures": [{"column": "amt", "function": "SUM"}],
                    },
                },
            )
            assert sqli_w.status_code == 201
            assert (
                editor.get(
                    f"/api/v1/dashboards/{draft_dash_id}/widgets/{sqli_w.json()['id']}/data"
                ).status_code
                == 200
            )

            # Editor CANNOT publish or archive
            assert editor.post(f"/api/v1/dashboards/{draft_dash_id}/publish").status_code == 403
            assert editor.post(f"/api/v1/dashboards/{draft_dash_id}/archive").status_code == 403

            # Excessive widget list rejected (> 24)
            too_many = [
                {
                    "title": f"W{i}",
                    "widget_type": "text",
                    "position_x": 0,
                    "position_y": i * 2,
                    "width": 3,
                    "height": 2,
                    "configuration": {"content": "ok"},
                }
                for i in range(25)
            ]
            assert (
                editor.post(
                    f"/api/v1/projects/{pa_id}/dashboards",
                    json={"name": "Too Big", "widgets": too_many},
                ).status_code
                == 422
            )

        # 2. VIEWER cannot access drafts/revisions or call mutating dashboard endpoints
        with _as_user(app, "p6viewer@a.com") as viewer:
            assert viewer.get(f"/api/v1/projects/{pa_id}/dashboards").json()["items"] == []
            assert viewer.get(f"/api/v1/dashboards/{draft_dash_id}").status_code == 403
            assert viewer.get(f"/api/v1/dashboards/{draft_dash_id}/revisions").status_code == 403
            assert (
                viewer.get(
                    f"/api/v1/dashboards/{draft_dash_id}/widgets/{draft_widget_id}/data"
                ).status_code
                == 403
            )
            assert (
                viewer.post(
                    f"/api/v1/projects/{pa_id}/dashboards/recommend",
                    json={"dataset_id": ds_a, "dataset_version_id": ver_a},
                ).status_code
                == 403
            )
            assert (
                viewer.post(
                    f"/api/v1/projects/{pa_id}/dashboards/generate",
                    json={"dataset_id": ds_a, "dataset_version_id": ver_a, "name": "VGen"},
                ).status_code
                == 403
            )

        # 3. ADMIN publishes dashboard; VIEWER sees immutable published snapshot after draft edit
        with _as_user(app, "p6admin@a.com") as admin:
            pub = admin.post(f"/api/v1/dashboards/{draft_dash_id}/publish")
            assert pub.status_code == 200

            # Cross-workspace dataset inside widget source rejected
            cross_src = admin.post(
                f"/api/v1/dashboards/{draft_dash_id}/widgets",
                json={
                    "title": "Cross Tenant Widget",
                    "widget_type": "kpi",
                    "position_x": 0,
                    "position_y": 25,
                    "width": 3,
                    "height": 2,
                    "data_source": {"dataset_id": ds_b, "dataset_version_id": ver_b},
                    "configuration": {"metric": {"column": "v", "function": "SUM"}},
                },
            )
            assert cross_src.status_code == 403

            # Draft edit added AFTER publish: Viewer must NOT see it until next publish
            post_pub_w = admin.post(
                f"/api/v1/dashboards/{draft_dash_id}/widgets",
                json={
                    "title": "Unpublished Draft Widget",
                    "widget_type": "text",
                    "position_x": 6,
                    "position_y": 25,
                    "width": 3,
                    "height": 2,
                    "configuration": {"content": "Secret draft text"},
                },
            ).json()

        with _as_user(app, "p6viewer@a.com") as viewer:
            listed = viewer.get(f"/api/v1/projects/{pa_id}/dashboards").json()["items"]
            assert len(listed) == 1
            v_dash = viewer.get(f"/api/v1/dashboards/{draft_dash_id}")
            assert v_dash.status_code == 200
            assert v_dash.json()["serving_snapshot"] == "published"
            assert all(w["id"] != post_pub_w["id"] for w in v_dash.json()["widgets"])
            assert (
                viewer.get(
                    f"/api/v1/dashboards/{draft_dash_id}/widgets/{draft_widget_id}/data"
                ).status_code
                == 200
            )
            # Draft-only widget unreachable to Viewer
            assert (
                viewer.get(
                    f"/api/v1/dashboards/{draft_dash_id}/widgets/{post_pub_w['id']}/data"
                ).status_code
                == 404
            )
            assert viewer.post(f"/api/v1/dashboards/{draft_dash_id}/archive").status_code == 403

        # 4. Cross-workspace / cross-project isolation for Outsider B + cross-dashboard widget IDOR
        with _as_user(app, "p6outsider@b.com") as outsider:
            assert outsider.get(f"/api/v1/dashboards/{draft_dash_id}").status_code == 403
            assert (
                outsider.get(
                    f"/api/v1/dashboards/{draft_dash_id}/widgets/{draft_widget_id}/data"
                ).status_code
                == 403
            )
            own_dash = outsider.post(
                f"/api/v1/projects/{pb_id}/dashboards",
                json={"name": "Workspace B Board"},
            ).json()
            assert (
                outsider.get(
                    f"/api/v1/dashboards/{own_dash['id']}/widgets/{draft_widget_id}/data"
                ).status_code
                == 404
            )
    finally:
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()
