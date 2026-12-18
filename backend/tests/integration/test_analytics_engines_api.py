"""Integration tests for Phase 5 universal analytics engines, lineage, and sources."""

from __future__ import annotations

import hashlib
import io
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import duckdb
import pytest
from app.core.config import Settings
from app.models.dataset_cleaning_run import DatasetCleaningRun
from app.models.enums import CleaningRunStatus
from app.repositories.dataset_repository import DatasetRepository
from app.services import aggregation_service
from app.storage.factory import get_storage_backend
from fastapi.testclient import TestClient


def _upload_csv(
    client: TestClient,
    *,
    name: str,
    csv_bytes: bytes,
    filename: str = "dataset.csv",
) -> tuple[str, str, str, str]:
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
    assert up.status_code == 201, up.text
    body = up.json()
    return ws["id"], proj["id"], body["dataset"]["id"], body["version"]["id"]


def test_numeric_categorical_grouped_agg_trend_corr_dist_outliers_and_relationships(
    client: TestClient, test_settings: Settings
) -> None:
    csv_data = (
        b"item_id,category,region,event_date,metric_a,metric_b,active\n"
        b"0001,Alpha,North,2025-01-05,10.0,100.0,true\n"
        b"0002,Alpha,North,2025-01-10,20.0,200.0,true\n"
        b"0003,Beta,South,2025-02-12,30.0,300.0,false\n"
        b"0004,Beta,South,2025-02-18,-5.0,-50.0,false\n"
        b"0005,Gamma,East,2025-03-01,0.0,0.0,true\n"
        b"0006,Alpha,North,2025-03-15,15.0,150.0,true\n"
        b"0007,Alpha,North,2025-04-02,25.0,250.0,true\n"
        b"0008,Beta,South,2025-04-20,500.0,5000.0,false\n"
        b'0009,"",West,2025-05-01,,100.0,\n'
        b"0010,,West,,12.0,,false\n"
    )
    ws_id, proj_id, ds_id, ver_id = _upload_csv(
        client, name="Universal Analytics Mix", csv_bytes=csv_data
    )

    storage = get_storage_backend(test_settings)
    raw_key = f"workspaces/{ws_id}/projects/{proj_id}/datasets/{ds_id}/versions/{ver_id}/raw.csv"
    pq_key = (
        f"workspaces/{ws_id}/projects/{proj_id}/datasets/{ds_id}/versions/{ver_id}/data.parquet"
    )
    raw_sha = storage.get_metadata(raw_key).sha256
    pq_sha = storage.get_metadata(pq_key).sha256

    # 1. Numeric analysis: respects identifier safeguard, explicit override, neg/zero
    id_err = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
        json={"columns": ["item_id"]},
    )
    assert id_err.status_code == 422

    num_res = client.post(f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric")
    assert num_res.status_code == 200
    num_body = num_res.json()["result"]
    assert num_body["matched_rows"] == 10
    ma = next(c for c in num_body["columns"] if c["column_name"] == "metric_a")
    assert ma["valid_count"] == 9
    assert ma["missing_count"] == 1
    assert ma["zero_count"] == 1
    assert ma["negative_count"] == 1
    assert ma["variance"] is not None
    assert ma["stddev"] is not None
    assert ma["p10"] is not None

    # 2. Categorical summary distinguishes SQL NULL vs "" empty string & preserves percentages
    cat_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/categorical",
        json={"columns": ["category"], "top_n": 2},
    )
    assert cat_res.status_code == 200
    c0 = cat_res.json()["result"]["columns"][0]
    assert c0["missing_count"] == 1
    assert c0["empty_string_count"] == 1
    assert len(c0["top_values"]) == 2
    assert c0["remaining_distinct_count"] == 2  # Gamma and ""

    # 3. Grouped aggregation across multiple columns, ALL key functions & filters
    agg_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/aggregate",
        json={
            "group_by": ["category", "region"],
            "metrics": [
                {"function": "COUNT", "alias": "rows_cnt"},
                {"column": "category", "function": "COUNT_DISTINCT", "alias": "cats"},
                {"column": "metric_a", "function": "SUM", "alias": "sum_a"},
                {"column": "metric_a", "function": "AVG", "alias": "avg_a"},
                {"column": "metric_a", "function": "MIN", "alias": "min_a"},
                {"column": "metric_a", "function": "MAX", "alias": "max_a"},
                {"column": "metric_a", "function": "MEDIAN", "alias": "med_a"},
                {"column": "metric_a", "function": "STDDEV", "alias": "std_a"},
                {"column": "metric_a", "function": "VARIANCE", "alias": "var_a"},
            ],
            "filters": {
                "logic": "AND",
                "conditions": [{"column": "category", "operator": "is_not_null"}],
            },
            "sort_by": "sum_a",
            "sort_order": "desc",
            "limit": 10,
        },
    )
    assert agg_res.status_code == 200
    agg_body = agg_res.json()["result"]
    assert agg_body["matched_rows"] == 9
    assert agg_body["rows"][0]["category"] == "Beta"
    assert agg_body["rows"][0]["_group_percentage"] > 0

    # Invalid aggregation combinations must return 422
    bad_agg = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/aggregate",
        json={
            "group_by": ["region"],
            "metrics": [{"column": "category", "function": "SUM"}],
        },
    )
    assert bad_agg.status_code == 422

    # 4. Trends across granularities + missing period fill strategies + grouped series
    for gran in ("day", "week", "month", "quarter", "year"):
        tr = client.post(
            f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/trend",
            json={
                "date_column": "event_date",
                "granularity": gran,
                "measures": [
                    {"column": "metric_a", "function": "SUM", "alias": "sum_a"},
                    {"function": "COUNT", "alias": "cnt"},
                ],
                "missing_periods": "null" if gran == "month" else "omit",
            },
        )
        assert tr.status_code == 200
        tr_body = tr.json()["result"]
        assert tr_body["timezone_assumption"] == "naive_utc"
        assert len(tr_body["points"]) >= 1

    # Grouped trend with date range & zero fill
    grouped_tr = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/trend",
        json={
            "date_column": "event_date",
            "granularity": "month",
            "measures": [{"column": "metric_a", "function": "SUM"}],
            "group_by_column": "region",
            "date_range_start": "2025-01-01",
            "date_range_end": "2025-03-31",
            "missing_periods": "zero",
        },
    )
    assert grouped_tr.status_code == 200
    assert any(p["observation_count"] == 0 for p in grouped_tr.json()["result"]["points"])

    # Empty range returns empty points cleanly with warning
    empty_tr = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/trend",
        json={
            "date_column": "event_date",
            "granularity": "month",
            "measures": [{"function": "COUNT"}],
            "date_range_start": "2030-01-01",
            "date_range_end": "2030-02-01",
        },
    )
    assert empty_tr.status_code == 200
    assert empty_tr.json()["result"]["points"] == []

    # 5. Correlation (Pearson & Spearman = 1.0 between metric_a and metric_b)
    corr_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/correlation",
        json={"columns": ["metric_a", "metric_b"], "method": "both"},
    )
    assert corr_res.status_code == 200
    corr_body = corr_res.json()["result"]
    assert corr_body["pairs"][0]["pearson_r"] == 1.0
    assert corr_body["pairs"][0]["spearman_rho"] == 1.0
    assert "causation" in corr_body["disclaimer"].lower()

    # 6. Numeric & Categorical Distributions
    num_dist = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/distribution",
        json={"column": "metric_a", "bins": 5},
    )
    assert num_dist.status_code == 200
    nd_body = num_dist.json()["result"]
    assert nd_body["distribution_kind"] == "numeric"
    assert len(nd_body["numeric"]["bins"]) == 5
    assert sum(b["count"] for b in nd_body["numeric"]["bins"]) == 9

    cat_dist = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/distribution",
        json={"column": "item_id", "top_n": 5},
    )
    assert cat_dist.status_code == 200
    assert cat_dist.json()["result"]["distribution_kind"] == "categorical"

    # 7. Outlier detection (500.0 & 5000.0)
    out_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/outliers",
        json={"method": "both"},
    )
    assert out_res.status_code == 200
    out_body = out_res.json()["result"]
    assert "errors or fraud" in out_body["note"].lower()
    ma_out = next(c for c in out_body["columns"] if c["column_name"] == "metric_a")
    assert ma_out["anomaly_count"] >= 1

    # 8. Relationship discovery & Automatic analysis + quality context
    client.post(f"/api/v1/datasets/{ds_id}/versions/{ver_id}/profile")
    rel_res = client.post(f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/relationships")
    assert rel_res.status_code == 200
    rel_types = {r["relationship_type"] for r in rel_res.json()["result"]["relationships"]}
    assert "numeric_correlation" in rel_types
    assert "temporal_numeric_series" in rel_types

    auto_res = client.post(f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/auto")
    assert auto_res.status_code == 200
    auto_body = auto_res.json()["result"]
    assert auto_body["quality_context"] is not None
    assert len(auto_body["recommended_analyses"]) >= 3
    for rec in auto_body["recommended_analyses"]:
        assert (
            "columns" in rec["config"]
            or "column" in rec["config"]
            or "group_by" in rec["config"]
            or "date_column" in rec["config"]
        )

    # Overview & history checks
    ov = client.get(f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics")
    assert ov.status_code == 200
    assert ov.json()["total_saved"] >= 8

    # Raw CSV & Parquet unchanged
    assert storage.get_metadata(raw_key).sha256 == raw_sha
    assert storage.get_metadata(pq_key).sha256 == pq_sha


def test_source_selection_cleaning_run_offload_idempotency_and_edge_cases(
    client: TestClient, test_settings: Settings, monkeypatch
) -> None:
    # Dataset with whitespace duplicate & bad numeric + cleanable rows
    csv_data = (
        b"code_id,grp,val\n"
        b"01,  North  ,10\n"
        b"01,North,10\n"
        b"02,South,20\n"
        b"03,South,30\n"
        b"04,East,40\n"
        b"05,East,50\n"
    )
    ws_id, proj_id, ds_id, ver_id = _upload_csv(client, name="Source Select DS", csv_bytes=csv_data)

    # Apply cleaning: trim_whitespace + remove_duplicates -> 5 rows instead of 6
    clean_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/cleaning/apply",
        json={
            "operations": [
                {"op": "trim_whitespace", "columns": ["grp"]},
                {"op": "remove_duplicates", "keep": "first"},
            ]
        },
    )
    assert clean_res.status_code == 201
    clean_run_id = clean_res.json()["id"]
    clean_sha = clean_res.json()["output_checksum_sha256"]

    storage = get_storage_backend(test_settings)
    raw_key = f"workspaces/{ws_id}/projects/{proj_id}/datasets/{ds_id}/versions/{ver_id}/raw.csv"
    pq_key = (
        f"workspaces/{ws_id}/projects/{proj_id}/datasets/{ds_id}/versions/{ver_id}/data.parquet"
    )
    cleaned_key = (
        f"workspaces/{ws_id}/projects/{proj_id}/datasets/{ds_id}/versions/{ver_id}"
        f"/cleaned/{clean_run_id}/cleaned.parquet"
    )
    raw_sha_before = storage.get_metadata(raw_key).sha256
    pq_sha_before = storage.get_metadata(pq_key).sha256
    cleaned_sha_before = storage.get_metadata(cleaned_key).sha256

    # Raw version analysis shows sum=160, matched_rows=6
    raw_an = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
        json={"idempotency_key": "idem-raw-num-1"},
    )
    assert raw_an.status_code == 200
    assert raw_an.json()["source_kind"] == "dataset_version"
    assert raw_an.json()["result"]["matched_rows"] == 6
    assert raw_an.json()["result"]["columns"][0]["sum"] == 160.0

    # Idempotent replay returns exact same analysis ID
    replay = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
        json={"idempotency_key": "idem-raw-num-1"},
    )
    assert replay.status_code == 200
    assert replay.json()["analysis"]["id"] == raw_an.json()["analysis"]["id"]

    # Conflict on different config with same idempotency_key
    idem_conf = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
        json={"idempotency_key": "idem-raw-num-1", "cleaning_run_id": clean_run_id},
    )
    assert idem_conf.status_code == 409

    # Cleaned run analysis shows sum=150, matched_rows=5, and records exact clean checksum
    clean_an = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
        json={"cleaning_run_id": clean_run_id},
    )
    assert clean_an.status_code == 200
    c_body = clean_an.json()
    assert c_body["source_kind"] == "cleaning_run"
    assert c_body["source_cleaning_run_id"] == clean_run_id
    assert c_body["source_checksum_sha256"] == clean_sha
    assert c_body["result"]["matched_rows"] == 5
    assert c_body["result"]["columns"][0]["sum"] == 150.0

    # Force StorageBackend offload via low threshold and verify GET /{analysis_id}/result loads it
    monkeypatch.setattr(test_settings, "ANALYTICS_INLINE_RESULT_MAX_BYTES", 50)
    offload_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/categorical",
        json={"cleaning_run_id": clean_run_id, "columns": ["grp"]},
    )
    assert offload_res.status_code == 200
    off_meta = offload_res.json()["analysis"]
    assert off_meta["result_metadata"]["result_inlined"] is False
    assert "result_storage_key" not in off_meta
    fetched = client.get(f"/api/v1/datasets/{ds_id}/analytics/{off_meta['id']}/result")
    assert fetched.status_code == 200
    assert fetched.json()["result"]["columns"][0]["non_null_count"] == 5

    # Reject FAILED cleaning run
    with client.app.state.session_factory() as db:
        bad_run = DatasetCleaningRun(
            workspace_id=uuid.UUID(ws_id),
            project_id=uuid.UUID(proj_id),
            dataset_id=uuid.UUID(ds_id),
            source_version_id=uuid.UUID(ver_id),
            status=CleaningRunStatus.FAILED,
            config_hash="failedhash",
            cleaning_config={"operations": []},
            created_by=uuid.UUID(clean_res.json()["created_by"]),
        )
        db.add(bad_run)
        db.commit()
        bad_run_id = str(bad_run.id)

    rej = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
        json={"cleaning_run_id": bad_run_id},
    )
    assert rej.status_code == 409

    # Non-persisted mode (save_result=false) creates no DatasetAnalysis row
    hist_before = client.get(f"/api/v1/datasets/{ds_id}/analytics/history").json()["meta"]["total"]
    ephem = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
        json={"save_result": False},
    )
    assert ephem.status_code == 200
    assert ephem.json()["persisted"] is False
    assert ephem.json()["analysis"] is None
    assert (
        client.get(f"/api/v1/datasets/{ds_id}/analytics/history").json()["meta"]["total"]
        == hist_before
    )

    # Checksums of all three source artifacts remain untouched
    assert storage.get_metadata(raw_key).sha256 == raw_sha_before
    assert storage.get_metadata(pq_key).sha256 == pq_sha_before
    assert storage.get_metadata(cleaned_key).sha256 == cleaned_sha_before


