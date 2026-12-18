"""Authorization, RBAC, SQLi defense, and tenant isolation tests for Phase 5 analytics."""

from __future__ import annotations

import io
import uuid
from collections.abc import Generator
from contextlib import contextmanager

from app.api.deps import get_current_actor
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.dataset_analysis import DatasetAnalysis
from app.models.enums import AnalysisStatus, AnalysisType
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


def test_phase5_rbac_cross_tenant_isolation_and_sqli_defense(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner:
            ws_a = owner.post("/api/v1/workspaces", json={"name": "P5 WS A"}).json()
            ws_b = owner.post("/api/v1/workspaces", json={"name": "P5 WS B"}).json()

            proj_a = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects", json={"name": "P5 Proj A"}
            ).json()
            proj_b = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/projects", json={"name": "P5 Proj B"}
            ).json()

            admin_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p5admin@a.com", "full_name": "Admin A"},
            ).json()
            editor_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p5editor@a.com", "full_name": "Editor A"},
            ).json()
            viewer_u = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "p5viewer@a.com", "full_name": "Viewer A"},
            ).json()
            outsider_u = owner.post(
                f"/api/v1/workspaces/{ws_b['id']}/members",
                json={"email": "p5outsider@b.com", "full_name": "Outsider B"},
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

            # Upload dataset with malicious column header containing SQL syntax
            csv_a1 = b'grp,"; DROP TABLE dataset_analyses; --",val\nN,"val\'1",10\nS,b,20\n'
            up_a1 = owner.post(
                f"/api/v1/projects/{proj_a['id']}/datasets/upload",
                data={"name": "DS A1"},
                files={"file": ("a1.csv", io.BytesIO(csv_a1), "text/csv")},
            ).json()
            up_a2 = owner.post(
                f"/api/v1/projects/{proj_a['id']}/datasets/upload",
                data={"name": "DS A2"},
                files={"file": ("a2.csv", io.BytesIO(b"x,y\n1,2\n3,4\n"), "text/csv")},
            ).json()
            up_b1 = owner.post(
                f"/api/v1/projects/{proj_b['id']}/datasets/upload",
                data={"name": "DS B1"},
                files={"file": ("b1.csv", io.BytesIO(b"p,q\n10,20\n"), "text/csv")},
            ).json()

            ds_a1, ver_a1 = up_a1["dataset"]["id"], up_a1["version"]["id"]
            ds_a2, ver_a2 = up_a2["dataset"]["id"], up_a2["version"]["id"]
            ds_b1, ver_b1 = up_b1["dataset"]["id"], up_b1["version"]["id"]

            clean_a2 = owner.post(
                f"/api/v1/datasets/{ds_a2}/versions/{ver_a2}/cleaning/apply",
                json={"operations": [{"op": "remove_empty_rows"}]},
            ).json()
            clean_run_a2 = clean_a2["id"]

        # 1. ADMIN & EDITOR can initiate analyses and defend against SQL injection headers/filters
        with _as_user(app, "p5admin@a.com") as admin:
            agg = admin.post(
                f"/api/v1/datasets/{ds_a1}/versions/{ver_a1}/analytics/aggregate",
                json={
                    "group_by": ["; DROP TABLE dataset_analyses; --"],
                    "metrics": [{"column": "val", "function": "SUM"}],
                    "filters": {
                        "conditions": [
                            {
                                "column": "; DROP TABLE dataset_analyses; --",
                                "operator": "equals",
                                "value": "val'1",
                            }
                        ]
                    },
                },
            )
            assert agg.status_code == 200
            assert agg.json()["result"]["matched_rows"] == 1
            admin_analysis_id = agg.json()["analysis"]["id"]

            # Mismatched cleaning run from ds_a2 cannot be used on ds_a1
            mismatch_run = admin.post(
                f"/api/v1/datasets/{ds_a1}/versions/{ver_a1}/analytics/numeric",
                json={"cleaning_run_id": clean_run_a2},
            )
            assert mismatch_run.status_code == 404

            # Mismatched version from ds_a2 cannot be used under ds_a1
            mismatch_ver = admin.post(
                f"/api/v1/datasets/{ds_a1}/versions/{ver_a2}/analytics/numeric",
            )
            assert mismatch_ver.status_code == 404

        with _as_user(app, "p5editor@a.com") as editor:
            ed_num = editor.post(f"/api/v1/datasets/{ds_a1}/versions/{ver_a1}/analytics/numeric")
            assert ed_num.status_code == 200

        # Insert an incomplete (PROCESSING) analysis row on ds_a1 to test Viewer filtering
        with app.state.session_factory() as db:
            proc_an = DatasetAnalysis(
                workspace_id=uuid.UUID(ws_a["id"]),
                project_id=uuid.UUID(proj_a["id"]),
                dataset_id=uuid.UUID(ds_a1),
                source_version_id=uuid.UUID(ver_a1),
                analysis_type=AnalysisType.NUMERIC_SUMMARY,
                analysis_name="In Progress",
                analysis_config={},
                config_hash="inproghash",
                source_checksum_sha256="e" * 64,
                engine_version="2.0.1",
                status=AnalysisStatus.PROCESSING,
                created_by=uuid.UUID(admin_u["user_id"]),
            )
            db.add(proc_an)
            db.commit()
            proc_an_id = str(proc_an.id)

        # 2. VIEWER cannot trigger POST analytics endpoints, can inspect COMPLETED results only
        with _as_user(app, "p5viewer@a.com") as viewer:
            for endpoint in (
                "auto",
                "numeric",
                "categorical",
                "correlation",
                "outliers",
                "relationships",
            ):
                r_post = viewer.post(
                    f"/api/v1/datasets/{ds_a1}/versions/{ver_a1}/analytics/{endpoint}"
                )
                assert r_post.status_code == 403

            assert (
                viewer.get(f"/api/v1/datasets/{ds_a1}/versions/{ver_a1}/analytics").status_code
                == 200
            )
            hist = viewer.get(f"/api/v1/datasets/{ds_a1}/analytics/history")
            assert hist.status_code == 200
            ids_visible = {item["id"] for item in hist.json()["items"]}
            assert admin_analysis_id in ids_visible
            assert proc_an_id not in ids_visible

            assert (
                viewer.get(
                    f"/api/v1/datasets/{ds_a1}/analytics/{admin_analysis_id}/result"
                ).status_code
                == 200
            )
            assert viewer.get(f"/api/v1/datasets/{ds_a1}/analytics/{proc_an_id}").status_code == 403

        # 3. Cross-workspace / cross-project isolation for Outsider B
        with _as_user(app, "p5outsider@b.com") as outsider:
            assert (
                outsider.get(f"/api/v1/datasets/{ds_a1}/versions/{ver_a1}/analytics").status_code
                == 403
            )
            assert (
                outsider.post(
                    f"/api/v1/datasets/{ds_a1}/versions/{ver_a1}/analytics/auto"
                ).status_code
                == 403
            )
            assert (
                outsider.get(f"/api/v1/datasets/{ds_a1}/analytics/{admin_analysis_id}").status_code
                == 403
            )
            # Outsider CAN run auto on their own Workspace B project dataset
            own_res = outsider.post(f"/api/v1/datasets/{ds_b1}/versions/{ver_b1}/analytics/auto")
            assert own_res.status_code == 200

            # Cross-dataset IDOR check on own workspace: ds_b1 accessing ds_a1 analysis -> 404
            cross_ds = outsider.get(f"/api/v1/datasets/{ds_b1}/analytics/{admin_analysis_id}")
            assert cross_ds.status_code == 404
    finally:
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()
