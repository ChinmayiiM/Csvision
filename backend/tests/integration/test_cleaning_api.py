"""Integration tests for cleaning preview, execution, immutability, retries, and lineage."""

from __future__ import annotations

import hashlib
import io
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from app.core.config import Settings
from app.services import cleaning_service
from app.storage.factory import get_storage_backend
from fastapi.testclient import TestClient


def _setup_dataset(
    client: TestClient,
    *,
    name: str,
    csv_bytes: bytes,
) -> tuple[str, str, str, str]:
    ws = client.post("/api/v1/workspaces", json={"name": f"Clean WS {name}"}).json()
    proj = client.post(
        f"/api/v1/workspaces/{ws['id']}/projects",
        json={"name": f"Clean Proj {name}"},
    ).json()
    up = client.post(
        f"/api/v1/projects/{proj['id']}/datasets/upload",
        data={"name": name},
        files={"file": ("raw_input.csv", io.BytesIO(csv_bytes), "text/csv")},
    )
    assert up.status_code == 201
    body = up.json()
    return ws["id"], proj["id"], body["dataset"]["id"], body["version"]["id"]


def test_cleaning_preview_supports_all_operations_without_persisting_or_mutating(
    client: TestClient, test_settings: Settings
) -> None:
    csv_data = (
        b"id,label,amount,empty_col\n"
        b"1,  hello   world  ,10,\n"
        b"1,hello world,10,\n"
        b"2,  UNKNOWN ,12,\n"
        b"3,  foo ,15,\n"
        b"4,bar,11,\n"
        b"5,baz,500,\n"
        b",,,\n"
    )

    ws_id, proj_id, ds_id, ver_id = _setup_dataset(
        client, name="All Cleaning Ops", csv_bytes=csv_data
    )

    storage = get_storage_backend(test_settings)
    base_key = f"workspaces/{ws_id}/projects/{proj_id}/datasets/{ds_id}/versions/{ver_id}"
    raw_key = f"{base_key}/raw.csv"
    pq_key = f"{base_key}/data.parquet"
    raw_sha_before = storage.get_metadata(raw_key).sha256
    pq_sha_before = storage.get_metadata(pq_key).sha256

    preview_req = {
        "operations": [
            {"op": "remove_empty_rows"},
            {"op": "drop_empty_columns", "columns": ["empty_col"]},
            {"op": "trim_whitespace", "columns": ["label"]},
            {"op": "normalize_whitespace", "columns": ["label"]},
            {"op": "normalize_null_tokens", "columns": ["label"], "tokens": ["UNKNOWN"]},
            {"op": "normalize_case", "columns": ["label"], "case_mode": "title"},
            {"op": "empty_to_null", "columns": ["label"]},
            {"op": "remove_duplicates", "subset_columns": ["id", "label"], "keep": "first"},
            {
                "op": "cast_column_type",
                "column": "amount",
                "target_type": "DECIMAL",
                "mode": "strict",
            },
            {"op": "handle_outliers", "column": "amount", "action": "flag"},
        ]
    }

    res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/preview",
        json=preview_req,
    )
    assert res.status_code == 200
    body = res.json()
    summary = body["summary"]
    assert summary["safe_to_apply"] is True
    assert summary["before_rows"] == 7
    assert summary["after_rows"] == 5
    assert summary["before_columns"] == 4
    assert summary["after_columns"] == 4  # dropped empty_col (-1), added amount_is_outlier (+1)
    assert summary["columns_removed"] == 1
    assert summary["columns_added"] == 1
    assert summary["duplicates_removed"] == 1
    assert summary["cells_modified"] > 0

    # Verify ordered execution: row 1 duplicates collapsed after trim+normalize_whitespace
    first_row = body["sample_rows"][0]
    assert first_row["label"] == "Hello World"
    assert first_row["amount_is_outlier"] is False
    assert body["sample_rows"][-1]["amount_is_outlier"] is True

    # Preview did NOT create cleaning runs or alter original files
    runs = client.get(f"/api/v1/datasets/{ds_id}/cleaning-runs").json()
    assert runs["meta"]["total"] == 0
    assert storage.get_metadata(raw_key).sha256 == raw_sha_before
    assert storage.get_metadata(pq_key).sha256 == pq_sha_before


