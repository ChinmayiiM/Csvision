"""Integration tests for CSV preview, upload, dataset metadata, RBAC, and tenant isolation."""

from __future__ import annotations

import hashlib
import io
import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from app.api.deps import get_current_actor
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.repositories.user_repository import UserRepository
from app.services.permission_service import ActorIdentity
from app.storage.factory import get_storage_backend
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


def _create_project(
    client: TestClient, ws_name: str = "Data WS", proj_name: str = "Core"
) -> tuple[str, str]:
    ws = client.post("/api/v1/workspaces", json={"name": ws_name}).json()
    proj = client.post(
        f"/api/v1/workspaces/{ws['id']}/projects",
        json={"name": proj_name},
    ).json()
    return ws["id"], proj["id"]


def test_preview_and_upload_universal_domains_immutable_storage_and_versioning(
    client: TestClient, test_settings: Settings
) -> None:
    ws_id, proj_id = _create_project(client)

    # Preview arbitrary HR-style CSV without persisting
    hr_csv = b"employee_id,department,tenure_years,active\n0042,Finance,4,true\n0099,Ops,2,false\n"
    preview_res = client.post(
        f"/api/v1/projects/{proj_id}/datasets/preview",
        files={"file": ("../../evil_path/hr_roster.csv", io.BytesIO(hr_csv), "text/csv")},
    )
    assert preview_res.status_code == 200
    preview = preview_res.json()
    assert preview["filename"] == "hr_roster.csv"
    assert preview["detected_encoding"] == "utf-8"
    assert preview["detected_delimiter"] == ","
    assert preview["has_header"] is True
    assert preview["column_count"] == 4
    assert preview["can_import"] is True
    schema_map = {c["name"]: c for c in preview["schema"]}
    assert schema_map["employee_id"]["inferred_type"] == "TEXT"
    assert schema_map["tenure_years"]["inferred_type"] == "INTEGER"
    assert schema_map["active"]["inferred_type"] == "BOOLEAN"

    # Confirm preview persisted zero datasets
    assert client.get(f"/api/v1/projects/{proj_id}/datasets").json()["meta"]["total"] == 0

    # Upload dataset v1 (with path-traversal filename to test sanitization)
    upload_res = client.post(
        f"/api/v1/projects/{proj_id}/datasets/upload",
        data={"name": "Employee Roster", "description": "Universal HR dataset"},
        files={"file": ("../../../hr_roster.csv", io.BytesIO(hr_csv), "text/csv")},
    )
    assert upload_res.status_code == 201
    body = upload_res.json()
    dataset = body["dataset"]
    v1 = body["version"]
    job1 = body["job"]

    assert dataset["name"] == "Employee Roster"
    assert dataset["workspace_id"] == ws_id
    assert dataset["project_id"] == proj_id
    assert v1["version_number"] == 1
    assert v1["original_filename"] == "hr_roster.csv"
    assert v1["checksum_sha256"] == hashlib.sha256(hr_csv).hexdigest()
    assert v1["row_count"] == 2
    assert v1["processing_status"] == "completed"
    # Never expose internal storage keys or filesystem paths
    assert "raw_storage_key" not in v1
    assert "analytical_storage_key" not in v1
    assert job1["status"] == "COMPLETED"
    assert job1["progress"] == 100

    # Duplicate checksum upload to same dataset is rejected cleanly
    dup_res = client.post(
        f"/api/v1/projects/{proj_id}/datasets/upload",
        data={"dataset_id": dataset["id"]},
        files={"file": ("hr_roster.csv", io.BytesIO(hr_csv), "text/csv")},
    )
    assert dup_res.status_code == 409

    # Upload v2 with semicolon delimiter and CP1252 encoding
    hr_csv_v2 = "employee_id;department;tenure_years;active\n0042;Café €;5;true\n".encode("cp1252")
    upload_v2 = client.post(
        f"/api/v1/projects/{proj_id}/datasets/upload",
        data={"dataset_id": dataset["id"]},
        files={"file": ("hr_roster_v2.csv", io.BytesIO(hr_csv_v2), "text/csv")},
    )
    assert upload_v2.status_code == 201
    v2 = upload_v2.json()["version"]
    assert v2["version_number"] == 2
    assert v2["detected_delimiter"] == ";"
    assert v2["detected_encoding"] == "cp1252"

    # Verify original v1 file remains immutable on StorageBackend
    storage = get_storage_backend(test_settings)
    base_prefix = (
        f"workspaces/{ws_id}/projects/{proj_id}/datasets/{dataset['id']}/versions/{v1['id']}"
    )
    raw_v1_key = f"{base_prefix}/raw.csv"
    pq_v1_key = f"{base_prefix}/data.parquet"
    assert storage.exists(raw_v1_key)
    assert storage.exists(pq_v1_key)
    assert b"".join(storage.open_stream(raw_v1_key)) == hr_csv

    # Verify metadata GET APIs
    ds_list = client.get(f"/api/v1/projects/{proj_id}/datasets?search=roster").json()
    assert ds_list["meta"]["total"] == 1
    assert client.get(f"/api/v1/datasets/{dataset['id']}").status_code == 200
    versions_list = client.get(f"/api/v1/datasets/{dataset['id']}/versions").json()
    assert versions_list["meta"]["total"] == 2
    assert [v["version_number"] for v in versions_list["items"]] == [2, 1]
    assert client.get(f"/api/v1/datasets/{dataset['id']}/versions/{v1['id']}").status_code == 200
    assert client.get(f"/api/v1/datasets/{dataset['id']}/jobs").json()["meta"]["total"] == 2
    assert client.get(f"/api/v1/dataset-jobs/{job1['id']}").status_code == 200


