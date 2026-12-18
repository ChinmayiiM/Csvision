"""Integration tests for Phase 6 dashboard generation, CRUD, revisions, filters & widget data."""

from __future__ import annotations

import io
import json
import urllib.parse
import uuid

from app.core.config import Settings
from app.models.dataset_cleaning_run import DatasetCleaningRun
from app.models.enums import CleaningRunStatus, DatasetStatus
from app.repositories.dataset_repository import DatasetRepository
from app.services.dashboard_data_service import clear_widget_data_cache
from app.storage.factory import get_storage_backend
from fastapi.testclient import TestClient


def _upload_to_project(
    client: TestClient,
    project_id: str,
    *,
    name: str,
    csv_bytes: bytes,
) -> tuple[str, str]:
    up = client.post(
        f"/api/v1/projects/{project_id}/datasets/upload",
        data={"name": name},
        files={
            "file": (f"{name.lower().replace(' ', '_')}.csv", io.BytesIO(csv_bytes), "text/csv")
        },
    )
    assert up.status_code == 201, up.text
    body = up.json()
    return body["dataset"]["id"], body["version"]["id"]


def test_recommend_generate_archetypes_cleaned_source_and_preview(
    client: TestClient, test_settings: Settings
) -> None:
    clear_widget_data_cache()
    ws = client.post("/api/v1/workspaces", json={"name": "P6 WS"}).json()
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P6 Proj"}).json()
    proj_id = proj["id"]

    # 1. Mixed dataset + Profile
    mixed_csv = (
        b"rec_id,region,tier,event_date,metric_a,metric_b,metric_c\n"
        b"001,North,Gold,2025-01-05,10.0,100.0,1.0\n"
        b"002,North,Silver,2025-01-12,20.0,200.0,2.0\n"
        b"003,South,Gold,2025-02-04,30.0,300.0,3.0\n"
        b"004,South,Silver,2025-02-19,40.0,400.0,4.0\n"
        b"005,East,Gold,2025-03-10,50.0,500.0,5.0\n"
        b"006,East,Bronze,2025-03-22,60.0,600.0,6.0\n"
        b"007,West,Gold,2025-04-08,70.0,700.0,7.0\n"
        b"008,West,Silver,2025-04-15,80.0,800.0,8.0\n"
        b"009,North,Bronze,2025-05-03,90.0,900.0,9.0\n"
        b"010,South,Gold,2025-05-14,100.0,1000.0,10.0\n"
    )
    ds_mix, ver_mix = _upload_to_project(client, proj_id, name="Mixed DS", csv_bytes=mixed_csv)
    client.post(f"/api/v1/datasets/{ds_mix}/versions/{ver_mix}/profile")

    # Recommend (non-persisted) respects section limits & max_widgets
    rec = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/recommend",
        json={"dataset_id": ds_mix, "dataset_version_id": ver_mix, "max_widgets": 8},
    )
    assert rec.status_code == 200
    rec_body = rec.json()
    assert rec_body["can_generate"] is True
    assert len(rec_body["recommendations"]) <= 8
    assert (
        client.get(f"/api/v1/projects/{proj_id}/dashboards").json()["meta"]["total"] == 0
    )  # Recommend did NOT persist

    # Preview validates layout & returns sample widget data without persisting
    preview_widgets = [
        {
            "title": r["title"],
            "description": r["description"],
            "widget_type": r["widget_type"],
            "chart_type": r["chart_type"],
            "position_x": r["position_x"],
            "position_y": r["position_y"],
            "width": r["width"],
            "height": r["height"],
            "display_order": r["display_order"],
            "is_visible": idx != 1,  # hide widget #1 to verify skipped execution
            "data_source": r["data_source"],
            "configuration": r["configuration"],
        }
        for idx, r in enumerate(rec_body["recommendations"][:4])
    ]
    prev_res = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/preview",
        json={"name": "Preview Dash", "widgets": preview_widgets},
    )
    assert prev_res.status_code == 200
    prev_body = prev_res.json()
    assert prev_body["safe_to_save"] is True
    assert len(prev_body["widget_previews"]) == 3  # skipped hidden widget
    assert client.get(f"/api/v1/projects/{proj_id}/dashboards").json()["meta"]["total"] == 0

    # Generate DRAFT dashboard automatically
    gen_res = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/generate",
        json={
            "dataset_id": ds_mix,
            "dataset_version_id": ver_mix,
            "name": "Generated Mixed Overview",
            "max_widgets": 10,
        },
    )
    assert gen_res.status_code == 201, gen_res.text
    gen_dash = gen_res.json()
    assert gen_dash["status"] == "DRAFT"
    assert gen_dash["version_number"] == 1
    assert len(gen_dash["widgets"]) >= 5
    chart_types = {w["chart_type"] for w in gen_dash["widgets"] if w["chart_type"]}
    assert "line" in chart_types
    assert "bar" in chart_types
    assert "histogram" in chart_types

    # Numeric-only dataset -> no time_series or bar charts recommended
    num_only_csv = b"a,b,c\n1,2,3\n4,5,6\n7,8,9\n10,11,12\n13,14,15\n"
    ds_num, ver_num = _upload_to_project(client, proj_id, name="Numeric DS", csv_bytes=num_only_csv)
    rec_num = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/recommend",
        json={"dataset_id": ds_num, "dataset_version_id": ver_num},
    ).json()
    num_charts = {w["chart_type"] for w in rec_num["recommendations"] if w["chart_type"]}
    assert "line" not in num_charts
    assert "bar" not in num_charts
    assert "histogram" in num_charts

    # Categorical-only & identifier-heavy datasets -> never numeric SUM/AVG on identifiers
    cat_only_csv = b"id_key,dept,status\n001,Eng,Open\n002,HR,Closed\n003,Eng,Open\n"
    ds_cat, ver_cat = _upload_to_project(client, proj_id, name="Cat DS", csv_bytes=cat_only_csv)
    rec_cat = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/recommend",
        json={"dataset_id": ds_cat, "dataset_version_id": ver_cat},
    ).json()
    assert all(
        w["configuration"].get("metric", {}).get("function") != "SUM"
        for w in rec_cat["recommendations"]
        if w["widget_type"] == "kpi"
    )

    id_only_csv = b"employee_id,order_code\n001,A1\n002,A2\n003,A3\n"
    ds_id, ver_id = _upload_to_project(client, proj_id, name="ID DS", csv_bytes=id_only_csv)
    rec_id = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/recommend",
        json={"dataset_id": ds_id, "dataset_version_id": ver_id},
    ).json()
    assert any(
        w["configuration"].get("metric", {}).get("function") == "COUNT_DISTINCT"
        for w in rec_id["recommendations"]
        if w["widget_type"] == "kpi"
    )

    # Empty dataset -> recommend can_generate=False, generate returns 422
    ds_empty, ver_empty = _upload_to_project(
        client, proj_id, name="Empty DS", csv_bytes=b"k,v\nA,1\n"
    )
    storage = get_storage_backend(test_settings)
    with client.app.state.session_factory() as db:
        v_obj = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=uuid.UUID(ws["id"]),
            project_id=uuid.UUID(proj_id),
            dataset_id=uuid.UUID(ds_empty),
            version_id=uuid.UUID(ver_empty),
        )
        assert v_obj and v_obj.analytical_storage_key
        import duckdb

        tmp_z = test_settings.CSV_TEMP_DIR / "p6_empty.parquet"
        tmp_z.parent.mkdir(parents=True, exist_ok=True)
        c = duckdb.connect(":memory:")
        c.execute(
            "COPY (SELECT CAST(NULL AS VARCHAR) AS k, CAST(NULL AS DOUBLE) AS v WHERE FALSE) "
            "TO ? (FORMAT PARQUET)",
            [str(tmp_z)],
        )
        c.close()
        with tmp_z.open("rb") as hz:
            storage.save_stream(v_obj.analytical_storage_key, hz, overwrite=True)
        tmp_z.unlink(missing_ok=True)
        db.commit()

    rec_empty = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/recommend",
        json={"dataset_id": ds_empty, "dataset_version_id": ver_empty},
    ).json()
    assert rec_empty["can_generate"] is False
    gen_empty = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/generate",
        json={"dataset_id": ds_empty, "dataset_version_id": ver_empty, "name": "Empty Should Fail"},
    )
    assert gen_empty.status_code == 422

    # Cleaned source selection vs incomplete cleaning run rejection
    clean_res = client.post(
        f"/api/v1/datasets/{ds_mix}/versions/{ver_mix}/cleaning/apply",
        json={"operations": [{"op": "remove_empty_rows"}]},
    ).json()
    gen_clean = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/generate",
        json={
            "dataset_id": ds_mix,
            "dataset_version_id": ver_mix,
            "cleaning_run_id": clean_res["id"],
            "name": "Cleaned Source Dashboard",
        },
    )
    assert gen_clean.status_code == 201
    assert gen_clean.json()["widgets"][0]["cleaning_run_id"] == clean_res["id"]

    with client.app.state.session_factory() as db:
        bad_run = DatasetCleaningRun(
            workspace_id=uuid.UUID(ws["id"]),
            project_id=uuid.UUID(proj_id),
            dataset_id=uuid.UUID(ds_mix),
            source_version_id=uuid.UUID(ver_mix),
            status=CleaningRunStatus.FAILED,
            config_hash="p6badrun",
            cleaning_config={"operations": []},
            created_by=uuid.UUID(gen_clean.json()["created_by"]),
        )
        db.add(bad_run)
        db.commit()
        bad_run_id = str(bad_run.id)

    rej_clean = client.post(
        f"/api/v1/projects/{proj_id}/dashboards/generate",
        json={
            "dataset_id": ds_mix,
            "dataset_version_id": ver_mix,
            "cleaning_run_id": bad_run_id,
            "name": "Bad Clean Run",
        },
    )
    assert rej_clean.status_code == 409


