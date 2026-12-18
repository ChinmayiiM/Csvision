"""Integration tests for Phase 9 dashboard sharing, token security, RBAC, IDOR & audit."""

from __future__ import annotations

import io
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from app.api.deps import get_current_actor
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.dashboard_share import DashboardShare
from app.repositories.user_repository import UserRepository
from app.services.permission_service import ActorIdentity
from app.services.share_rate_limiter import get_public_share_rate_limiter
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


def test_dashboard_share_lifecycle_security_pinning_and_rate_limits(
    test_settings: Settings,
) -> None:
    get_public_share_rate_limiter().clear()
    custom = test_settings.model_copy(update={"SHARE_PUBLIC_RATE_LIMIT_PER_MINUTE": 15})
    app = create_app(settings_override=custom)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as client:
            ws = client.post("/api/v1/workspaces", json={"name": "P9 Share WS"}).json()
            proj = client.post(
                f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P9 Share Proj"}
            ).json()
            pid = proj["id"]

            csv_v1 = b"item,val\nA,10\nB,20\n"
            up1 = client.post(
                f"/api/v1/projects/{pid}/datasets/upload",
                data={"name": "Share DS"},
                files={"file": ("s.csv", io.BytesIO(csv_v1), "text/csv")},
            ).json()
            ds_id, v1_id = up1["dataset"]["id"], up1["version"]["id"]

            # Create DRAFT dashboard -> share creation rejected until published
            dash = client.post(
                f"/api/v1/projects/{pid}/dashboards",
                json={
                    "name": "Board Rev1",
                    "description": "Public Snapshot V1",
                    "widgets": [
                        {
                            "title": "Total Value V1",
                            "widget_type": "kpi",
                            "position_x": 0,
                            "position_y": 0,
                            "width": 4,
                            "height": 2,
                            "data_source": {
                                "dataset_id": ds_id,
                                "dataset_version_id": v1_id,
                                "allowed_filter_columns": ["item"],
                            },
                            "configuration": {"metric": {"column": "val", "function": "SUM"}},
                        }
                    ],
                },
            ).json()
            dash_id = dash["id"]
            assert (
                client.post(
                    f"/api/v1/dashboards/{dash_id}/shares",
                    json={"label": "Blocked Draft Share"},
                ).status_code
                == 409
            )

            # Publish Rev 1 -> Mint Share A (read-only, exports disabled, max 3 accesses)
            assert client.post(f"/api/v1/dashboards/{dash_id}/publish").status_code == 200
            sh_res = client.post(
                f"/api/v1/dashboards/{dash_id}/shares",
                json={"label": "Partner View", "max_accesses": 4, "allow_exports": False},
            )
            assert sh_res.status_code == 201, sh_res.text
            sh_body = sh_res.json()
            raw_token = sh_body["share_token"]
            share_id = sh_body["id"]
            assert len(raw_token) >= 40
            assert sh_body["public_path"] == f"/api/v1/shared/dashboards/{raw_token}"

            # Raw token MUST NOT appear in DB row, list/detail APIs, or audit logs
            with app.state.session_factory() as db:
                db_share = db.get(DashboardShare, uuid.UUID(share_id))
                assert db_share is not None
                assert raw_token not in db_share.token_hash and len(db_share.token_hash) == 64

            list_shares = client.get(f"/api/v1/dashboards/{dash_id}/shares").json()
            assert raw_token not in str(list_shares)
            assert "token_hash" not in str(list_shares)

            # Edit draft AND publish Rev 2 -> Share A stays strictly pinned to Rev 1!
            w_id = dash["widgets"][0]["id"]
            client.patch(
                f"/api/v1/dashboards/{dash_id}",
                json={"name": "Board Rev2 Secret Rename"},
            )
            client.patch(
                f"/api/v1/dashboards/{dash_id}/widgets/{w_id}",
                json={
                    "title": "Renamed V2 KPI",
                    "configuration": {"metric": {"column": "val", "function": "AVG"}},
                },
            )
            assert client.post(f"/api/v1/dashboards/{dash_id}/publish").status_code == 200

            # Access public share without using authenticated endpoints (only raw capability token)
            pub = client.get(f"/api/v1/shared/dashboards/{raw_token}")
            assert pub.status_code == 200
            pub_json = pub.json()
            assert pub_json["dashboard_name"] == "Board Rev1"
            assert pub_json["published_revision_number"] == 2  # initial create=1, first publish=2
            assert pub_json["widgets"][0]["title"] == "Total Value V1"
            assert pub_json["widgets"][0]["values"] == [30]
            assert "workspace_id" not in pub_json and "project_id" not in pub_json
            assert "Board Rev2" not in pub.text

            # Public share export denied when allow_exports=False
            exp_deny = client.post(
                f"/api/v1/shared/dashboards/{raw_token}/export",
                json={"export_format": "pdf"},
            )
            assert exp_deny.status_code == 403
            assert exp_deny.json()["error"]["code"] == "EXPORT_ACCESS_DENIED"

            # Create Share B pinned to Rev 2 with allow_exports=True, verify PDF export works
            sh_b = client.post(
                f"/api/v1/dashboards/{dash_id}/shares",
                json={"label": "Exportable Share", "allow_exports": True},
            ).json()
            tok_b = sh_b["share_token"]
            exp_ok = client.post(
                f"/api/v1/shared/dashboards/{tok_b}/export",
                json={"export_format": "pdf"},
            )
            assert exp_ok.status_code == 200
            assert exp_ok.content.startswith(b"%PDF-")

            # Unknown token returns uniform 404 without enumeration hints
            assert (
                client.get(
                    "/api/v1/shared/dashboards/invalid_nonexistent_token_1234567890"
                ).status_code
                == 404
            )

            # Max accesses check on Share A (1 read used + 3 more -> 5th returns 403 limit reached)
            for _ in range(3):
                assert client.get(f"/api/v1/shared/dashboards/{raw_token}").status_code == 200
            lim_res = client.get(f"/api/v1/shared/dashboards/{raw_token}")
            assert lim_res.status_code == 403
            assert lim_res.json()["error"]["code"] == "SHARE_ACCESS_LIMIT_REACHED"

            # Unpublish blocks active Share B cleanly; republish restores
            assert client.post(f"/api/v1/dashboards/{dash_id}/unpublish").status_code == 200
            unp_res = client.get(f"/api/v1/shared/dashboards/{tok_b}")
            assert unp_res.status_code == 403
            assert unp_res.json()["error"]["code"] == "SHARE_REVISION_UNAVAILABLE"
            assert client.post(f"/api/v1/dashboards/{dash_id}/publish").status_code == 200

            # Archiving backing dataset blocks Share B cleanly without bypassing Phase 8 archival
            assert client.post(f"/api/v1/datasets/{ds_id}/archive", json={}).status_code == 200
            arch_ds = client.get(f"/api/v1/shared/dashboards/{tok_b}")
            assert arch_ds.status_code == 403
            assert arch_ds.json()["error"]["code"] == "SHARE_REVISION_UNAVAILABLE"
            assert client.post(f"/api/v1/datasets/{ds_id}/restore", json={}).status_code == 200

            # Expiration & revocation checks
            with app.state.session_factory() as db:
                row_b = db.get(DashboardShare, uuid.UUID(sh_b["id"]))
                assert row_b is not None
                row_b.expires_at = datetime.now(UTC) - timedelta(seconds=10)
                db.commit()
            exp_share = client.get(f"/api/v1/shared/dashboards/{tok_b}")
            assert exp_share.status_code == 403
            assert exp_share.json()["error"]["code"] == "SHARE_EXPIRED"

            sh_c = client.post(
                f"/api/v1/dashboards/{dash_id}/shares",
                json={"label": "Revocable"},
            ).json()
            assert (
                client.post(f"/api/v1/dashboards/{dash_id}/shares/{sh_c['id']}/revoke").status_code
                == 200
            )
            rev_res = client.get(f"/api/v1/shared/dashboards/{sh_c['share_token']}")
            assert rev_res.status_code == 403
            assert rev_res.json()["error"]["code"] == "SHARE_REVOKED"

            # Audit log contains expected events and NEVER leaks raw share tokens or storage keys
            audit = client.get(f"/api/v1/projects/{pid}/report-audit-events?limit=100")
            assert audit.status_code == 200
            ev_types = {e["event_type"] for e in audit.json()["items"]}
            assert {
                "SHARE_CREATED",
                "SHARE_ACCESSED",
                "SHARE_REVOKED",
                "SHARE_EXPIRED",
                "SHARE_ACCESS_DENIED",
            }.issubset(ev_types)
            assert raw_token not in audit.text and tok_b not in audit.text
            assert "storage" not in audit.text.lower() or "artifact" in audit.text.lower()

            # Sliding-window rate limit triggers cleanly (429 RATE_LIMIT_EXCEEDED)
            hit_429 = False
            for _ in range(20):
                r_rl = client.get(f"/api/v1/shared/dashboards/{sh_c['share_token']}")
                if r_rl.status_code == 429:
                    hit_429 = True
                    assert r_rl.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
                    break
            assert hit_429 is True
    finally:
        get_public_share_rate_limiter().clear()
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()