def test_auto_analysis_dataset_archetypes_nan_inf_large_numbers_and_empty_parquet(
    client: TestClient, test_settings: Settings
) -> None:
    # 1. Numeric-only (with large values and constants)
    _, _, ds_num, ver_num = _upload_csv(
        client,
        name="Numeric Only",
        csv_bytes=(
            b"metric_big,const_num,metric_y\n"
            b"1000000000000,7,2\n"
            b"2000000000000,7,4\n"
            b"3000000000000,7,6\n"
            b"4000000000000,7,8\n"
            b"5000000000000,7,10\n"
        ),
    )
    auto_num = client.post(f"/api/v1/datasets/{ds_num}/versions/{ver_num}/analytics/auto").json()[
        "result"
    ]
    assert "correlation" in auto_num["available_analysis_types"]
    assert "time_trend" not in auto_num["available_analysis_types"]

    # Correlation handles constant numeric column cleanly
    corr_const = client.post(
        f"/api/v1/datasets/{ds_num}/versions/{ver_num}/analytics/correlation",
        json={"columns": ["metric_big", "const_num"]},
    ).json()["result"]
    assert corr_const["constant_columns"] == ["const_num"]
    assert corr_const["pairs"][0]["pearson_r"] is None

    # 2. Categorical-only
    _, _, ds_cat, ver_cat = _upload_csv(
        client,
        name="Cat Only",
        csv_bytes=b"dept,status\nENG,open\nENG,closed\nHR,open\n",
    )
    auto_cat = client.post(f"/api/v1/datasets/{ds_cat}/versions/{ver_cat}/analytics/auto").json()[
        "result"
    ]
    assert "categorical_summary" in auto_cat["available_analysis_types"]
    assert "numeric_summary" not in auto_cat["available_analysis_types"]

    # 3. Identifier-only
    _, _, ds_id_only, ver_id_only = _upload_csv(
        client,
        name="ID Only",
        csv_bytes=b"employee_id,order_code\n001,A1\n002,A2\n003,A3\n",
    )
    auto_id = client.post(
        f"/api/v1/datasets/{ds_id_only}/versions/{ver_id_only}/analytics/auto"
    ).json()["result"]
    assert "numeric_summary" not in auto_id["available_analysis_types"]
    assert len(auto_id["column_classifications"]["identifier_columns"]) == 2

    # 4. Parquet with NaN/Inf + all-null numeric + 0-row edge case
    storage = get_storage_backend(test_settings)
    ws_id, proj_id, ds_edge, ver_edge = _upload_csv(
        client, name="Edge Cases", csv_bytes=b"k,v,all_null\nA,1.0,\nB,2.0,\n"
    )
    with client.app.state.session_factory() as db:
        ver_obj = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=uuid.UUID(ws_id),
            project_id=uuid.UUID(proj_id),
            dataset_id=uuid.UUID(ds_edge),
            version_id=uuid.UUID(ver_edge),
        )
        assert ver_obj is not None and ver_obj.analytical_storage_key is not None
        pq_tmp = test_settings.CSV_TEMP_DIR / "p5_nan_edge.parquet"
        pq_tmp.parent.mkdir(parents=True, exist_ok=True)
        conn = duckdb.connect(":memory:")
        conn.execute(
            "COPY ("
            "SELECT 'A' AS k, 10.0 AS v, CAST(NULL AS DOUBLE) AS all_null "
            "UNION ALL SELECT 'B', CAST('NaN' AS DOUBLE), CAST(NULL AS DOUBLE) "
            "UNION ALL SELECT 'C', CAST('Infinity' AS DOUBLE), CAST(NULL AS DOUBLE) "
            "UNION ALL SELECT 'D', 20.0, CAST(NULL AS DOUBLE)"
            ") TO ? (FORMAT PARQUET)",
            [str(pq_tmp)],
        )
        conn.close()
        with pq_tmp.open("rb") as h:
            storage.save_stream(ver_obj.analytical_storage_key, h, overwrite=True)
        pq_tmp.unlink(missing_ok=True)
        ver_obj.schema_metadata = {
            "columns": [
                {"name": "k", "inferred_type": "TEXT", "is_identifier_like": False},
                {"name": "v", "inferred_type": "DECIMAL", "is_identifier_like": False},
                {"name": "all_null", "inferred_type": "DECIMAL", "is_identifier_like": False},
            ]
        }
        db.commit()

    nan_num = client.post(
        f"/api/v1/datasets/{ds_edge}/versions/{ver_edge}/analytics/numeric"
    ).json()["result"]
    v_col = next(c for c in nan_num["columns"] if c["column_name"] == "v")
    null_col = next(c for c in nan_num["columns"] if c["column_name"] == "all_null")
    assert v_col["non_finite_count"] == 2
    assert v_col["mean"] == 15.0
    assert null_col["valid_count"] == 0
    assert null_col["mean"] is None

    # Now swap 0-row Parquet cleanly and confirm auto_analysis + numeric do not error
    with client.app.state.session_factory() as db:
        ver_obj2 = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=uuid.UUID(ws_id),
            project_id=uuid.UUID(proj_id),
            dataset_id=uuid.UUID(ds_edge),
            version_id=uuid.UUID(ver_edge),
        )
        pq_zero = test_settings.CSV_TEMP_DIR / "p5_zero_edge.parquet"
        conn_z = duckdb.connect(":memory:")
        conn_z.execute(
            "COPY (SELECT CAST(NULL AS VARCHAR) AS k, CAST(NULL AS DOUBLE) AS v WHERE FALSE) "
            "TO ? (FORMAT PARQUET)",
            [str(pq_zero)],
        )
        conn_z.close()
        assert ver_obj2 is not None and ver_obj2.analytical_storage_key is not None
        with pq_zero.open("rb") as hz:
            storage.save_stream(ver_obj2.analytical_storage_key, hz, overwrite=True)
        pq_zero.unlink(missing_ok=True)
        db.commit()

    auto_zero = client.post(
        f"/api/v1/datasets/{ds_edge}/versions/{ver_edge}/analytics/auto"
    ).json()["result"]
    assert auto_zero["available_analysis_types"] == []
    assert auto_zero["recommended_analyses"] == []
    _ = hashlib.sha256(b"done").hexdigest()


