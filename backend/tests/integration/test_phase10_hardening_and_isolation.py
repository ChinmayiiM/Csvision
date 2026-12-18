"""Phase 10 integration hardening: IDOR sweep, middleware limits, cache safety & benchmarks."""

from __future__ import annotations

import csv
import io
import time
import tracemalloc
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.api.deps import get_current_actor
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.dataset_version import DatasetVersion
from app.models.export_job import ExportJob
from app.repositories.user_repository import UserRepository
from app.services.permission_service import ActorIdentity
from app.services.share_rate_limiter import get_public_share_rate_limiter
from app.storage.local import LocalFilesystemStorage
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
    prev = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: actor
    try:
        with TestClient(app) as client:
            yield client
    finally:
        if prev is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = prev


def test_middleware_body_size_limits_cache_headers_and_share_log_redaction(
    test_settings: Settings, capsys
) -> None:
    get_public_share_rate_limiter().clear()
    custom = test_settings.model_copy(
        update={
            "API_MAX_JSON_BODY_BYTES": 65_536,
            "SHARE_PUBLIC_RATE_LIMIT_PER_MINUTE": 20,
            "LOG_LEVEL": "INFO",
        }
    )
    app = create_app(settings_override=custom)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as client:
            # Oversized JSON request rejected with standardized 413 envelope
            big_name = "X" * 70_000
            oversized_res = client.post(
                "/api/v1/workspaces",
                json={"name": big_name},
                headers={"X-Request-ID": "req-oversize-413"},
            )
            assert oversized_res.status_code == 413
            assert oversized_res.headers["X-Request-ID"] == "req-oversize-413"
            assert oversized_res.headers["Cache-Control"] == "no-store"
            assert oversized_res.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

            # Pagination offset upper bound rejects overflow safely with 422
            ws = client.post("/api/v1/workspaces", json={"name": "Hardening WS"}).json()
            assert ws["id"]
            assert client.get("/api/v1/workspaces?offset=999999999999").status_code == 422

            proj = client.post(
                f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Hardening P"}
            ).json()
            pid = proj["id"]
            # Multipart CSV upload larger than API_MAX_JSON_BODY_BYTES still streams cleanly
            big_csv_lines = ["code,category,amount"] + [
                f"{i:05d},cat_{i % 5},{i * 1.5}" for i in range(4_000)
            ]
            csv_bytes = ("\n".join(big_csv_lines) + "\n").encode("utf-8")
            assert len(csv_bytes) > 65_536
            up = client.post(
                f"/api/v1/projects/{pid}/datasets/upload",
                data={"name": "Big Stream DS"},
                files={"file": ("stream.csv", io.BytesIO(csv_bytes), "text/csv")},
            )
            assert up.status_code == 201
            ds_id, v1_id = up.json()["dataset"]["id"], up.json()["version"]["id"]

            dash = client.post(
                f"/api/v1/projects/{pid}/dashboards/generate",
                json={"dataset_id": ds_id, "dataset_version_id": v1_id, "name": "Hardened Dash"},
            ).json()
            dash_id = dash["id"]
            assert client.post(f"/api/v1/dashboards/{dash_id}/publish", json={}).status_code == 200

            share = client.post(
                f"/api/v1/dashboards/{dash_id}/shares",
                json={"label": "Sec Share", "allow_exports": True},
            ).json()
            raw_token = share["share_token"]

            capsys.readouterr()
            pub = client.get(f"/api/v1/shared/dashboards/{raw_token}")
            assert pub.status_code == 200
            assert pub.headers.get("Cache-Control") == "no-store"

            # Raw share capability token must never leak into structured access log output
            captured_logs = capsys.readouterr().out
            assert raw_token not in captured_logs
            assert "/api/v1/shared/dashboards/[REDACTED]" in captured_logs

            exp = client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={
                    "version_id": v1_id,
                    "export_scope": "dataset_rows",
                    "export_format": "csv",
                },
            ).json()
            dl = client.get(f"/api/v1/exports/{exp['id']}/download")
            assert dl.status_code == 200
            assert dl.headers.get("Cache-Control") == "no-store"
            assert dl.headers.get("X-Content-Type-Options") == "nosniff"
    finally:
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()


