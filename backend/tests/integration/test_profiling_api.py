"""Integration tests for DuckDB dataset profiling and quality validation APIs."""

from __future__ import annotations

import io
import uuid

import duckdb
from app.core.config import Settings
from app.repositories.dataset_repository import DatasetRepository
from app.storage.factory import get_storage_backend
from fastapi.testclient import TestClient


def _upload_sample_dataset(
    client: TestClient,
    *,
    name: str,
    csv_bytes: bytes,
    filename: str = "sample.csv",
) -> tuple[str, str, str]:
    ws = client.post("/api/v1/workspaces", json={"name": f"WS {name}"}).json()
    proj = client.post(
        f"/api/v1/workspaces/{ws['id']}/projects",
        json={"name": f"Proj {name}"},
    ).json()
    up = client.post(
        f"/api/v1/projects/{proj['id']}/datasets/upload",
        data={"name": name},
        files={"file": (filename, io.BytesIO(csv_bytes), "text/csv")},
    )
    assert up.status_code == 201
    body = up.json()
    return proj["id"], body["dataset"]["id"], body["version"]["id"]


def test_profiling_covers_types_identifiers_whitespace_duplicates_and_idempotency(
    client: TestClient,
) -> None:
    # Mix of numeric, leading-zero identifier, constant col, empty col, whitespace, duplicates,
    # outliers, email/url, and literal "NULL" text vs true NULL
    csv_data = (
        b"employee_id,age,score,joined_at,active,department,empty_col,notes,email,website\n"
        b"00101,30,10.5,2025-01-01,true,ENG,,  hello  ,alice@example.com,https://example.com\n"
        b"00101,30,10.5,2025-01-01,true,ENG,,  hello  ,alice@example.com,https://example.com\n"
        b"00102,31,11.0,2025-01-02,false,ENG,,   ,bob@example.com,https://bob.org\n"
        b'00103,29,10.0,2025-01-03,true,ENG,,"",carol@example.com,https://carol.io\n'
        b"00104,32,12.0,2025-01-04,true,ENG,,NULL,bad-email,not-a-url\n"
        b"00105,35,999.0,2025-01-05,false,ENG,,normal,dan@example.com,https://dan.net\n"
        b",,,,,,,,,\n"
    )

    _, dataset_id, version_id = _upload_sample_dataset(
        client, name="Comprehensive Profile DS", csv_bytes=csv_data
    )

    # First POST computes profile
    prof_res = client.post(f"/api/v1/datasets/{dataset_id}/versions/{version_id}/profile")
    assert prof_res.status_code == 200
    profile = prof_res.json()
    assert profile["status"] == "completed"
    assert profile["total_rows"] == 7
    assert profile["total_columns"] == 10
    assert profile["duplicate_rows"] == 1
    assert profile["duplicate_row_groups"] == 1
    assert profile["distinct_rows"] == 6
    assert profile["empty_rows"] == 1

    # Repeated POST returns existing completed profile without creating duplicates
    repeat_res = client.post(f"/api/v1/datasets/{dataset_id}/versions/{version_id}/profile")
    assert repeat_res.status_code == 200
    assert repeat_res.json()["id"] == profile["id"]

    # Force recompute updates in-place with same profile ID
    force_res = client.post(
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/profile?force=true"
    )
    assert force_res.status_code == 200
    assert force_res.json()["id"] == profile["id"]

    # Inspect identifier column: must NOT compute meaningless numeric mean/sum
    id_col = client.get(
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/columns/employee_id/profile"
    )
    assert id_col.status_code == 200
    id_stats = id_col.json()
    assert id_stats["inferred_type"] == "TEXT"
    assert id_stats["is_identifier_like"] is True
    assert id_stats["mean"] is None
    assert id_stats["sum"] is None
    assert id_stats["duplicate_value_count"] == 1

    # Inspect numeric column with outlier
    score_col = client.get(
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/columns/score/profile"
    ).json()
    assert score_col["inferred_type"] == "DECIMAL"
    assert score_col["median"] == 10.75
    assert score_col["outlier_count"] == 1
    assert score_col["mean"] is not None

    # Inspect notes column: leading/trailing whitespace, whitespace-only, literal NULL token
    notes_col = client.get(
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/columns/notes/profile"
    ).json()
    assert notes_col["leading_trailing_whitespace_count"] == 2
    assert notes_col["whitespace_only_count"] == 1
    assert notes_col["null_like_token_count"] == 1

    # Quality report and issue filtering
    quality = client.get(
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/quality?limit=50"
    ).json()
    issue_codes = {i["issue_code"] for i in quality["issues"]}
    assert {
        "DUPLICATE_ROWS",
        "EMPTY_ROWS",
        "EMPTY_COLUMN",
        "CONSTANT_COLUMN",
        "DUPLICATE_VALUES",
        "LEADING_TRAILING_WHITESPACE",
        "WHITESPACE_VALUES",
        "NUMERIC_OUTLIERS",
        "POTENTIALLY_MALFORMED_EMAIL",
        "POTENTIALLY_MALFORMED_URL",
    }.issubset(issue_codes)

    outlier_issue_res = client.get(
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/quality/NUMERIC_OUTLIERS"
    )
    assert outlier_issue_res.status_code == 200
    outlier_body = outlier_issue_res.json()
    assert outlier_body["meta"]["total"] == 2
    assert {i["column_name"] for i in outlier_body["items"]} == {"age", "score"}


