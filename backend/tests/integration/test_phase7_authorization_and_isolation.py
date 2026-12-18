"""Authorization, RBAC, snapshot isolation & IDOR tests for Phase 7 APIs."""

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


def test_phase7_rbac_isolation_and_published_snapshot_enforcement(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner:
            ws_a = owner.post("/api/v1/workspaces", json={"name": "P7 Sec WS A"}).json()
            ws_b = owner.post("/api/v1/workspaces", json={"name": "P7 Sec WS B"}).json()

            proj_a = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects", json={"name": "P7 Sec Proj A"}
            ).json()
            proj_b = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/projects", json={"name": "P7 Sec Proj B"}
            ).json()

            admin_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p7admin@a.com", "full_name": "P7 Admin"},
            ).json()
            editor_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p7editor@a.com", "full_name": "P7 Editor"},
            ).json()
            viewer_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p7viewer@a.com", "full_name": "P7 Viewer"},
            ).json()
            outsider_u = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/members",
                json={"email": "p7outsider@b.com", "full_name": "P7 Outsider"},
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

            up_a = owner.post(
                f"/api/v1/projects/{proj_a['id']}/datasets/upload",
                data={"name": "P7 Sec DS A"},
                files={
                    "file": (
                        "sec_a.csv",
                        io.BytesIO(b"cat,amt\nAlpha,10\nBeta,20\n"),
                        "text/csv",
                    )
                },
            ).json()
            up_b = owner.post(
                f"/api/v1/projects/{proj_b['id']}/datasets/upload",
                data={"name": "P7 Sec DS B"},
                files={
                    "file": (
                        "sec_b.csv",
                        io.BytesIO(b"cat,amt\nGamma,30\n"),
                        "text/csv",
                    )
                },
            ).json()
            ds_a, ver_a = up_a["dataset"]["id"], up_a["version"]["id"]
            ds_b, ver_b = up_b["dataset"]["id"], up_b["version"]["id"]
            pa_id, pb_id = proj_a["id"], proj_b["id"]

        # 1. EDITOR inspects metadata and customizes draft layout/theme/interactions (no publish)
        with _as_user(app, "p7editor@a.com") as editor:
            assert (
                editor.get(f"/api/v1/projects/{pa_id}/dashboard-builder/metadata").status_code
                == 200
            )
            assert (
                editor.get(f"/api/v1/datasets/{ds_a}/versions/{ver_a}/dashboard-fields").status_code
                == 200
            )
            dash = editor.post(
                f"/api/v1/projects/{pa_id}/dashboards",
                json={
                    "name": "Editor Customized Dash",
                    "widgets": [
                        {
                            "title": "Bar A",
                            "widget_type": "chart",
                            "chart_type": "bar",
                            "position_x": 0,
                            "position_y": 0,
                            "width": 6,
                            "height": 4,
                            "data_source": {
                                "dataset_id": ds_a,
                                "dataset_version_id": ver_a,
                                "allowed_filter_columns": ["cat"],
                            },
                            "configuration": {
                                "dimension_column": "cat",
                                "measures": [{"column": "amt", "function": "SUM"}],
                            },
                        },
                        {
                            "title": "KPI A",
                            "widget_type": "kpi",
                            "position_x": 6,
                            "position_y": 0,
                            "width": 4,
                            "height": 2,
                            "data_source": {
                                "dataset_id": ds_a,
                                "dataset_version_id": ver_a,
                                "allowed_filter_columns": ["cat"],
                            },
                            "configuration": {"metric": {"column": "amt", "function": "SUM"}},
                        },
                    ],
                },
            )
            assert dash.status_code == 201
            dash_id = dash.json()["id"]
            w_bar, w_kpi = dash.json()["widgets"][0]["id"], dash.json()["widgets"][1]["id"]

            # Editor customizes theme, layout & interactions cleanly
            assert (
                editor.post(
                    f"/api/v1/dashboards/{dash_id}/theme/apply-preset",
                    json={"preset": "professional", "mode": "light"},
                ).status_code
                == 200
            )
            assert (
                editor.put(
                    f"/api/v1/dashboards/{dash_id}/interactions",
                    json={
                        "interactions": [
                            {
                                "interaction_id": "pub_filter",
                                "label": "Filter KPI",
                                "source_widget_id": w_bar,
                                "operation": "filter",
                                "source_field": "cat",
                                "targets": [{"target_widget_id": w_kpi, "target_column": "cat"}],
                            }
                        ]
                    },
                ).status_code
                == 200
            )

            # Cross-project dataset filter mapping rejected cleanly
            cross_flt = editor.post(
                f"/api/v1/dashboards/{dash_id}/filters/validate",
                json=[
                    {
                        "filter_id": "idor_flt",
                        "label": "IDOR",
                        "operator": "equals",
                        "mappings": [{"dataset_id": ds_b, "column": "cat"}],
                    }
                ],
            )
            assert cross_flt.status_code == 200
            assert cross_flt.json()["valid"] is False

            # Editor CANNOT publish
            assert editor.post(f"/api/v1/dashboards/{dash_id}/publish").status_code == 403

        # 2. VIEWER denied all customization/validation/preview/draft endpoints on unpublished draft
        with _as_user(app, "p7viewer@a.com") as viewer:
            assert (
                viewer.get(f"/api/v1/projects/{pa_id}/dashboard-builder/metadata").status_code
                == 200
            )
            assert (
                viewer.get(f"/api/v1/datasets/{ds_a}/versions/{ver_a}/dashboard-fields").status_code
                == 200
            )
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{dash_id}/configuration/validate", json={}
                ).status_code
                == 403
            )
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{dash_id}/configuration/preview", json={}
                ).status_code
                == 403
            )
            assert (
                viewer.patch(f"/api/v1/dashboards/{dash_id}/configuration", json={}).status_code
                == 403
            )
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{dash_id}/layout/validate",
                    json={"layout_config": {}},
                ).status_code
                == 403
            )
            assert (
                viewer.put(
                    f"/api/v1/dashboards/{dash_id}/layout",
                    json={"layout_config": {}},
                ).status_code
                == 403
            )
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{dash_id}/theme/apply-preset",
                    json={"preset": "minimal"},
                ).status_code
                == 403
            )
            assert (
                viewer.post(f"/api/v1/dashboards/{dash_id}/filters/validate", json=[]).status_code
                == 403
            )
            assert (
                viewer.put(
                    f"/api/v1/dashboards/{dash_id}/interactions",
                    json={"interactions": []},
                ).status_code
                == 403
            )
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{dash_id}/interactions/execute",
                    json={
                        "interaction_id": "pub_filter",
                        "source_widget_id": w_bar,
                        "selected_value": "Alpha",
                    },
                ).status_code
                == 403
            )

        # 3. ADMIN publishes dashboard; post-publish draft edits stay hidden from VIEWER
        with _as_user(app, "p7admin@a.com") as admin:
            assert admin.post(f"/api/v1/dashboards/{dash_id}/publish").status_code == 200
            assert (
                admin.patch(
                    f"/api/v1/dashboards/{dash_id}/configuration",
                    json={
                        "theme_config": {"preset": "compact", "mode": "dark"},
                        "interactions": [],
                    },
                ).status_code
                == 200
            )

        with _as_user(app, "p7viewer@a.com") as viewer:
            pub_detail = viewer.get(f"/api/v1/dashboards/{dash_id}")
            assert pub_detail.status_code == 200
            assert pub_detail.json()["theme_config"]["preset"] == "professional"
            assert len(pub_detail.json()["interactions"]) == 1

            # Viewer can execute PUBLISHED interaction even after draft removed it!
            v_exec = viewer.post(
                f"/api/v1/dashboards/{dash_id}/interactions/execute",
                json={
                    "interaction_id": "pub_filter",
                    "source_widget_id": w_bar,
                    "selected_value": "Alpha",
                },
            )
            assert v_exec.status_code == 200
            assert v_exec.json()["target_results"][0]["values"] == [10.0]

            # Viewer cannot force draft snapshot on interaction execute
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{dash_id}/interactions/execute",
                    json={
                        "interaction_id": "pub_filter",
                        "source_widget_id": w_bar,
                        "selected_value": "Alpha",
                        "snapshot": "draft",
                    },
                ).status_code
                == 403
            )

        # 4. Cross-workspace / cross-project outsider denied every Phase 7 endpoint
        with _as_user(app, "p7outsider@b.com") as outsider:
            assert (
                outsider.get(f"/api/v1/projects/{pa_id}/dashboard-builder/metadata").status_code
                == 403
            )
            assert (
                outsider.get(f"/api/v1/projects/{pa_id}/dashboard-builder/datasets").status_code
                == 403
            )
            assert (
                outsider.get(
                    f"/api/v1/datasets/{ds_a}/versions/{ver_a}/dashboard-fields"
                ).status_code
                == 403
            )
            assert outsider.get(f"/api/v1/dashboards/{dash_id}").status_code == 403
            assert (
                outsider.post(
                    f"/api/v1/dashboards/{dash_id}/configuration/validate", json={}
                ).status_code
                == 403
            )
            assert (
                outsider.post(
                    f"/api/v1/dashboards/{dash_id}/interactions/execute",
                    json={
                        "interaction_id": "pub_filter",
                        "source_widget_id": w_bar,
                        "selected_value": "Alpha",
                    },
                ).status_code
                == 403
            )
            assert (
                outsider.get(f"/api/v1/projects/{pb_id}/dashboard-builder/metadata").status_code
                == 200
            )
            assert (
                outsider.get(
                    f"/api/v1/datasets/{ds_b}/versions/{ver_b}/dashboard-fields"
                ).status_code
                == 200
            )
    finally:
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()