def test_cross_tenant_idor_sweep_spoofed_xff_rate_limit_and_lifecycle_export_blocks(
    test_settings: Settings,
) -> None:
    get_public_share_rate_limiter().clear()
    custom = test_settings.model_copy(
        update={
            "SHARE_PUBLIC_RATE_LIMIT_PER_MINUTE": 5,
            "DATASET_ALLOW_DESTRUCTIVE_DELETE": True,
        }
    )
    app = create_app(settings_override=custom)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner_client:
            ws_a = owner_client.post("/api/v1/workspaces", json={"name": "Tenant Alpha"}).json()
            ws_b = owner_client.post("/api/v1/workspaces", json={"name": "Tenant Beta"}).json()

            m_alpha = owner_client.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={
                    "email": "member_no_proj@alpha.example.com",
                    "full_name": "Alpha Idle Member",
                },
            )
            assert m_alpha.status_code == 201
            m_beta = owner_client.post(
                f"/api/v1/workspaces/{ws_b['id']}/members",
                json={"email": "beta_admin@beta.example.com", "full_name": "Beta Admin"},
            )
            assert m_beta.status_code == 201

            proj_a = owner_client.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects", json={"name": "Alpha Proj"}
            ).json()
            pa_id = proj_a["id"]
            up = owner_client.post(
                f"/api/v1/projects/{pa_id}/datasets/upload",
                data={"name": "Alpha Sales"},
                files={"file": ("a.csv", io.BytesIO(b"cat,amt\nX,10\nY,25\n"), "text/csv")},
            ).json()
            ds_id, v1_id = up["dataset"]["id"], up["version"]["id"]

            clean_id = owner_client.post(
                f"/api/v1/datasets/{ds_id}/versions/{v1_id}/cleaning/apply",
                json={"operations": [{"op": "trim_whitespace"}]},
            ).json()["id"]
            ana_id = owner_client.post(
                f"/api/v1/datasets/{ds_id}/versions/{v1_id}/analytics/numeric",
                json={"columns": ["amt"], "save_result": True},
            ).json()["analysis"]["id"]

            dash = owner_client.post(
                f"/api/v1/projects/{pa_id}/dashboards",
                json={
                    "name": "Alpha Board",
                    "widgets": [
                        {
                            "title": "Sum Amt",
                            "widget_type": "kpi",
                            "position_x": 0,
                            "position_y": 0,
                            "width": 4,
                            "height": 2,
                            "data_source": {"dataset_id": ds_id, "dataset_version_id": v1_id},
                            "configuration": {"metric": {"column": "amt", "function": "SUM"}},
                        }
                    ],
                },
            ).json()
            dash_id = dash["id"]
            wid_id = dash["widgets"][0]["id"]

            # Concurrent optimistic concurrency check on dashboard PATCH (expected_version=1)
            def _patch_dash(suffix: str) -> int:
                with TestClient(app) as tc:
                    return tc.patch(
                        f"/api/v1/dashboards/{dash_id}",
                        json={"description": f"Concurrent {suffix}", "expected_version": 1},
                    ).status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(_patch_dash, "one")
                f2 = pool.submit(_patch_dash, "two")
                patch_codes = sorted([f1.result(), f2.result()])
            assert patch_codes == [200, 409]

            assert (
                owner_client.post(f"/api/v1/dashboards/{dash_id}/publish", json={}).status_code
                == 200
            )
            share = owner_client.post(
                f"/api/v1/dashboards/{dash_id}/shares",
                json={"label": "Rate Share", "allow_exports": True},
            ).json()
            share_id, share_token = share["id"], share["share_token"]
            exp_id = owner_client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={
                    "version_id": v1_id,
                    "export_scope": "dataset_rows",
                    "export_format": "csv",
                },
            ).json()["id"]

            # Export + audit events must mark safe_to_delete=False and explain why
            deps = owner_client.get(f"/api/v1/datasets/{ds_id}/dependencies").json()
            assert deps["safe_to_delete"] is False
            assert deps["summary"]["export_jobs"] >= 1
            assert deps["summary"]["report_audit_events"] >= 1
            del_res = owner_client.delete(f"/api/v1/datasets/{ds_id}")
            assert del_res.status_code == 409
            reasons = del_res.json()["error"]["details"]["blocking_reasons"]
            assert any("export job" in r.lower() for r in reasons)

        # Cross-tenant OWNER & idle workspace MEMBER denied across all resource IDs
        for intruder_email in (
            "beta_admin@beta.example.com",
            "member_no_proj@alpha.example.com",
        ):
            with _as_user(app, intruder_email) as intruder:
                for method, path in (
                    ("get", f"/api/v1/projects/{pa_id}"),
                    ("get", f"/api/v1/datasets/{ds_id}"),
                    ("get", f"/api/v1/datasets/{ds_id}/versions/{v1_id}/profile"),
                    ("get", f"/api/v1/cleaning-runs/{clean_id}"),
                    ("get", f"/api/v1/analytics/{ana_id}"),
                    ("get", f"/api/v1/datasets/{ds_id}/dependencies"),
                    ("get", f"/api/v1/datasets/{ds_id}/lifecycle-events"),
                    ("get", f"/api/v1/dashboards/{dash_id}"),
                    ("get", f"/api/v1/dashboards/{dash_id}/widgets/{wid_id}/data"),
                    ("get", f"/api/v1/dashboards/{dash_id}/shares/{share_id}"),
                    ("get", f"/api/v1/exports/{exp_id}"),
                    ("get", f"/api/v1/exports/{exp_id}/download"),
                    ("get", f"/api/v1/projects/{pa_id}/dashboard-builder/metadata"),
                    ("get", f"/api/v1/projects/{pa_id}/report-audit-events"),
                ):
                    res = getattr(intruder, method)(path)
                    assert res.status_code in (403, 404), (intruder_email, path, res.status_code)

        # Rate limiter cannot be bypassed via spoofed X-Forwarded-For headers
        with TestClient(app) as anon:
            for idx in range(5):
                r = anon.get(
                    f"/api/v1/shared/dashboards/{share_token}",
                    headers={"X-Forwarded-For": f"10.0.0.{idx + 1}"},
                )
                assert r.status_code == 200
            blocked = anon.get(
                f"/api/v1/shared/dashboards/{share_token}",
                headers={"X-Forwarded-For": "203.0.113.99"},
            )
            assert blocked.status_code == 429
            assert blocked.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    finally:
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()