def test_profiling_handles_mixed_late_rows_and_non_finite_doubles(
    client: TestClient, test_settings: Settings
) -> None:
    # Mixed numeric/text column where DuckDB falls back to VARCHAR in Phase 3
    lines = ["id_ref,amount_mixed\n"]
    for i in range(10):
        lines.append(f"R-{i},{i * 10}\n")
    lines.append("R-10,invalid_num\n")
    csv_bytes = "".join(lines).encode("utf-8")

    _, dataset_id, version_id = _upload_sample_dataset(
        client, name="Mixed Fallback DS", csv_bytes=csv_bytes
    )
    prof = client.post(f"/api/v1/datasets/{dataset_id}/versions/{version_id}/profile").json()
    amt_col = next(c for c in prof["column_profiles"] if c["column_name"] == "amount_mixed")
    # Preserved as TEXT without misleading average
    assert amt_col["inferred_type"] == "TEXT"
    assert amt_col["mean"] is None
    assert any(i["issue_code"] == "TYPE_INCONSISTENCY" for i in prof["quality_issues"])

    # Also test NaN/Inf in a Parquet file directly and 0-row Parquet edge case
    storage = get_storage_backend(test_settings)
    with client.app.state.session_factory() as db:
        ver = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=uuid.UUID(prof["workspace_id"]),
            project_id=uuid.UUID(prof["project_id"]),
            dataset_id=uuid.UUID(prof["dataset_id"]),
            version_id=uuid.UUID(prof["dataset_version_id"]),
        )
        assert ver is not None and ver.analytical_storage_key is not None
        pq_tmp = test_settings.CSV_TEMP_DIR / "nan_test.parquet"
        pq_tmp.parent.mkdir(parents=True, exist_ok=True)
        conn = duckdb.connect(":memory:")
        conn.execute(
            "COPY (SELECT 'R-1' AS id_ref, CAST('NaN' AS DOUBLE) AS val "
            "UNION ALL SELECT 'R-2', 5.0) TO ? (FORMAT PARQUET)",
            [str(pq_tmp)],
        )
        conn.close()
        with pq_tmp.open("rb") as h:
            storage.save_stream(ver.analytical_storage_key, h, overwrite=True)
        pq_tmp.unlink(missing_ok=True)
        ver.schema_metadata = {
            "columns": [
                {"name": "id_ref", "inferred_type": "TEXT", "is_identifier_like": True},
                {"name": "val", "inferred_type": "DECIMAL", "is_identifier_like": False},
            ]
        }
        db.commit()

    nan_prof = client.post(
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/profile?force=true"
    ).json()
    val_col = next(c for c in nan_prof["column_profiles"] if c["column_name"] == "val")
    assert val_col["non_finite_count"] == 1
    assert val_col["mean"] == 5.0
    assert any(i["issue_code"] == "INVALID_NUMERIC_VALUES" for i in nan_prof["quality_issues"])

    # Also test 0-row Parquet edge case via API
    with client.app.state.session_factory() as db:
        ver_zero = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=uuid.UUID(prof["workspace_id"]),
            project_id=uuid.UUID(prof["project_id"]),
            dataset_id=uuid.UUID(prof["dataset_id"]),
            version_id=uuid.UUID(prof["dataset_version_id"]),
        )
        assert ver_zero is not None and ver_zero.analytical_storage_key is not None
        pq_zero = test_settings.CSV_TEMP_DIR / "zero_rows.parquet"
        conn_z = duckdb.connect(":memory:")
        conn_z.execute(
            "COPY (SELECT CAST(NULL AS VARCHAR) AS id_ref, CAST(NULL AS DOUBLE) AS val "
            "WHERE FALSE) TO ? (FORMAT PARQUET)",
            [str(pq_zero)],
        )
        conn_z.close()
        with pq_zero.open("rb") as h_zero:
            storage.save_stream(ver_zero.analytical_storage_key, h_zero, overwrite=True)
        pq_zero.unlink(missing_ok=True)
        ver_zero.row_count = 0
        db.commit()

    zero_prof = client.post(
        f"/api/v1/datasets/{dataset_id}/versions/{version_id}/profile?force=true"
    ).json()
    assert zero_prof["total_rows"] == 0
    assert zero_prof["total_columns"] == 2
    assert any(i["issue_code"] == "EMPTY_DATASET" for i in zero_prof["quality_issues"])