def test_upload_security_rejections_and_failed_job_tracking(
    test_settings: Settings,
) -> None:
    small_limit_settings = test_settings.model_copy(update={"CSV_MAX_FILE_SIZE_BYTES": 1024})
    app = create_app(settings_override=small_limit_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as c:
            _, proj_id = _create_project(c)

            # Empty CSV rejected
            assert (
                c.post(
                    f"/api/v1/projects/{proj_id}/datasets/upload",
                    data={"name": "Empty"},
                    files={"file": ("empty.csv", io.BytesIO(b""), "text/csv")},
                ).status_code
                == 422
            )

            # Oversized CSV rejected with 413
            oversized = b"col_a,col_b\n" + (b"12345,67890\n" * 200)
            assert (
                c.post(
                    f"/api/v1/projects/{proj_id}/datasets/upload",
                    data={"name": "TooBig"},
                    files={"file": ("big.csv", io.BytesIO(oversized), "text/csv")},
                ).status_code
                == 413
            )

            # Invalid extension rejected
            assert (
                c.post(
                    f"/api/v1/projects/{proj_id}/datasets/upload",
                    data={"name": "BadExt"},
                    files={
                        "file": (
                            "payload.exe",
                            io.BytesIO(b"a,b\n1,2\n"),
                            "application/octet-stream",
                        )
                    },
                ).status_code
                == 422
            )

            # MIME spoofing: PDF/ZIP bytes disguised as .csv rejected
            assert (
                c.post(
                    f"/api/v1/projects/{proj_id}/datasets/upload",
                    data={"name": "SpoofPDF"},
                    files={"file": ("fake.csv", io.BytesIO(b"%PDF-1.7\n..."), "text/csv")},
                ).status_code
                == 422
            )
            assert (
                c.post(
                    f"/api/v1/projects/{proj_id}/datasets/upload",
                    data={"name": "SpoofZip"},
                    files={"file": ("fake2.csv", io.BytesIO(b"PK\x03\x04binary"), "text/csv")},
                ).status_code
                == 422
            )

            # Malformed CSV records a FAILED job without creating a Dataset
            bad_csv = b"a,b,c\n1,2,3\n4,5\n"
            bad_res = c.post(
                f"/api/v1/projects/{proj_id}/datasets/upload",
                data={"name": "Malformed"},
                files={"file": ("bad.csv", io.BytesIO(bad_csv), "text/csv")},
            )
            assert bad_res.status_code == 422
            job_id = bad_res.json()["error"]["details"]["job_id"]
            job_res = c.get(f"/api/v1/dataset-jobs/{job_id}")
            assert job_res.status_code == 200
            assert job_res.json()["status"] == "FAILED"
            assert job_res.json()["error_code"] == "INCONSISTENT_COLUMN_COUNT"
            assert c.get(f"/api/v1/projects/{proj_id}/datasets").json()["meta"]["total"] == 0

            # Upload valid v1, then fail v2 -> v1 remains untouched
            ok_res = c.post(
                f"/api/v1/projects/{proj_id}/datasets/upload",
                data={"name": "Stable DS"},
                files={"file": ("ok.csv", io.BytesIO(b"x,y\n1,2\n"), "text/csv")},
            )
            assert ok_res.status_code == 201
            ds_id = ok_res.json()["dataset"]["id"]

            fail_v2 = c.post(
                f"/api/v1/projects/{proj_id}/datasets/upload",
                data={"dataset_id": ds_id},
                files={"file": ("bad_v2.csv", io.BytesIO(b"x,x\n1,2\n"), "text/csv")},
            )
            assert fail_v2.status_code == 422
            versions = c.get(f"/api/v1/datasets/{ds_id}/versions").json()
            assert versions["meta"]["total"] == 1
            jobs = c.get(f"/api/v1/datasets/{ds_id}/jobs").json()
            assert [j["status"] for j in jobs["items"]] == ["FAILED", "COMPLETED"]
    finally:
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()


def test_dataset_rbac_and_cross_project_workspace_isolation(test_settings: Settings) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner:
            ws_a, proj_a1 = _create_project(owner, "WS A", "Project A1")
            proj_a2 = owner.post(
                f"/api/v1/workspaces/{ws_a}/projects", json={"name": "Project A2"}
            ).json()["id"]
            ws_b, proj_b = _create_project(owner, "WS B", "Project B")

            editor = owner.post(
                f"/api/v1/workspaces/{ws_a}/members",
                json={"email": "editor@a.com", "full_name": "Editor A"},
            ).json()
            viewer = owner.post(
                f"/api/v1/workspaces/{ws_a}/members",
                json={"email": "viewer@a.com", "full_name": "Viewer A"},
            ).json()
            outsider = owner.post(
                f"/api/v1/workspaces/{ws_b}/members",
                json={"email": "outsider@b.com", "full_name": "Outsider B"},
            ).json()

            owner.post(
                f"/api/v1/projects/{proj_a1}/members",
                json={"user_id": editor["user_id"], "role": "EDITOR"},
            )
            owner.post(
                f"/api/v1/projects/{proj_a1}/members",
                json={"user_id": viewer["user_id"], "role": "VIEWER"},
            )
            owner.post(
                f"/api/v1/projects/{proj_b}/members",
                json={"user_id": outsider["user_id"], "role": "ADMIN"},
            )

        # EDITOR can preview and upload into proj_a1, but NOT into proj_a2
        with _as_user(app, "editor@a.com") as editor_client:
            sample = b"metric,value\nlatency,12.4\n"
            assert (
                editor_client.post(
                    f"/api/v1/projects/{proj_a1}/datasets/preview",
                    files={"file": ("ops.csv", io.BytesIO(sample), "text/csv")},
                ).status_code
                == 200
            )
            up = editor_client.post(
                f"/api/v1/projects/{proj_a1}/datasets/upload",
                data={"name": "Ops Telemetry"},
                files={"file": ("ops.csv", io.BytesIO(sample), "text/csv")},
            )
            assert up.status_code == 201
            ds_a1_id = up.json()["dataset"]["id"]
            ver_a1_id = up.json()["version"]["id"]
            job_a1_id = up.json()["job"]["id"]

            # Cross-project denial inside same workspace
            assert (
                editor_client.post(
                    f"/api/v1/projects/{proj_a2}/datasets/upload",
                    data={"name": "Unauthorized"},
                    files={"file": ("ops.csv", io.BytesIO(sample), "text/csv")},
                ).status_code
                == 403
            )

        # VIEWER cannot preview or upload, CAN inspect datasets/versions/jobs of proj_a1
        with _as_user(app, "viewer@a.com") as viewer_client:
            assert (
                viewer_client.post(
                    f"/api/v1/projects/{proj_a1}/datasets/preview",
                    files={"file": ("v.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
                ).status_code
                == 403
            )
            assert (
                viewer_client.post(
                    f"/api/v1/projects/{proj_a1}/datasets/upload",
                    data={"name": "ViewerUpload"},
                    files={"file": ("v.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
                ).status_code
                == 403
            )
            assert viewer_client.get(f"/api/v1/projects/{proj_a1}/datasets").status_code == 200
            assert viewer_client.get(f"/api/v1/datasets/{ds_a1_id}").status_code == 200
            assert (
                viewer_client.get(f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}").status_code
                == 200
            )
            assert viewer_client.get(f"/api/v1/dataset-jobs/{job_a1_id}").status_code == 200

        # Tenant B user cannot access Tenant A datasets, versions, or jobs
        with _as_user(app, "outsider@b.com") as outsider_client:
            assert outsider_client.get(f"/api/v1/projects/{proj_a1}/datasets").status_code == 403
            assert outsider_client.get(f"/api/v1/datasets/{ds_a1_id}").status_code == 403
            assert outsider_client.get(f"/api/v1/datasets/{ds_a1_id}/versions").status_code == 403
            assert (
                outsider_client.get(f"/api/v1/datasets/{ds_a1_id}/versions/{ver_a1_id}").status_code
                == 403
            )
            assert outsider_client.get(f"/api/v1/dataset-jobs/{job_a1_id}").status_code == 403
            assert outsider_client.get(f"/api/v1/datasets/{uuid.uuid4()}").status_code == 404
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()


def test_concurrent_uploads_preserve_uniqueness_and_version_integrity(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as c:
            _, proj_id = _create_project(c, "Concurrent WS", "Concurrent Proj")

        def _upload_named(ds_name: str, payload: bytes) -> int:
            with TestClient(app) as worker_client:
                res = worker_client.post(
                    f"/api/v1/projects/{proj_id}/datasets/upload",
                    data={"name": ds_name},
                    files={"file": (f"{ds_name}.csv", io.BytesIO(payload), "text/csv")},
                )
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_upload_named, "Shared Dataset", b"col\n1\n")
            f2 = pool.submit(_upload_named, "Shared Dataset", b"col\n2\n")
            statuses = sorted([f1.result(), f2.result()])

        assert statuses == [201, 409]
        with TestClient(app) as check_client:
            datasets = check_client.get(f"/api/v1/projects/{proj_id}/datasets").json()
            assert datasets["meta"]["total"] == 1
    finally:
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()