def test_cleaning_operation_ordering_and_validation_rejections(client: TestClient) -> None:
    csv_data = b"k,txt,num\n1,  abc  ,10\n2,abc,20\n"
    _, _, ds_id, ver_id = _setup_dataset(client, name="Order Validation", csv_bytes=csv_data)

    # Order A: trim before dedup removes duplicate on txt
    res_a = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/preview",
        json={
            "operations": [
                {"op": "trim_whitespace", "columns": ["txt"]},
                {"op": "remove_duplicates", "subset_columns": ["txt"], "keep": "first"},
            ]
        },
    ).json()
    assert res_a["summary"]["after_rows"] == 1

    # Order B: dedup before trim sees '  abc  ' != 'abc' so keeps both rows
    res_b = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/preview",
        json={
            "operations": [
                {"op": "remove_duplicates", "subset_columns": ["txt"], "keep": "first"},
                {"op": "trim_whitespace", "columns": ["txt"]},
            ]
        },
    ).json()
    assert res_b["summary"]["after_rows"] == 2

    # Invalid column rejected
    assert (
        client.post(
            f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/preview",
            json={"operations": [{"op": "trim_whitespace", "columns": ["missing_col"]}]},
        ).status_code
        == 422
    )

    # Unknown operation rejected
    assert (
        client.post(
            f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/preview",
            json={"operations": [{"op": "exec_sql", "sql": "DROP TABLE users"}]},
        ).status_code
        == 422
    )

    # Dropping non-empty column rejected
    assert (
        client.post(
            f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/preview",
            json={"operations": [{"op": "drop_empty_columns", "columns": ["txt"]}]},
        ).status_code
        == 422
    )