def test_phase9_rbac_matrix_and_cross_tenant_isolation(test_settings: Settings) -> None:
    get_public_share_rate_limiter().clear()
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner:
            ws_a = owner.post("/api/v1/workspaces", json={"name": "P9 RBAC A"}).json()
            ws_b = owner.post("/api/v1/workspaces", json={"name": "P9 RBAC B"}).json()

            for email, role, ws in (
                ("p9admin@a.com", "MEMBER", ws_a),
                ("p9editor@a.com", "MEMBER", ws_a),
                ("p9viewer@a.com", "MEMBER", ws_a),
                ("p9out@b.com", "OWNER", ws_b),
            ):
                owner.post(
                    f"/api/v1/workspaces/{ws['id']}/members",
                    json={"email": email, "full_name": email.split("@")[0], "workspace_role": role},
                )

            proj_a = owner.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects", json={"name": "RBAC Proj A"}
            ).json()
            pid_a = proj_a["id"]
            members_a = owner.get(f"/api/v1/workspaces/{ws_a['id']}/members").json()["items"]
            uid_by_email = {m["email"]: m["user_id"] for m in members_a}
            for email, p_role in (
                ("p9admin@a.com", "ADMIN"),
                ("p9editor@a.com", "EDITOR"),
                ("p9viewer@a.com", "VIEWER"),
            ):
                owner.post(
                    f"/api/v1/projects/{pid_a}/members",
                    json={"user_id": uid_by_email[email], "role": p_role},
                )

            up = owner.post(
                f"/api/v1/projects/{pid_a}/datasets/upload",
                data={"name": "RBAC Dataset"},
                files={"file": ("r.csv", io.BytesIO(b"k,v\nX,10\nY,20\n"), "text/csv")},
            ).json()
            ds_id, ver_id = up["dataset"]["id"], up["version"]["id"]
            dash = owner.post(
                f"/api/v1/projects/{pid_a}/dashboards",
                json={
                    "name": "RBAC Board",
                    "widgets": [
                        {
                            "title": "KPI",
                            "widget_type": "kpi",
                            "position_x": 0,
                            "position_y": 0,
                            "width": 4,
                            "height": 2,
                            "data_source": {"dataset_id": ds_id, "dataset_version_id": ver_id},
                            "configuration": {"metric": {"column": "v", "function": "SUM"}},
                        }
                    ],
                },
            ).json()
            dash_id = dash["id"]
            assert owner.post(f"/api/v1/dashboards/{dash_id}/publish").status_code == 200
            draft_exp = owner.post(
                f"/api/v1/dashboards/{dash_id}/exports",
                json={"export_format": "pdf", "snapshot": "draft"},
            ).json()
            raw_exp = owner.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={"version_id": ver_id, "export_scope": "raw_original", "export_format": "csv"},
            ).json()
            pub_exp = owner.post(
                f"/api/v1/dashboards/{dash_id}/exports",
                json={"export_format": "pdf", "snapshot": "published"},
            ).json()
            sh_admin = owner.post(
                f"/api/v1/dashboards/{dash_id}/shares",
                json={"label": "Admin Share"},
            ).json()

        # 1. EDITOR: dataset & draft/published dashboard export ok; share & audit denied
        with _as_user(app, "p9editor@a.com") as editor:
            assert (
                editor.post(
                    f"/api/v1/datasets/{ds_id}/exports",
                    json={"version_id": ver_id, "export_format": "csv"},
                ).status_code
                == 201
            )
            assert (
                editor.post(
                    f"/api/v1/dashboards/{dash_id}/exports",
                    json={"export_format": "pdf", "snapshot": "draft"},
                ).status_code
                == 201
            )
            assert (
                editor.post(
                    f"/api/v1/dashboards/{dash_id}/shares", json={"label": "Nope"}
                ).status_code
                == 403
            )
            assert editor.get(f"/api/v1/dashboards/{dash_id}/shares").status_code == 403
            assert editor.get(f"/api/v1/projects/{pid_a}/report-audit-events").status_code == 403

        # 2. VIEWER: processed/published export ok; raw/draft export, share & audit denied
        with _as_user(app, "p9viewer@a.com") as viewer:
            assert (
                viewer.post(
                    f"/api/v1/datasets/{ds_id}/exports",
                    json={"version_id": ver_id, "export_format": "csv"},
                ).status_code
                == 201
            )
            assert (
                viewer.post(
                    f"/api/v1/datasets/{ds_id}/exports",
                    json={
                        "version_id": ver_id,
                        "export_scope": "raw_original",
                        "export_format": "csv",
                    },
                ).status_code
                == 403
            )
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{dash_id}/exports",
                    json={"export_format": "pdf", "snapshot": "published"},
                ).status_code
                == 201
            )
            assert (
                viewer.post(
                    f"/api/v1/dashboards/{dash_id}/exports",
                    json={"export_format": "pdf", "snapshot": "draft"},
                ).status_code
                == 403
            )
            assert viewer.get(f"/api/v1/exports/{pub_exp['id']}/download").status_code == 200
            assert viewer.get(f"/api/v1/exports/{draft_exp['id']}/download").status_code == 403
            assert viewer.get(f"/api/v1/exports/{raw_exp['id']}/download").status_code == 403
            assert viewer.get(f"/api/v1/projects/{pid_a}/report-audit-events").status_code == 403

        # 3. ADMIN: full share management, cleanup, audit access
        with _as_user(app, "p9admin@a.com") as admin:
            assert admin.get(f"/api/v1/dashboards/{dash_id}/shares").status_code == 200
            assert admin.get(f"/api/v1/projects/{pid_a}/report-audit-events").status_code == 200
            assert (
                admin.post(
                    f"/api/v1/dashboards/{dash_id}/shares/{sh_admin['id']}/revoke"
                ).status_code
                == 200
            )
            # Audit events are append-only (no PUT/DELETE routes exposed)
            assert admin.delete(f"/api/v1/projects/{pid_a}/report-audit-events").status_code == 405

        # 4. Cross-workspace / cross-tenant outsider blocked completely (IDOR checks)
        with _as_user(app, "p9out@b.com") as outsider:
            assert outsider.get(f"/api/v1/exports/{pub_exp['id']}").status_code == 403
            assert outsider.get(f"/api/v1/exports/{pub_exp['id']}/download").status_code == 403
            assert (
                outsider.post(
                    f"/api/v1/datasets/{ds_id}/exports",
                    json={"version_id": ver_id, "export_format": "csv"},
                ).status_code
                == 403
            )
            assert (
                outsider.post(
                    f"/api/v1/dashboards/{dash_id}/shares", json={"label": "IDOR"}
                ).status_code
                == 403
            )
            assert outsider.get(f"/api/v1/projects/{pid_a}/report-audit-events").status_code == 403
    finally:
        get_public_share_rate_limiter().clear()
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()