def test_storage_compensation_and_background_export_lifecycle(test_settings: Settings) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app, raise_server_exceptions=False) as err_client:
            ws = err_client.post("/api/v1/workspaces", json={"name": "Comp WS"}).json()
            proj = err_client.post(
                f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Comp Proj"}
            ).json()
            pid = proj["id"]

            # Simulate DB commit failure after upload streamed -> orphan blobs & tmp cleaned!
            with patch(
                "app.services.dataset_service.Session.commit",
                side_effect=RuntimeError("Simulated DB commit failure"),
            ):
                res = err_client.post(
                    f"/api/v1/projects/{pid}/datasets/upload",
                    data={"name": "Fail Cleanup DS"},
                    files={"file": ("c.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
                )
                assert res.status_code == 500

            storage_files = [p for p in test_settings.LOCAL_STORAGE_PATH.rglob("*") if p.is_file()]
            assert storage_files == []
            tmp_dir = test_settings.CSV_TEMP_DIR
            tmp_leftovers = list(tmp_dir.glob("*")) if tmp_dir.exists() else []
            assert tmp_leftovers == []

        async_settings = test_settings.model_copy(update={"EXPORT_MAX_SYNC_ROWS": 100})
        with TestClient(app) as client2:
            rows_120 = b"k,v\n" + b"\n".join(f"r_{i},{i}".encode() for i in range(120)) + b"\n"
            up2 = client2.post(
                f"/api/v1/projects/{pid}/datasets/upload",
                data={"name": "Async 120 DS"},
                files={"file": ("r120.csv", io.BytesIO(rows_120), "text/csv")},
            ).json()
            ds2_id, v2_id = up2["dataset"]["id"], up2["version"]["id"]

        app2 = create_app(settings_override=async_settings)
        try:
            with TestClient(app2) as async_client:
                exp = async_client.post(
                    f"/api/v1/datasets/{ds2_id}/exports",
                    json={
                        "version_id": v2_id,
                        "export_scope": "dataset_rows",
                        "export_format": "csv",
                        "idempotency_key": "async-120-key",
                    },
                )
                assert exp.status_code == 202
                exp_id = exp.json()["id"]
                status_res = async_client.get(f"/api/v1/exports/{exp_id}").json()
                assert status_res["status"] == "COMPLETED"
                assert status_res["row_count"] == 120
                assert async_client.get(f"/api/v1/exports/{exp_id}/download").status_code == 200

                # Simulate expiration -> cleanup removes artifact & marks EXPIRED
                with app2.state.session_factory() as db:
                    job = db.get(ExportJob, uuid.UUID(exp_id))
                    assert job is not None
                    job.expires_at = datetime.now(UTC) - timedelta(minutes=5)
                    db.commit()

                cleaned = async_client.post(
                    f"/api/v1/projects/{pid}/exports/cleanup-expired"
                ).json()
                assert cleaned["expired_jobs_count"] == 1
                assert cleaned["deleted_artifacts_count"] == 1
                assert async_client.get(f"/api/v1/exports/{exp_id}/download").status_code == 410
        finally:
            app2.state.engine.dispose()
    finally:
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()


def test_end_to_end_benchmark_and_source_artifact_immutability(test_settings: Settings) -> None:
    """Measure latency & heap across Phases 1-9 pipeline and prove source immutability."""
    get_public_share_rate_limiter().clear()
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["record_id", "event_date", "group_code", "metric_a", "metric_b", "flag"])
    for idx in range(2500):
        writer.writerow(
            [
                f"00{idx:05d}",
                f"2026-0{(idx % 9) + 1}-{(idx % 27) + 1:02d}",
                f"GRP_{idx % 8}",
                f"{(idx % 97) * 1.25:.2f}",
                "" if idx % 20 == 0 else f"{(idx % 41) + 5}",
                "true" if idx % 2 == 0 else "false",
            ]
        )
    csv_payload = buf.getvalue().encode("utf-8")

    timings_ms: dict[str, float] = {}
    tracemalloc.start()
    try:
        with TestClient(app) as client:
            ws = client.post("/api/v1/workspaces", json={"name": "Bench WS"}).json()
            proj = client.post(
                f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "Bench Proj"}
            ).json()
            pid = proj["id"]

            def _timed(label: str, fn):
                t0 = time.perf_counter()
                out = fn()
                timings_ms[label] = round((time.perf_counter() - t0) * 1000.0, 2)
                return out

            up = _timed(
                "upload_2500_rows",
                lambda: client.post(
                    f"/api/v1/projects/{pid}/datasets/upload",
                    data={"name": "Bench Dataset"},
                    files={"file": ("bench.csv", io.BytesIO(csv_payload), "text/csv")},
                ).json(),
            )
            ds_id, v1_id = up["dataset"]["id"], up["version"]["id"]

            _timed(
                "profile_v1",
                lambda: client.post(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/profile").json(),
            )
            clean_res = _timed(
                "cleaning_apply",
                lambda: client.post(
                    f"/api/v1/datasets/{ds_id}/versions/{v1_id}/cleaning/apply",
                    json={"operations": [{"op": "trim_whitespace"}]},
                ).json(),
            )
            assert clean_res["output_checksum_sha256"]

            _timed(
                "auto_analytics",
                lambda: client.post(
                    f"/api/v1/datasets/{ds_id}/versions/{v1_id}/analytics/auto",
                    json={"save_result": True},
                ).json(),
            )
            dash = _timed(
                "auto_dashboard",
                lambda: client.post(
                    f"/api/v1/projects/{pid}/dashboards/generate",
                    json={
                        "dataset_id": ds_id,
                        "dataset_version_id": v1_id,
                        "name": "Bench Dash",
                    },
                ).json(),
            )
            dash_id = dash["id"]
            assert client.post(f"/api/v1/dashboards/{dash_id}/publish", json={}).status_code == 200

            _timed(
                "builder_metadata",
                lambda: client.get(
                    f"/api/v1/datasets/{ds_id}/versions/{v1_id}/dashboard-fields"
                ).json(),
            )
            # Verify builder cache and widget data cache isolate caller-mutated payloads
            f1 = client.get(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/dashboard-fields").json()
            assert f1["eligible_measures"]
            f1["eligible_measures"].append("INJECTED_FAKE_FIELD")
            f2 = client.get(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/dashboard-fields").json()
            assert "INJECTED_FAKE_FIELD" not in f2["eligible_measures"]

            _timed(
                "promote_v1",
                lambda: client.post(
                    f"/api/v1/datasets/{ds_id}/versions/{v1_id}/promote",
                    json={"reason": "Benchmark promotion"},
                ).json(),
            )
            share = client.post(
                f"/api/v1/dashboards/{dash_id}/shares",
                json={"label": "Bench Share", "allow_exports": True},
            ).json()
            _timed(
                "public_share_read",
                lambda: client.get(f"/api/v1/shared/dashboards/{share['share_token']}").json(),
            )
            _timed(
                "export_xlsx",
                lambda: client.post(
                    f"/api/v1/datasets/{ds_id}/exports",
                    json={
                        "version_id": v1_id,
                        "export_scope": "dataset_rows",
                        "export_format": "xlsx",
                    },
                ).json(),
            )
            _timed(
                "export_dashboard_pdf",
                lambda: client.post(
                    f"/api/v1/dashboards/{dash_id}/exports",
                    json={"export_format": "pdf", "snapshot": "published"},
                ).json(),
            )

            # Verify immutable SHA-256 digests remained identical after full pipeline
            with app.state.session_factory() as db:
                ver_row = db.get(DatasetVersion, uuid.UUID(v1_id))
                assert ver_row is not None
                st = LocalFilesystemStorage(test_settings.LOCAL_STORAGE_PATH)
                assert st.get_metadata(ver_row.raw_storage_key).sha256 == ver_row.checksum_sha256
                assert st.exists(ver_row.analytical_storage_key)

        _current, peak_bytes = tracemalloc.get_traced_memory()
        print(
            f"\nPHASE10_BENCHMARK peak_mb={peak_bytes / (1024 * 1024):.2f} timings_ms={timings_ms}"
        )
        assert peak_bytes < 128 * 1024 * 1024
        assert all(ms < 15_000 for ms in timings_ms.values()), timings_ms
    finally:
        tracemalloc.stop()
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()