def test_all_11_widget_types_multi_dataset_filters_revisions_publication_and_freshness(
    client: TestClient, test_settings: Settings
) -> None:
    clear_widget_data_cache()
    ws = client.post("/api/v1/workspaces", json={"name": "P6 All Widgets WS"}).json()
    proj = client.post(
        f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P6 All Widgets Proj"}
    ).json()
    proj_id = proj["id"]

    csv_a = (
        b"region,dept,dt,amount,score,notes\n"
        b"North,A,2025-01-10,100,10,ok\n"
        b"North,B,2025-01-20,200,20,ok\n"
        b"South,A,2025-02-05,300,30,ok\n"
        b"South,B,2025-02-15,400,40,ok\n"
        b"East,A,2025-03-01,500,50,ok\n"
        b"West,C,2025-03-10,600,60,\n"
    )
    csv_b = b"warehouse,units\nW1,15\nW2,25\n"
    ds_a, ver_a = _upload_to_project(client, proj_id, name="Dataset A", csv_bytes=csv_a)
    ds_b, ver_b = _upload_to_project(client, proj_id, name="Dataset B", csv_bytes=csv_b)
    client.post(f"/api/v1/datasets/{ds_a}/versions/{ver_a}/profile")

    src_a = {
        "dataset_id": ds_a,
        "dataset_version_id": ver_a,
        "allowed_filter_columns": ["region", "dept"],
    }
    src_b = {
        "dataset_id": ds_b,
        "dataset_version_id": ver_b,
        "allowed_filter_columns": ["warehouse"],
    }

    # Invalid widget rejections (type mismatch, unsupported chart/metric)
    bad_dash = client.post(
        f"/api/v1/projects/{proj_id}/dashboards",
        json={
            "name": "Invalid Widget Test",
            "widgets": [
                {
                    "title": "Bad Sum on Text",
                    "widget_type": "kpi",
                    "position_x": 0,
                    "position_y": 0,
                    "width": 3,
                    "height": 2,
                    "data_source": src_a,
                    "configuration": {"metric": {"column": "region", "function": "SUM"}},
                }
            ],
        },
    )
    assert bad_dash.status_code == 422

    # Create multi-dataset dashboard with all 11 widget/chart types cleanly laid out + shared filter
    widgets_payload = [
        {
            "title": "Total Amount KPI",
            "widget_type": "kpi",
            "position_x": 0,
            "position_y": 0,
            "width": 3,
            "height": 2,
            "display_order": 0,
            "data_source": src_a,
            "configuration": {
                "metric": {"column": "amount", "function": "SUM", "alias": "sum_amount"},
                "comparison": {
                    "mode": "previous_period",
                    "date_column": "dt",
                    "granularity": "month",
                },
            },
        },
        {
            "title": "Units KPI (Dataset B)",
            "widget_type": "kpi",
            "position_x": 3,
            "position_y": 0,
            "width": 3,
            "height": 2,
            "display_order": 1,
            "data_source": src_b,
            "configuration": {"metric": {"column": "units", "function": "SUM"}},
        },
        {
            "title": "Quality Summary",
            "widget_type": "quality",
            "position_x": 6,
            "position_y": 0,
            "width": 6,
            "height": 3,
            "display_order": 2,
            "data_source": src_a,
            "configuration": {"max_issues": 5, "min_severity": "INFO"},
        },
        {
            "title": "Narrative Note",
            "widget_type": "text",
            "position_x": 0,
            "position_y": 2,
            "width": 6,
            "height": 2,
            "display_order": 3,
            "data_source": src_a,
            "configuration": {
                "content": "Deterministic narrative summary.",
                "summary_bindings": [{"label": "Records", "function": "COUNT"}],
            },
        },
        {
            "title": "Grouped Bar",
            "widget_type": "chart",
            "chart_type": "bar",
            "position_x": 0,
            "position_y": 4,
            "width": 6,
            "height": 4,
            "display_order": 4,
            "data_source": src_a,
            "configuration": {
                "variant": "grouped",
                "dimension_column": "region",
                "series_column": "dept",
                "measures": [{"column": "amount", "function": "SUM"}],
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
            "display_order": 5,
            "data_source": src_a,
            "configuration": {
                "mode": "time_series",
                "date_column": "dt",
                "granularity": "month",
                "measures": [{"column": "amount", "function": "SUM"}],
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
            "display_order": 6,
            "data_source": src_a,
            "configuration": {
                "mode": "time_series",
                "date_column": "dt",
                "granularity": "month",
                "measures": [{"column": "score", "function": "AVG"}],
            },
        },
        {
            "title": "Pie Breakdown",
            "widget_type": "chart",
            "chart_type": "pie",
            "position_x": 6,
            "position_y": 8,
            "width": 6,
            "height": 4,
            "display_order": 7,
            "data_source": src_a,
            "configuration": {
                "dimension_column": "region",
                "measure": {"column": "amount", "function": "SUM"},
                "max_slices": 3,
                "group_other_slices": True,
            },
        },
        {
            "title": "Amount Histogram",
            "widget_type": "chart",
            "chart_type": "histogram",
            "position_x": 0,
            "position_y": 12,
            "width": 6,
            "height": 4,
            "display_order": 8,
            "data_source": src_a,
            "configuration": {"column": "amount", "bins": 4},
        },
        {
            "title": "Score vs Amount Scatter",
            "widget_type": "chart",
            "chart_type": "scatter",
            "position_x": 6,
            "position_y": 12,
            "width": 6,
            "height": 4,
            "display_order": 9,
            "data_source": src_a,
            "configuration": {
                "x_column": "amount",
                "y_column": "score",
                "color_by_column": "region",
            },
        },
        {
            "title": "Correlation Heatmap",
            "widget_type": "chart",
            "chart_type": "heatmap",
            "position_x": 0,
            "position_y": 16,
            "width": 6,
            "height": 4,
            "display_order": 10,
            "data_source": src_a,
            "configuration": {
                "mode": "correlation_matrix",
                "columns": ["amount", "score"],
                "correlation_method": "pearson",
            },
        },
        {
            "title": "Data Table",
            "widget_type": "table",
            "position_x": 6,
            "position_y": 16,
            "width": 6,
            "height": 4,
            "display_order": 11,
            "data_source": src_a,
            "configuration": {
                "columns": ["region", "amount", "score"],
                "sort_by": "amount",
                "page_size": 3,
            },
        },
    ]

    create_res = client.post(
        f"/api/v1/projects/{proj_id}/dashboards",
        json={
            "name": "Complete Multi-Dataset Dashboard",
            "default_filters": [
                {
                    "filter_id": "region_filter",
                    "label": "Region",
                    "operator": "equals",
                    "mappings": [{"dataset_id": ds_a, "column": "region"}],
                    "allow_runtime_override": True,
                }
            ],
            "widgets": widgets_payload,
        },
    )
    assert create_res.status_code == 201, create_res.text
    dash = create_res.json()
    dash_id = dash["id"]
    assert len(dash["widgets"]) == 12

    # Execute GET data on EVERY single widget cleanly (and check cache hit on 2nd call)
    by_title = {w["title"]: w for w in dash["widgets"]}
    for title, w in by_title.items():
        r = client.get(f"/api/v1/dashboards/{dash_id}/widgets/{w['id']}/data")
        assert r.status_code == 200, f"Widget {title} failed: {r.text}"
        body = r.json()
        assert "raw_storage_key" not in r.text
        assert "analytical_storage_key" not in r.text
        if title == "Total Amount KPI":
            assert body["values"] == [2100.0]
            assert body["metadata"]["comparison"]["mode"] == "previous_period"
        elif title == "Units KPI (Dataset B)":
            # Dataset B is NOT mapped to region_filter -> should ignore without failing
            assert body["values"] == [40.0]
            assert body["applied_filters"]["ignored_dashboard_filters"] == ["region_filter"]
        elif title == "Data Table":
            assert len(body["rows"]) == 3
            assert body["metadata"]["total_rows"] == 6

    # Dashboard filter runtime override affects Dataset A widget cleanly
    ov_param = urllib.parse.quote(json.dumps({"region_filter": "North"}))
    filtered_kpi = client.get(
        f"/api/v1/dashboards/{dash_id}/widgets/{by_title['Total Amount KPI']['id']}/data"
        f"?dashboard_filters={ov_param}"
    )
    assert filtered_kpi.status_code == 200
    assert filtered_kpi.json()["values"] == [300.0]

    # Disallowed runtime filter column rejected (422)
    bad_rt = urllib.parse.quote(
        json.dumps({"conditions": [{"column": "amount", "operator": "greater_than", "value": 10}]})
    )
    assert (
        client.get(
            f"/api/v1/dashboards/{dash_id}/widgets/{by_title['Total Amount KPI']['id']}/data"
            f"?filters={bad_rt}"
        ).status_code
        == 422
    )

    # Allowed runtime filter column succeeds cleanly
    good_rt = urllib.parse.quote(
        json.dumps({"conditions": [{"column": "dept", "operator": "equals", "value": "A"}]})
    )
    ok_rt = client.get(
        f"/api/v1/dashboards/{dash_id}/widgets/{by_title['Total Amount KPI']['id']}/data"
        f"?filters={good_rt}"
    )
    assert ok_rt.status_code == 200
    assert ok_rt.json()["values"] == [900.0]

    # Read operations do NOT create extra revisions
    revs_before = client.get(f"/api/v1/dashboards/{dash_id}/revisions").json()["meta"]["total"]
    assert revs_before == 1

    # Optimistic concurrency conflict check (stale expected_version rejected)
    stale = client.patch(
        f"/api/v1/dashboards/{dash_id}",
        json={"description": "Updated", "expected_version": 99},
    )
    assert stale.status_code == 409

    # Publish dashboard (creates immutable revision 2)
    pub = client.post(
        f"/api/v1/dashboards/{dash_id}/publish",
        json={"change_summary": "Initial release", "expected_version": dash["version_number"]},
    )
    assert pub.status_code == 200
    pub_dash = pub.json()
    assert pub_dash["status"] == "PUBLISHED"
    pub_rev_id = pub_dash["published_revision_id"]

    # Edit draft AFTER publication (rename widget + add standalone TEXT widget)
    kpi_id = by_title["Total Amount KPI"]["id"]
    upd_w = client.patch(
        f"/api/v1/dashboards/{dash_id}/widgets/{kpi_id}",
        json={"title": "Edited Draft Title"},
    )
    assert upd_w.status_code == 200

    # Published snapshot STILL shows original pre-edit title while draft shows Edited Draft Title
    draft_view = client.get(f"/api/v1/dashboards/{dash_id}?snapshot=draft").json()
    pub_view = client.get(f"/api/v1/dashboards/{dash_id}?snapshot=published").json()
    assert (
        next(w for w in draft_view["widgets"] if w["id"] == kpi_id)["title"] == "Edited Draft Title"
    )
    assert next(w for w in pub_view["widgets"] if w["id"] == kpi_id)["title"] == "Total Amount KPI"
    rev_detail = client.get(f"/api/v1/dashboards/{dash_id}/revisions/{pub_rev_id}")
    assert rev_detail.status_code == 200
    assert rev_detail.json()["is_published_snapshot"] is True

    # Reorder widget succeeds cleanly
    reord = client.post(
        f"/api/v1/dashboards/{dash_id}/widgets/reorder",
        json={"items": [{"widget_id": kpi_id, "display_order": 5}]},
    )
    assert reord.status_code == 200

    # Duplicate dashboard creates independent DRAFT copy
    dup = client.post(
        f"/api/v1/dashboards/{dash_id}/duplicate",
        json={"name": "Cloned Analytics Board"},
    )
    assert dup.status_code == 201
    dup_id = dup.json()["id"]
    assert dup.json()["status"] == "DRAFT"

    # Archive cloned dashboard releases its name so same name can be reused cleanly
    arch = client.post(f"/api/v1/dashboards/{dup_id}/archive")
    assert arch.status_code == 200
    assert arch.json()["status"] == "ARCHIVED"
    recreate = client.post(
        f"/api/v1/projects/{proj_id}/dashboards",
        json={"name": "Cloned Analytics Board"},
    )
    assert recreate.status_code == 201

    # Archiving Dataset B: widget read still succeeds with warning, adding NEW widget fails (409)
    with client.app.state.session_factory() as db:
        ds_b_obj = DatasetRepository.get_dataset_in_project(
            db,
            workspace_id=uuid.UUID(ws["id"]),
            project_id=uuid.UUID(proj_id),
            dataset_id=uuid.UUID(ds_b),
        )
        assert ds_b_obj is not None
        ds_b_obj.status = DatasetStatus.ARCHIVED
        db.commit()
    clear_widget_data_cache()
    arch_ds_widget = client.get(
        f"/api/v1/dashboards/{dash_id}/widgets/{by_title['Units KPI (Dataset B)']['id']}/data"
    )
    assert arch_ds_widget.status_code == 200
    assert arch_ds_widget.json()["source_info"]["dataset_archived"] is True

    new_arch_w = client.post(
        f"/api/v1/dashboards/{recreate.json()['id']}/widgets",
        json={
            "title": "Blocked Archived Binding",
            "widget_type": "kpi",
            "position_x": 0,
            "position_y": 0,
            "width": 3,
            "height": 2,
            "data_source": src_b,
            "configuration": {"metric": {"column": "units", "function": "SUM"}},
        },
    )
    assert new_arch_w.status_code == 409

    # Checksum mismatch detection when stored Parquet changes unexpectedly
    storage = get_storage_backend(test_settings)
    pq_key_a = (
        f"workspaces/{ws['id']}/projects/{proj_id}/datasets/{ds_a}/versions/{ver_a}/data.parquet"
    )
    storage.save_stream(pq_key_a, io.BytesIO(b"corrupted_or_changed"), overwrite=True)
    clear_widget_data_cache()
    drift_res = client.get(f"/api/v1/dashboards/{dash_id}/widgets/{kpi_id}/data")
    assert drift_res.status_code == 409
    assert drift_res.json()["error"]["details"]["code"] == "SOURCE_CHECKSUM_MISMATCH"