def test_safe_vs_strict_cast_apply_immutability_and_idempotency(
    client: TestClient, test_settings: Settings
) -> None:
    csv_data = b"rec_id,val,num\n1,10,5\n2,bad_value,6\n3,30,7\n4,40,8\n5,50,1000\n"
    ws_id, proj_id, ds_id, ver_id = _setup_dataset(client, name="Cast Apply DS", csv_bytes=csv_data)

    storage = get_storage_backend(test_settings)
    base_key = f"workspaces/{ws_id}/projects/{proj_id}/datasets/{ds_id}/versions/{ver_id}"
    raw_key = f"{base_key}/raw.csv"
    pq_key = f"{base_key}/data.parquet"
    raw_sha_before = storage.get_metadata(raw_key).sha256
    pq_sha_before = storage.get_metadata(pq_key).sha256

    # 1. Safe cast preserves 'bad_value' rather than silently dropping it
    safe_preview = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/preview",
        json={
            "operations": [
                {
                    "op": "cast_column_type",
                    "column": "val",
                    "target_type": "INTEGER",
                    "mode": "safe",
                }
            ]
        },
    )
    assert safe_preview.status_code == 200
    safe_body = safe_preview.json()
    assert safe_body["summary"]["safe_to_apply"] is True
    assert safe_body["summary"]["conversion_failures"][0]["failed_count"] == 1
    assert safe_body["summary"]["conversion_failures"][0]["preserved_original"] is True
    assert safe_body["sample_rows"][1]["val"] == "bad_value"

    # 2. Strict cast fails cleanly on apply, records FAILED run, and cleans up temp artifacts
    strict_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/apply",
        json={
            "operations": [
                {
                    "op": "cast_column_type",
                    "column": "val",
                    "target_type": "INTEGER",
                    "mode": "strict",
                }
            ]
        },
    )
    assert strict_res.status_code == 422
    failed_run_id = strict_res.json()["error"]["details"]["run_id"]
    failed_run = client.get(f"/api/v1/datasets/{ds_id}/cleaning-runs/{failed_run_id}").json()
    assert failed_run["status"] == "FAILED"
    assert failed_run["error_code"] == "TYPE_CONVERSION_FAILED"

    # 3. Apply valid non-destructive cleaning + outlier clip with idempotency_key
    apply_payload = {
        "idempotency_key": "retry-key-001",
        "operations": [
            {"op": "handle_outliers", "column": "num", "action": "flag"},
            {"op": "handle_outliers", "column": "num", "action": "clip"},
        ],
    }
    apply_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/apply",
        json=apply_payload,
    )
    assert apply_res.status_code == 201
    run = apply_res.json()
    assert run["status"] == "COMPLETED"
    assert run["source_version_id"] == ver_id
    assert run["output_row_count"] == 5
    assert run["output_column_count"] == 4
    assert run["output_checksum_sha256"] is not None
    assert "output_storage_key" not in run

    # Retry with same idempotency_key returns same run idempotently
    retry_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/apply",
        json=apply_payload,
    )
    assert retry_res.status_code == 201
    assert retry_res.json()["id"] == run["id"]

    # Reuse idempotency_key with different config -> 409 Conflict
    conflict_idem = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/apply",
        json={"idempotency_key": "retry-key-001", "operations": [{"op": "remove_empty_rows"}]},
    )
    assert conflict_idem.status_code == 409

    # Verify stored cleaned Parquet checksum matches output_checksum_sha256
    cleaned_key = (
        f"workspaces/{ws_id}/projects/{proj_id}/datasets/{ds_id}/versions/{ver_id}"
        f"/cleaned/{run['id']}/cleaned.parquet"
    )
    assert storage.exists(cleaned_key)
    cleaned_bytes = b"".join(storage.open_stream(cleaned_key))
    assert hashlib.sha256(cleaned_bytes).hexdigest() == run["output_checksum_sha256"]

    # Verify summary & controlled server-side rows endpoint
    summary_res = client.get(f"/api/v1/datasets/{ds_id}/cleaning-runs/{run['id']}/summary")
    assert summary_res.status_code == 200
    assert summary_res.json()["after_rows"] == 5

    rows_res = client.get(f"/api/v1/datasets/{ds_id}/cleaning-runs/{run['id']}/rows?limit=10")
    assert rows_res.status_code == 200
    assert rows_res.json()["rows"][-1]["num_is_outlier"] is True
    assert rows_res.json()["rows"][-1]["num"] < 1000.0

    # Original raw CSV and source analytical Parquet MUST remain 100% unchanged
    assert storage.get_metadata(raw_key).sha256 == raw_sha_before
    assert storage.get_metadata(pq_key).sha256 == pq_sha_before


def test_cleaning_apply_concurrent_requests_reject_duplicate_active_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    csv_data = b"rec_id,label\n1,  Alpha  \n2,  Beta  \n"
    _, _, ds_id, ver_id = _setup_dataset(client, name="Concurrent Clean DS", csv_bytes=csv_data)

    entered = threading.Event()
    release = threading.Event()
    original_pipeline = cleaning_service._execute_cleaning_pipeline

    def paused_once_pipeline(*args, **kwargs):
        if not entered.is_set():
            entered.set()
            assert release.wait(timeout=5.0)
        return original_pipeline(*args, **kwargs)

    monkeypatch.setattr(cleaning_service, "_execute_cleaning_pipeline", paused_once_pipeline)

    payload = {"operations": [{"op": "trim_whitespace", "columns": ["label"]}]}

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(
            client.post,
            f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/apply",
            json=payload,
        )
        assert entered.wait(timeout=5.0)
        second_res = client.post(
            f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/apply",
            json=payload,
        )
        release.set()
        first_res = first_future.result(timeout=5.0)

    assert first_res.status_code == 201
    assert second_res.status_code == 409
    assert second_res.json()["error"]["details"]["code"] == "CONCURRENT_CLEANING_RUN"

    # Distinct configurations on the same version remain allowed
    distinct_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/apply",
        json={"operations": [{"op": "normalize_case", "columns": ["label"], "case_mode": "lower"}]},
    )
    assert distinct_res.status_code == 201