def test_trend_invalid_dates_insufficient_correlation_outliers_and_concurrency(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Mix valid dates with an unparseable date string in row 4 (falls back to VARCHAR)
    csv_data = (
        b"dt,x,y,const_v\n"
        b"2025-01-01,10,100,5\n"
        b"2025-02-01,20,200,5\n"
        b"2025-03-01,30,300,5\n"
        b"not_a_date,40,400,5\n"
    )
    ws_id, proj_id, ds_id, ver_id = _upload_csv(client, name="Trend Invalid DS", csv_bytes=csv_data)

    # Mark dt column as DATE in schema_metadata so trend accepts it and counts invalid_date_count=1
    with client.app.state.session_factory() as db:
        ver = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=uuid.UUID(ws_id),
            project_id=uuid.UUID(proj_id),
            dataset_id=uuid.UUID(ds_id),
            version_id=uuid.UUID(ver_id),
        )
        assert ver is not None
        cols = list((ver.schema_metadata or {}).get("columns", []))
        for c in cols:
            if c["name"] == "dt":
                c["inferred_type"] = "DATE"
        ver.schema_metadata = {"columns": cols}
        db.commit()

    tr_res = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/trend",
        json={
            "date_column": "dt",
            "granularity": "month",
            "measures": [{"column": "x", "function": "SUM"}],
        },
    )
    assert tr_res.status_code == 200
    assert tr_res.json()["result"]["invalid_date_count"] == 1
    assert tr_res.json()["result"]["valid_date_count"] == 3

    # Correlation insufficient sample size (4 < min_sample_size=10)
    insuff_corr = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/correlation",
        json={"columns": ["x", "y"], "min_sample_size": 10},
    )
    assert insuff_corr.status_code == 200
    assert insuff_corr.json()["result"]["pairs"][0]["pearson_r"] is None
    assert "INSUFFICIENT_SAMPLE_SIZE" in insuff_corr.json()["result"]["pairs"][0]["warnings"][0]

    # Constant column outliers safely return 0 with warning
    const_out = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/outliers",
        json={"columns": ["const_v"], "min_observations": 3},
    )
    assert const_out.status_code == 200
    c_out = const_out.json()["result"]["columns"][0]
    assert c_out["anomaly_count"] == 0
    assert len(c_out["warnings"]) >= 1

    # Failed analysis run persists FAILED record cleanly instead of COMPLETED
    bad_fail = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
        json={"columns": ["nonexistent_col"]},
    )
    assert bad_fail.status_code == 422
    hist_failed = client.get(f"/api/v1/datasets/{ds_id}/analytics/history?status=FAILED").json()[
        "items"
    ]
    assert len(hist_failed) >= 1
    assert hist_failed[0]["error_code"] == "INVALID_COLUMN_REFERENCE"

    # Concurrent identical requests reject second request cleanly with 409 CONCURRENT_ANALYSIS_RUN
    entered = threading.Event()
    release = threading.Event()
    orig_num = aggregation_service.run_numeric_analysis

    def paused_numeric(*args, **kwargs):
        if not entered.is_set():
            entered.set()
            assert release.wait(timeout=5.0)
        return orig_num(*args, **kwargs)

    monkeypatch.setattr("app.services.analytics_service.run_numeric_analysis", paused_numeric)
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(
            client.post,
            f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
            json={"columns": ["x"]},
        )
        assert entered.wait(timeout=5.0)
        f2 = client.post(
            f"/api/v1/datasets/{ds_id}/versions/{ver_id}/analytics/numeric",
            json={"columns": ["x"]},
        )
        release.set()
        res1 = f1.result(timeout=5.0)

    assert res1.status_code == 200
    assert f2.status_code == 409
    assert f2.json()["error"]["details"]["code"] == "CONCURRENT_ANALYSIS_RUN"
