"""Integration tests for Phase 9 dataset, analytical & 12-widget dashboard exports."""

from __future__ import annotations

import csv
import hashlib
import io
import uuid
from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.export_job import ExportJob
from app.storage.factory import get_storage_backend
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from tests.conftest import drop_all_tables


def _upload(
    client: TestClient,
    project_id: str,
    *,
    name: str | None = None,
    dataset_id: str | None = None,
    filename: str = "data.csv",
    csv_bytes: bytes,
) -> dict:
    data: dict[str, str] = {}
    if name is not None:
        data["name"] = name
    if dataset_id is not None:
        data["dataset_id"] = dataset_id
    res = client.post(
        f"/api/v1/projects/{project_id}/datasets/upload",
        data=data,
        files={"file": (filename, io.BytesIO(csv_bytes), "text/csv")},
    )
    assert res.status_code in (200, 201), res.text
    return res.json()


def test_dataset_exports_all_formats_safety_idempotency_async_cancel_expiry(
    test_settings: Settings,
) -> None:
    custom = test_settings.model_copy(update={"EXPORT_MAX_PDF_ROWS": 3, "EXPORT_MAX_ROWS": 100})
    app = create_app(settings_override=custom)
    Base.metadata.create_all(bind=app.state.engine)
    storage = get_storage_backend(custom)
    try:
        with TestClient(app) as client:
            ws = client.post("/api/v1/workspaces", json={"name": "P9 Dataset Exp WS"}).json()
            proj = client.post(
                f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P9 Exp Proj"}
            ).json()
            pid = proj["id"]

            csv_v1 = (
                "record_id,region,amount,cost,event_date,note\n"
                '00101,North,100.5,40.0,2025-01-05,"=CMD|calc"\n'
                '00102,South,-25.0,10.0,2025-01-06,"Café €100, ""ok"""\n'
                "00103,North,200.0,80.0,2025-01-10,+1+1\n"
                "00104,West,50.0,20.0,2025-02-01,@SUM(A1)\n"
            ).encode()
            up1 = _upload(client, pid, name="Metrics Feed", filename="v1.csv", csv_bytes=csv_v1)
            ds_id, v1_id = up1["dataset"]["id"], up1["version"]["id"]

            csv_v2 = (
                b"record_id,region,amount,cost,event_date,note\n"
                b"00101,North,120.5,42.0,2025-01-05,clean\n"
                b"00105,East,300.0,90.0,2025-02-15,updated\n"
            )
            up2 = _upload(client, pid, dataset_id=ds_id, filename="v2.csv", csv_bytes=csv_v2)
            v2_id = up2["version"]["id"]

            # Clean v1 & promote v2 (confirming historical v1 AND active v2 remain exportable)
            clean1 = client.post(
                f"/api/v1/datasets/{ds_id}/versions/{v1_id}/cleaning/apply",
                json={
                    "operations": [
                        {"op": "normalize_case", "columns": ["region"], "case_mode": "upper"}
                    ]
                },
            )
            assert clean1.status_code == 201
            clean_id = clean1.json()["id"]
            assert (
                client.post(
                    f"/api/v1/datasets/{ds_id}/versions/{v2_id}/promote", json={}
                ).status_code
                == 200
            )

            # 1. Non-persisting preview with filter & selected columns
            filt = {
                "logic": "AND",
                "conditions": [{"column": "region", "operator": "equals", "value": "North"}],
            }
            prev = client.post(
                f"/api/v1/datasets/{ds_id}/exports/preview",
                json={
                    "version_id": v1_id,
                    "export_scope": "dataset_rows",
                    "export_format": "csv",
                    "selected_columns": ["record_id", "amount", "note"],
                    "filters": filt,
                },
            )
            assert prev.status_code == 200
            assert prev.json()["estimated_row_count"] == 2
            assert prev.json()["can_run_synchronously"] is True
            assert "storage_key" not in prev.text

            # 2. Filtered/sorted CSV: leading zeros, negatives & formula safety
            exp_csv = client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={
                    "version_id": v1_id,
                    "export_scope": "dataset_rows",
                    "export_format": "csv",
                    "selected_columns": ["record_id", "amount", "note"],
                    "sort_by": "record_id",
                    "sort_order": "asc",
                    "idempotency_key": "ds-csv-v1",
                },
            )
            assert exp_csv.status_code == 201
            job_csv = exp_csv.json()
            assert job_csv["status"] == "COMPLETED"
            assert job_csv["download_path"] == f"/api/v1/exports/{job_csv['id']}/download"
            assert "storage_key" not in exp_csv.text

            dl_csv = client.get(job_csv["download_path"])
            assert dl_csv.status_code == 200
            rows = list(csv.reader(io.StringIO(dl_csv.text)))
            assert rows[0] == ["record_id", "amount", "note"]
            assert rows[1] == ["00101", "100.5", "'=CMD|calc"]
            assert rows[2][0] == "00102" and rows[2][1] == "-25.0"
            assert rows[3][2] == "'+1+1"
            assert rows[4][2] == "'@SUM(A1)"

            # Idempotency hit & mismatch conflict
            assert (
                client.post(
                    f"/api/v1/datasets/{ds_id}/exports",
                    json={
                        "version_id": v1_id,
                        "export_scope": "dataset_rows",
                        "export_format": "csv",
                        "selected_columns": ["record_id", "amount", "note"],
                        "sort_by": "record_id",
                        "sort_order": "asc",
                        "idempotency_key": "ds-csv-v1",
                    },
                ).json()["id"]
                == job_csv["id"]
            )
            assert (
                client.post(
                    f"/api/v1/datasets/{ds_id}/exports",
                    json={
                        "version_id": v2_id,
                        "export_scope": "dataset_rows",
                        "export_format": "csv",
                        "idempotency_key": "ds-csv-v1",
                    },
                ).status_code
                == 409
            )

            # 3. Raw original CSV verbatim download & SHA-256 verification
            raw_exp = client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={
                    "version_id": v1_id,
                    "export_scope": "raw_original",
                    "export_format": "csv",
                },
            )
            assert raw_exp.status_code == 201
            dl_raw = client.get(raw_exp.json()["download_path"])
            assert dl_raw.status_code == 200
            assert hashlib.sha256(dl_raw.content).hexdigest() == hashlib.sha256(csv_v1).hexdigest()

            # 4. Cleaned run export to XLSX + inspect openpyxl formatting
            clean_xlsx = client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={
                    "version_id": v1_id,
                    "cleaning_run_id": clean_id,
                    "export_scope": "dataset_rows",
                    "export_format": "xlsx",
                    "selected_columns": ["record_id", "region", "amount"],
                },
            )
            assert clean_xlsx.status_code == 201
            dl_xlsx = client.get(clean_xlsx.json()["download_path"])
            wb = load_workbook(io.BytesIO(dl_xlsx.content))
            assert "Dataset Rows" in wb.sheetnames and "Report Metadata" in wb.sheetnames
            ws_data = wb["Dataset Rows"]
            assert ws_data.freeze_panes == "A2"
            assert ws_data["B2"].value == "NORTH"
            assert ws_data["A2"].value == "00101"

            # 5. Bounded PDF export works <= 3 rows and rejects exceeding EXPORT_MAX_PDF_ROWS
            assert (
                client.post(
                    f"/api/v1/datasets/{ds_id}/exports",
                    json={"version_id": v1_id, "export_format": "pdf", "limit": 2},
                ).status_code
                == 201
            )
            over_pdf = client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={"version_id": v1_id, "export_format": "pdf"},
            )
            assert over_pdf.status_code == 422
            assert over_pdf.json()["error"]["code"] == "EXPORT_LIMIT_EXCEEDED"

            # 6. Empty result CSV export (0 matched rows) yields headers cleanly
            empty_exp = client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={
                    "version_id": v1_id,
                    "export_format": "csv",
                    "selected_columns": ["record_id", "region"],
                    "filters": {
                        "logic": "AND",
                        "conditions": [
                            {"column": "region", "operator": "equals", "value": "NO_SUCH_REGION"}
                        ],
                    },
                },
            )
            assert empty_exp.status_code == 201
            dl_empty = client.get(empty_exp.json()["download_path"])
            assert dl_empty.text.strip() == "record_id,region"

            # 7. Background async execution (`prefer_async=True` returns 202 and completes)
            async_exp = client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={
                    "version_id": v2_id,
                    "export_scope": "dataset_rows",
                    "export_format": "csv",
                    "prefer_async": True,
                },
            )
            assert async_exp.status_code == 202
            async_id = async_exp.json()["id"]
            assert client.get(f"/api/v1/exports/{async_id}").json()["status"] == "COMPLETED"

            # 8. Job cancellation of PENDING job
            with app.state.session_factory() as db:
                pending_job = ExportJob(
                    id=uuid.uuid4(),
                    workspace_id=uuid.UUID(ws["id"]),
                    project_id=uuid.UUID(pid),
                    requested_by=uuid.UUID(up1["version"]["created_by"]),
                    export_type="dataset_rows",
                    export_format="csv",
                    dataset_id=uuid.UUID(ds_id),
                    dataset_version_id=uuid.UUID(v1_id),
                    config_hash="z" * 64,
                    output_filename="pending.csv",
                    content_type="text/csv",
                    status="PENDING",
                )
                db.add(pending_job)
                db.commit()
                pending_id = str(pending_job.id)
            can_res = client.post(f"/api/v1/exports/{pending_id}/cancel")
            assert can_res.status_code == 200
            assert can_res.json()["status"] == "CANCELLED"

            # 9. Expiry & cleanup remove storage artifact and block download cleanly (410)
            with app.state.session_factory() as db:
                target_job = db.get(ExportJob, uuid.UUID(job_csv["id"]))
                assert target_job is not None and target_job.artifact_storage_key
                expired_key = target_job.artifact_storage_key
                target_job.expires_at = datetime.now(UTC) - timedelta(minutes=5)
                db.commit()
            assert storage.exists(expired_key)
            dl_expired = client.get(f"/api/v1/exports/{job_csv['id']}/download")
            assert dl_expired.status_code == 410
            assert dl_expired.json()["error"]["code"] == "EXPORT_ARTIFACT_EXPIRED"
            assert not storage.exists(expired_key)

            # Project cleanup-expired sweeps another past-TTL job
            with app.state.session_factory() as db:
                j2 = db.get(ExportJob, uuid.UUID(raw_exp.json()["id"]))
                assert j2 is not None and j2.artifact_storage_key
                k2 = j2.artifact_storage_key
                j2.expires_at = datetime.now(UTC) - timedelta(minutes=2)
                db.commit()
            cln = client.post(f"/api/v1/projects/{pid}/exports/cleanup-expired")
            assert cln.status_code == 200
            assert cln.json()["expired_jobs_count"] == 1
            assert cln.json()["deleted_artifacts_count"] == 1
            assert not storage.exists(k2)

            # 10. Source checksum tampering blocks export rather than exporting corrupted files
            with app.state.session_factory() as db:
                from app.models.dataset_version import DatasetVersion

                dv = db.get(DatasetVersion, uuid.UUID(v2_id))
                assert dv is not None
                dv.checksum_sha256 = "0" * 64
                db.commit()
            chk_fail = client.post(
                f"/api/v1/datasets/{ds_id}/exports",
                json={"version_id": v2_id, "export_format": "csv"},
            )
            assert chk_fail.status_code == 409
            assert chk_fail.json()["error"]["code"] == "EXPORT_SOURCE_CHECKSUM_MISMATCH"
    finally:
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()


def test_analytical_reports_match_phase5_and_12_widget_dashboard_exports(
    client: TestClient,
) -> None:
    ws = client.post("/api/v1/workspaces", json={"name": "P9 Dash & Analytics WS"}).json()
    proj = client.post(
        f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P9 Dash Proj"}
    ).json()
    pid = proj["id"]

    csv1 = (
        b"item_id,category,metric_x,metric_y,obs_date\n"
        b"A01,Alpha,10,100,2025-01-05\n"
        b"A02,Alpha,20,200,2025-01-12\n"
        b"A03,Beta,30,290,2025-02-02\n"
        b"A04,Beta,40,410,2025-02-18\n"
        b"A05,Gamma,55,540,2025-03-04\n"
        b"A06,Gamma,250,2400,2025-03-19\n"
    )
    csv2 = csv1 + b"A07,Delta,60,610,2025-04-01\n"
    u1 = _upload(client, pid, name="Telemetry", filename="t1.csv", csv_bytes=csv1)
    ds_id, v1_id = u1["dataset"]["id"], u1["version"]["id"]
    u2 = _upload(client, pid, dataset_id=ds_id, filename="t2.csv", csv_bytes=csv2)
    v2_id = u2["version"]["id"]

    assert client.post(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/profile").status_code == 200
    assert client.post(f"/api/v1/datasets/{ds_id}/versions/{v2_id}/profile").status_code == 200

    # Compare Phase 5 direct numeric calculation vs analytical export CSV
    p5_num = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{v1_id}/analytics/numeric",
        json={"columns": ["metric_x"], "save_result": False},
    ).json()["result"]["columns"][0]
    rep_num = client.post(
        f"/api/v1/datasets/{ds_id}/exports",
        json={
            "version_id": v1_id,
            "export_scope": "analytical_report",
            "export_format": "csv",
            "analytical_report": {"report_type": "numeric", "numeric_columns": ["metric_x"]},
        },
    )
    assert rep_num.status_code == 201
    dl_num_rows = list(csv.reader(io.StringIO(client.get(rep_num.json()["download_path"]).text)))
    metric_row = next(r for r in dl_num_rows if r and r[0] == "metric_x")
    assert float(metric_row[8]) == float(p5_num["sum"])
    assert float(metric_row[5]) == float(p5_num["mean"])

    # Exercise ALL remaining 10 analytical report types cleanly
    other_reports = [
        {"report_type": "overview"},
        {"report_type": "categorical", "categorical_column": "category"},
        {
            "report_type": "grouped_aggregation",
            "group_by": ["category"],
            "metrics": [{"column": "metric_x", "function": "SUM", "alias": "sum_x"}],
        },
        {
            "report_type": "trend",
            "date_column": "obs_date",
            "granularity": "month",
            "metrics": [{"column": "metric_x", "function": "SUM", "alias": "sum_x"}],
        },
        {"report_type": "correlation", "correlation_columns": ["metric_x", "metric_y"]},
        {"report_type": "distribution", "distribution_column": "metric_x", "bins": 4},
        {"report_type": "outliers", "outlier_columns": ["metric_x"], "outlier_method": "iqr"},
        {"report_type": "relationships"},
        {"report_type": "quality"},
        {"report_type": "version_comparison", "target_version_id": v2_id},
    ]
    for rspec in other_reports:
        fmt = "xlsx" if rspec["report_type"] in ("overview", "grouped_aggregation") else "pdf"
        r = client.post(
            f"/api/v1/datasets/{ds_id}/exports",
            json={
                "version_id": v1_id,
                "export_scope": "analytical_report",
                "export_format": fmt,
                "analytical_report": rspec,
            },
        )
        assert r.status_code == 201, f"Failed {rspec}: {r.text}"
        blob = client.get(r.json()["download_path"]).content
        if fmt == "pdf":
            assert blob.startswith(b"%PDF-")
        else:
            assert len(load_workbook(io.BytesIO(blob)).sheetnames) >= 2

    # Build a 12-widget dashboard covering ALL widget & chart types + 1 hidden widget
    src = {"dataset_id": ds_id, "dataset_version_id": v1_id, "allowed_filter_columns": ["category"]}
    widgets_spec = [
        {
            "title": "KPI Total",
            "widget_type": "kpi",
            "position_x": 0,
            "position_y": 0,
            "width": 4,
            "height": 2,
            "data_source": src,
            "configuration": {"metric": {"column": "metric_x", "function": "SUM"}},
        },
        {
            "title": "Summary Table",
            "widget_type": "table",
            "position_x": 4,
            "position_y": 0,
            "width": 8,
            "height": 4,
            "data_source": src,
            "configuration": {"columns": ["item_id", "category", "metric_x"], "page_size": 10},
        },
        {
            "title": "Bar Category",
            "widget_type": "chart",
            "chart_type": "bar",
            "position_x": 0,
            "position_y": 4,
            "width": 6,
            "height": 4,
            "data_source": src,
            "configuration": {
                "dimension_column": "category",
                "measures": [{"column": "metric_x", "function": "SUM"}],
            },
        },
        {
            "title": "Line Trend",
            "widget_type": "chart",
            "chart_type": "line",
            "position_x": 6,
            "position_y": 4,
            "width": 6,
            "height": 4,
            "data_source": src,
            "configuration": {
                "date_column": "obs_date",
                "granularity": "month",
                "measures": [{"column": "metric_x", "function": "SUM"}],
            },
        },
        {
            "title": "Area Trend",
            "widget_type": "chart",
            "chart_type": "area",
            "position_x": 0,
            "position_y": 8,
            "width": 6,
            "height": 4,
            "data_source": src,
            "configuration": {
                "date_column": "obs_date",
                "granularity": "month",
                "measures": [{"column": "metric_y", "function": "AVG"}],
            },
        },
        {
            "title": "Pie Share",
            "widget_type": "chart",
            "chart_type": "pie",
            "position_x": 6,
            "position_y": 8,
            "width": 6,
            "height": 4,
            "data_source": src,
            "configuration": {
                "dimension_column": "category",
                "measure": {"column": "metric_x", "function": "SUM"},
            },
        },
        {
            "title": "Donut Share",
            "widget_type": "chart",
            "chart_type": "donut",
            "position_x": 0,
            "position_y": 12,
            "width": 6,
            "height": 4,
            "data_source": src,
            "configuration": {
                "dimension_column": "category",
                "measure": {"column": "metric_y", "function": "SUM"},
            },
        },
        {
            "title": "Histogram X",
            "widget_type": "chart",
            "chart_type": "histogram",
            "position_x": 6,
            "position_y": 12,
            "width": 6,
            "height": 4,
            "data_source": src,
            "configuration": {"column": "metric_x", "bins": 4},
        },
        {
            "title": "Scatter XY",
            "widget_type": "chart",
            "chart_type": "scatter",
            "position_x": 0,
            "position_y": 16,
            "width": 6,
            "height": 4,
            "data_source": src,
            "configuration": {"x_column": "metric_x", "y_column": "metric_y"},
        },
        {
            "title": "Heatmap Corr",
            "widget_type": "chart",
            "chart_type": "heatmap",
            "position_x": 6,
            "position_y": 16,
            "width": 6,
            "height": 4,
            "data_source": src,
            "configuration": {"mode": "correlation_matrix", "columns": ["metric_x", "metric_y"]},
        },
        {
            "title": "Data Quality Panel",
            "widget_type": "quality",
            "position_x": 0,
            "position_y": 20,
            "width": 6,
            "height": 3,
            "data_source": src,
            "configuration": {"max_issues": 10},
        },
        {
            "title": "Analyst Note",
            "widget_type": "text",
            "position_x": 6,
            "position_y": 20,
            "width": 6,
            "height": 3,
            "data_source": {},
            "configuration": {"content": "Deterministic observation."},
        },
        {
            "title": "Secret Hidden Widget",
            "widget_type": "text",
            "position_x": 0,
            "position_y": 23,
            "width": 4,
            "height": 2,
            "is_visible": False,
            "data_source": {},
            "configuration": {"content": "Must never export!"},
        },
    ]
    dash = client.post(
        f"/api/v1/projects/{pid}/dashboards",
        json={"name": "Published Board V1", "description": "Pub Desc V1", "widgets": widgets_spec},
    )
    assert dash.status_code == 201, dash.text
    dash_id = dash.json()["id"]
    hidden_wid = next(
        w["id"] for w in dash.json()["widgets"] if w["title"] == "Secret Hidden Widget"
    )
    assert client.post(f"/api/v1/dashboards/{dash_id}/publish").status_code == 200

    # Mutate draft AFTER publish; published export must NEVER leak draft!
    assert (
        client.patch(
            f"/api/v1/dashboards/{dash_id}",
            json={"name": "TOP SECRET DRAFT NAME"},
        ).status_code
        == 200
    )

    pub_pdf = client.post(
        f"/api/v1/dashboards/{dash_id}/exports",
        json={"export_format": "pdf", "snapshot": "published"},
    )
    assert pub_pdf.status_code == 201, pub_pdf.text
    pdf_bytes = client.get(pub_pdf.json()["download_path"]).content
    assert pdf_bytes.startswith(b"%PDF-")

    pub_xlsx = client.post(
        f"/api/v1/dashboards/{dash_id}/exports",
        json={"export_format": "xlsx", "snapshot": "published"},
    )
    assert pub_xlsx.status_code == 201
    wb_dash = load_workbook(io.BytesIO(client.get(pub_xlsx.json()["download_path"]).content))
    assert "Dashboard Summary" in wb_dash.sheetnames
    assert "KPI Values" in wb_dash.sheetnames
    assert "Text Insights" in wb_dash.sheetnames
    assert "Data Quality" in wb_dash.sheetnames
    summary_vals = [wb_dash["Dashboard Summary"][f"B{r}"].value for r in range(2, 6)]
    assert "Published Board V1" in summary_vals
    assert "TOP SECRET DRAFT NAME" not in str(summary_vals)
    assert "Secret Hidden Widget" not in wb_dash.sheetnames

    # Hidden widget explicit selection rejected; strict CSV on charts rejected (422)
    assert (
        client.post(
            f"/api/v1/dashboards/{dash_id}/exports",
            json={"export_format": "pdf", "widget_ids": [hidden_wid]},
        ).status_code
        == 403
    )
    strict_csv = client.post(
        f"/api/v1/dashboards/{dash_id}/exports",
        json={"export_format": "csv", "snapshot": "published", "strict_format_compatibility": True},
    )
    assert strict_csv.status_code == 422
    assert strict_csv.json()["error"]["code"] == "EXPORT_FORMAT_UNSUPPORTED"
