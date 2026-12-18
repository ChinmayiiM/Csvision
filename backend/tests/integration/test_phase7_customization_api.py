"""Integration tests for Phase 7 builder metadata, customization, filters & interactions."""

from __future__ import annotations

import io
import json
import urllib.parse

from fastapi.testclient import TestClient


def _setup_project_and_datasets(client: TestClient) -> dict[str, str]:
    ws = client.post("/api/v1/workspaces", json={"name": "P7 Customization WS"}).json()
    proj = client.post(
        f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P7 Builder Proj"}
    ).json()
    proj_id = proj["id"]

    csv_a = (
        b"record_id,region,dept,event_date,amount,score,active_flag\n"
        b"001,North,Eng,2025-01-05,100.0,10.0,true\n"
        b"002,North,Ops,2025-01-12,200.0,20.0,true\n"
        b"003,South,Eng,2025-02-04,300.0,30.0,false\n"
        b"004,South,Ops,2025-02-19,400.0,40.0,true\n"
        b"005,East,Eng,2025-03-10,500.0,50.0,false\n"
        b"006,West,Sales,2025-03-22,600.0,60.0,true\n"
    )
    csv_b = b"site_code,area_name,units\nS1,North,15\nS2,South,25\nS3,East,40\n"

    up_a = client.post(
        f"/api/v1/projects/{proj_id}/datasets/upload",
        data={"name": "Primary Records"},
        files={"file": ("primary.csv", io.BytesIO(csv_a), "text/csv")},
    )
    assert up_a.status_code == 201, up_a.text
    ds_a, ver_a = up_a.json()["dataset"]["id"], up_a.json()["version"]["id"]

    up_b = client.post(
        f"/api/v1/projects/{proj_id}/datasets/upload",
        data={"name": "Site Metrics"},
        files={"file": ("sites.csv", io.BytesIO(csv_b), "text/csv")},
    )
    assert up_b.status_code == 201, up_b.text
    ds_b, ver_b = up_b.json()["dataset"]["id"], up_b.json()["version"]["id"]

    client.post(f"/api/v1/datasets/{ds_a}/versions/{ver_a}/profile")
    clean_a = client.post(
        f"/api/v1/datasets/{ds_a}/versions/{ver_a}/cleaning/apply",
        json={"operations": [{"op": "remove_empty_rows"}]},
    ).json()

    return {
        "ws_id": ws["id"],
        "proj_id": proj_id,
        "ds_a": ds_a,
        "ver_a": ver_a,
        "clean_a": clean_a["id"],
        "ds_b": ds_b,
        "ver_b": ver_b,
    }


def test_builder_metadata_dataset_fields_and_schema_catalog(client: TestClient) -> None:
    env = _setup_project_and_datasets(client)

    meta = client.get(f"/api/v1/projects/{env['proj_id']}/dashboard-builder/metadata")
    assert meta.status_code == 200
    meta_body = meta.json()
    assert meta_body["capabilities"]["can_customize_drafts"] is True
    assert meta_body["capabilities"]["can_publish"] is True
    assert meta_body["total_datasets"] == 2
    assert "raw_storage_key" not in meta.text
    assert "analytical_storage_key" not in meta.text

    ds_list = client.get(f"/api/v1/projects/{env['proj_id']}/dashboard-builder/datasets")
    assert ds_list.status_code == 200
    assert len(ds_list.json()["items"]) == 2
    assert ds_list.json()["items"][0]["versions"]

    fields_res = client.get(
        f"/api/v1/datasets/{env['ds_a']}/versions/{env['ver_a']}/dashboard-fields"
    )
    assert fields_res.status_code == 200
    f_body = fields_res.json()
    assert "amount" in f_body["eligible_measures"]
    assert "region" in f_body["eligible_dimensions"]
    assert "event_date" in f_body["eligible_temporal_fields"]
    assert "record_id" in f_body["identifier_columns"]
    assert "record_id" not in f_body["eligible_measures"]
    by_col = {f["column_name"]: f for f in f_body["fields"]}
    assert "SUM" not in by_col["record_id"]["supported_aggregations"]
    assert "between" in by_col["amount"]["supported_filter_operators"]
    assert "contains" in by_col["region"]["supported_filter_operators"]
    assert "contains" not in by_col["amount"]["supported_filter_operators"]

    # Cleaned source field discovery works identically
    clean_fields = client.get(
        f"/api/v1/datasets/{env['ds_a']}/versions/{env['ver_a']}/dashboard-fields"
        f"?cleaning_run_id={env['clean_a']}"
    )
    assert clean_fields.status_code == 200
    assert clean_fields.json()["source_kind"] == "cleaning_run"

    # Catalog & per-widget schema endpoints
    catalog = client.get("/api/v1/dashboard-builder/widget-types?include_schemas=true")
    assert catalog.status_code == 200
    assert len(catalog.json()) == 12
    assert client.get("/api/v1/dashboard-builder/widget-types/bar/schema").status_code == 200
    assert client.get("/api/v1/dashboard-builder/widget-types/invalid_x/schema").status_code == 404
    assert len(client.get("/api/v1/dashboard-builder/theme-presets").json()) == 4


def test_customization_layouts_themes_filters_interactions_and_atomic_rollback(
    client: TestClient,
) -> None:
    env = _setup_project_and_datasets(client)
    src_a = {
        "dataset_id": env["ds_a"],
        "dataset_version_id": env["ver_a"],
        "allowed_filter_columns": ["region", "dept"],
    }
    src_b = {
        "dataset_id": env["ds_b"],
        "dataset_version_id": env["ver_b"],
        "allowed_filter_columns": ["area_name"],
    }

    dash = client.post(
        f"/api/v1/projects/{env['proj_id']}/dashboards",
        json={
            "name": "Customizable Board",
            "widgets": [
                {
                    "title": "Region Bar",
                    "widget_type": "chart",
                    "chart_type": "bar",
                    "position_x": 0,
                    "position_y": 0,
                    "width": 6,
                    "height": 4,
                    "display_order": 0,
                    "data_source": src_a,
                    "configuration": {
                        "dimension_column": "region",
                        "measures": [{"column": "amount", "function": "SUM"}],
                    },
                },
                {
                    "title": "Records Table",
                    "widget_type": "table",
                    "position_x": 6,
                    "position_y": 0,
                    "width": 6,
                    "height": 4,
                    "display_order": 1,
                    "data_source": src_a,
                    "configuration": {
                        "columns": ["region", "dept", "amount", "event_date"],
                        "page_size": 10,
                        "show_row_numbers": True,
                        "column_options": {
                            "amount": {
                                "label": "Total Value",
                                "number_format": {"mode": "decimal", "decimals": 1},
                            },
                            "event_date": {"date_format": "short"},
                        },
                    },
                },
                {
                    "title": "Site Units KPI",
                    "widget_type": "kpi",
                    "position_x": 0,
                    "position_y": 4,
                    "width": 4,
                    "height": 2,
                    "display_order": 2,
                    "data_source": src_b,
                    "configuration": {
                        "metric": {"column": "units", "function": "SUM"},
                        "conditional_thresholds": [
                            {"operator": "gte", "value": 50.0, "tone": "positive"}
                        ],
                    },
                    "display_options": {
                        "subtitle": "All Warehouses",
                        "number_format": {"mode": "compact", "decimals": 1},
                    },
                },
            ],
        },
    ).json()
    dash_id = dash["id"]
    ver = dash["version_number"]
    w_bar, w_tbl, w_kpi_b = (
        dash["widgets"][0]["id"],
        dash["widgets"][1]["id"],
        dash["widgets"][2]["id"],
    )

    # 1. Invalid table number_format on TEXT column & invalid display options rejected
    bad_tbl = client.patch(
        f"/api/v1/dashboards/{dash_id}/widgets/{w_tbl}",
        json={
            "configuration": {
                "columns": ["region", "amount"],
                "column_options": {"region": {"number_format": {"mode": "number"}}},
            }
        },
    )
    assert bad_tbl.status_code == 422

    # 2. Theme preset preview vs apply (preserves all widgets cleanly)
    prev_theme = client.post(
        f"/api/v1/dashboards/{dash_id}/theme/apply-preset",
        json={"preset": "analytical", "mode": "dark", "preview_only": True},
    )
    assert prev_theme.status_code == 200
    assert prev_theme.json()["version_number"] == ver  # Preview did NOT mutate DB

    app_theme = client.post(
        f"/api/v1/dashboards/{dash_id}/theme/apply-preset",
        json={
            "preset": "analytical",
            "mode": "dark",
            "preview_only": False,
            "expected_version": ver,
        },
    )
    assert app_theme.status_code == 200
    ver = app_theme.json()["version_number"]
    assert len(client.get(f"/api/v1/dashboards/{dash_id}").json()["widgets"]) == 3

    # Stale version conflict check on theme & layout
    assert (
        client.post(
            f"/api/v1/dashboards/{dash_id}/theme/apply-preset",
            json={"preset": "compact", "expected_version": 999},
        ).status_code
        == 409
    )

    # 3. Responsive layout validate & update across lg, md, sm
    layout_payload = {
        "layout_config": {
            "breakpoints": {
                "lg": {"columns": 12, "row_height": 80, "allow_overlap": False, "gap_px": 16},
                "md": {"columns": 8, "row_height": 76, "allow_overlap": False, "gap_px": 12},
                "sm": {"columns": 4, "row_height": 72, "allow_overlap": False, "gap_px": 8},
            }
        },
        "placements": [
            {
                "widget_id": w_bar,
                "display_order": 0,
                "position_x": 0,
                "position_y": 0,
                "width": 6,
                "height": 4,
                "responsive": {
                    "md": {"x": 0, "y": 0, "w": 4, "h": 4},
                    "sm": {"x": 0, "y": 0, "w": 4, "h": 4},
                },
            },
            {
                "widget_id": w_tbl,
                "display_order": 1,
                "position_x": 6,
                "position_y": 0,
                "width": 6,
                "height": 4,
                "responsive": {
                    "md": {"x": 4, "y": 0, "w": 4, "h": 4},
                    "sm": {"x": 0, "y": 4, "w": 4, "h": 4},
                },
            },
            {
                "widget_id": w_kpi_b,
                "display_order": 2,
                "position_x": 0,
                "position_y": 4,
                "width": 4,
                "height": 2,
                "responsive": {
                    "md": {"x": 0, "y": 4, "w": 4, "h": 2},
                    "sm": {"x": 0, "y": 8, "w": 4, "h": 2},
                },
            },
        ],
        "expected_version": ver,
    }
    assert (
        client.post(
            f"/api/v1/dashboards/{dash_id}/layout/validate", json=layout_payload
        ).status_code
        == 200
    )
    upd_layout = client.put(f"/api/v1/dashboards/{dash_id}/layout", json=layout_payload)
    assert upd_layout.status_code == 200
    ver = upd_layout.json()["version_number"]
    assert upd_layout.json()["widgets"][0]["responsive_layout"]["md"]["w"] == 4

    # 4. Multi-dataset filter compatibility & runtime operator validation
    flt_spec = [
        {
            "filter_id": "geo_region",
            "label": "Geography",
            "filter_type": "text",
            "operator": "equals",
            "allowed_operators": ["equals", "in"],
            "mappings": [
                {"dataset_id": env["ds_a"], "column": "region"},
                {"dataset_id": env["ds_b"], "column": "area_name"},
            ],
            "target_widget_ids": [w_bar, w_kpi_b],
            "allow_runtime_override": True,
        }
    ]
    flt_val = client.post(f"/api/v1/dashboards/{dash_id}/filters/validate", json=flt_spec)
    assert flt_val.status_code == 200
    assert flt_val.json()["valid"] is True
    assert set(flt_val.json()["filters"][0]["compatible_widget_ids"]) == {w_bar, w_kpi_b}
    assert flt_val.json()["filters"][0]["incompatible_widgets"][0]["widget_id"] == w_tbl

    # Incompatible cross-dataset filter types (text vs number) rejected
    bad_flt = client.post(
        f"/api/v1/dashboards/{dash_id}/filters/validate",
        json=[
            {
                "filter_id": "bad_mix",
                "label": "Broken",
                "operator": "equals",
                "mappings": [
                    {"dataset_id": env["ds_a"], "column": "region"},
                    {"dataset_id": env["ds_b"], "column": "units"},
                ],
            }
        ],
    )
    assert bad_flt.status_code == 200
    assert bad_flt.json()["valid"] is False
    assert bad_flt.json()["errors"][0]["error_code"] == "INVALID_FILTER_MAPPING"

    # 5. Interactions: cross-widget filter + self-drill-down + cycle/depth rejections + execution
    interactions = [
        {
            "interaction_id": "region_select",
            "label": "Filter Sites & Table by Region",
            "source_widget_id": w_bar,
            "operation": "filter",
            "source_field": "region",
            "targets": [
                {
                    "target_widget_id": w_tbl,
                    "target_dataset_id": env["ds_a"],
                    "target_column": "region",
                    "filter_operator": "equals",
                },
                {
                    "target_widget_id": w_kpi_b,
                    "target_dataset_id": env["ds_b"],
                    "target_column": "area_name",
                    "filter_operator": "equals",
                },
            ],
            "max_depth": 2,
        },
        {
            "interaction_id": "region_drill",
            "label": "Drill Region -> Dept",
            "source_widget_id": w_bar,
            "operation": "drill_down",
            "source_field": "region",
            "targets": [
                {
                    "target_widget_id": w_bar,
                    "target_column": "region",
                    "drill_down_column": "dept",
                }
            ],
            "max_depth": 2,
        },
    ]

    # Cycle detection (W_BAR -> W_TBL -> W_BAR) fails cleanly
    cyclic = [
        interactions[0],
        {
            "interaction_id": "cycle_back",
            "label": "Cycle",
            "source_widget_id": w_tbl,
            "operation": "filter",
            "source_field": "region",
            "targets": [{"target_widget_id": w_bar, "target_column": "region"}],
        },
    ]
    bad_int = client.put(
        f"/api/v1/dashboards/{dash_id}/interactions",
        json={"interactions": cyclic, "expected_version": ver},
    )
    assert bad_int.status_code == 422
    assert bad_int.json()["error"]["details"]["code"] == "INVALID_WIDGET_INTERACTION"

    # Atomic multi-part configuration patch failure leaves dashboard version & theme unchanged!
    atomic_fail = client.patch(
        f"/api/v1/dashboards/{dash_id}/configuration",
        json={
            "theme_config": {"preset": "compact", "mode": "light"},
            "default_filters": flt_spec,
            "widget_updates": [
                {
                    "widget_id": w_kpi_b,
                    "configuration": {"metric": {"column": "missing_col", "function": "SUM"}},
                }
            ],
            "expected_version": ver,
        },
    )
    assert atomic_fail.status_code == 422
    cur_dash = client.get(f"/api/v1/dashboards/{dash_id}").json()
    assert cur_dash["version_number"] == ver
    assert cur_dash["theme_config"]["preset"] == "analytical"

    # Non-persisted validate & preview endpoints succeed cleanly without incrementing version
    patch_ok = {
        "default_filters": flt_spec,
        "interactions": interactions,
        "expected_version": ver,
        "change_summary": "Configure multi-dataset filters & interactions",
    }
    assert (
        client.post(f"/api/v1/dashboards/{dash_id}/configuration/validate", json=patch_ok).json()[
            "valid"
        ]
        is True
    )
    prev_cfg = client.post(f"/api/v1/dashboards/{dash_id}/configuration/preview", json=patch_ok)
    assert prev_cfg.status_code == 200
    assert prev_cfg.json()["safe_to_save"] is True
    assert client.get(f"/api/v1/dashboards/{dash_id}").json()["version_number"] == ver

    # Commit atomic customization
    committed = client.patch(f"/api/v1/dashboards/{dash_id}/configuration", json=patch_ok)
    assert committed.status_code == 200
    ver = committed.json()["version_number"]
    assert len(committed.json()["interactions"]) == 2

    # Execute cross-widget filter interaction (North -> Dataset A rows + Dataset B KPI=15!)
    exec_flt = client.post(
        f"/api/v1/dashboards/{dash_id}/interactions/execute",
        json={
            "interaction_id": "region_select",
            "source_widget_id": w_bar,
            "selected_value": "North",
        },
    )
    assert exec_flt.status_code == 200
    res_by_wid = {r["widget_id"]: r for r in exec_flt.json()["target_results"]}
    assert res_by_wid[w_tbl]["metadata"]["total_rows"] == 2
    assert res_by_wid[w_kpi_b]["values"] == [15.0]

    # Execute controlled drill-down (North -> grouped by dept: Eng=100, Ops=200)
    exec_drill = client.post(
        f"/api/v1/dashboards/{dash_id}/interactions/execute",
        json={
            "interaction_id": "region_drill",
            "source_widget_id": w_bar,
            "selected_value": "North",
        },
    )
    assert exec_drill.status_code == 200
    assert set(exec_drill.json()["target_results"][0]["labels"]) == {"Eng", "Ops"}

    # Dashboard filter operator override checked against allowed_operators
    op_ok = urllib.parse.quote(
        json.dumps({"geo_region": {"operator": "in", "values": ["North", "East"]}})
    )
    kpi_in = client.get(
        f"/api/v1/dashboards/{dash_id}/widgets/{w_kpi_b}/data?dashboard_filters={op_ok}"
    )
    assert kpi_in.status_code == 200
    assert kpi_in.json()["values"] == [55.0]

    op_bad = urllib.parse.quote(json.dumps({"geo_region": {"operator": "contains", "value": "or"}}))
    assert (
        client.get(
            f"/api/v1/dashboards/{dash_id}/widgets/{w_kpi_b}/data?dashboard_filters={op_bad}"
        ).status_code
        == 422
    )

    # Publish & verify post-publish draft theme/interaction changes remain isolated from published!
    pub = client.post(f"/api/v1/dashboards/{dash_id}/publish", json={"expected_version": ver})
    assert pub.status_code == 200
    ver = pub.json()["version_number"]

    draft_theme = client.post(
        f"/api/v1/dashboards/{dash_id}/theme/apply-preset",
        json={"preset": "compact", "mode": "light", "expected_version": ver},
    )
    assert draft_theme.status_code == 200
    assert (
        client.get(f"/api/v1/dashboards/{dash_id}?snapshot=draft").json()["theme_config"]["preset"]
        == "compact"
    )
    assert (
        client.get(f"/api/v1/dashboards/{dash_id}?snapshot=published").json()["theme_config"][
            "preset"
        ]
        == "analytical"
    )

    # Duplicate remaps interaction widget IDs cleanly to the cloned dashboard's new widget UUIDs
    dup = client.post(
        f"/api/v1/dashboards/{dash_id}/duplicate", json={"name": "Cloned Custom Board"}
    )
    assert dup.status_code == 201
    dup_body = dup.json()
    dup_w_ids = {w["id"] for w in dup_body["widgets"]}
    for inter in dup_body["interactions"]:
        assert inter["source_widget_id"] in dup_w_ids
        assert all(t["target_widget_id"] in dup_w_ids for t in inter["targets"])


def test_interaction_depth_reset_and_widget_deletion_cleanup(client: TestClient) -> None:
    env = _setup_project_and_datasets(client)
    src_a = {
        "dataset_id": env["ds_a"],
        "dataset_version_id": env["ver_a"],
        "allowed_filter_columns": ["region", "dept"],
    }
    widgets = [
        {
            "title": f"Bar {i}",
            "widget_type": "chart",
            "chart_type": "bar",
            "position_x": (i % 2) * 6,
            "position_y": (i // 2) * 4,
            "width": 6,
            "height": 4,
            "display_order": i,
            "data_source": src_a,
            "configuration": {
                "dimension_column": "region",
                "measures": [{"column": "amount", "function": "SUM"}],
            },
        }
        for i in range(5)
    ]
    dash = client.post(
        f"/api/v1/projects/{env['proj_id']}/dashboards",
        json={"name": "Interaction Graph Dash", "widgets": widgets},
    ).json()
    dash_id = dash["id"]
    wids = [w["id"] for w in dash["widgets"]]

    # Chain length 4 (w0 -> w1 -> w2 -> w3 -> w4) exceeds max_depth=3 cleanly
    deep_chain = [
        {
            "interaction_id": f"step_{i}",
            "label": f"Step {i}",
            "source_widget_id": wids[i],
            "operation": "filter",
            "source_field": "region",
            "targets": [{"target_widget_id": wids[i + 1], "target_column": "region"}],
            "max_depth": 3,
        }
        for i in range(4)
    ]
    deep_res = client.put(
        f"/api/v1/dashboards/{dash_id}/interactions",
        json={"interactions": deep_chain},
    )
    assert deep_res.status_code == 422
    assert deep_res.json()["error"]["details"]["code"] == "INVALID_WIDGET_INTERACTION"

    # Valid filter + reset interactions
    valid_ints = [
        {
            "interaction_id": "flt_1",
            "label": "Filter W1",
            "source_widget_id": wids[0],
            "operation": "filter",
            "source_field": "region",
            "targets": [{"target_widget_id": wids[1], "target_column": "region"}],
        },
        {
            "interaction_id": "rst_1",
            "label": "Reset W1",
            "source_widget_id": wids[0],
            "operation": "reset",
            "targets": [{"target_widget_id": wids[1]}],
        },
    ]
    assert (
        client.put(
            f"/api/v1/dashboards/{dash_id}/interactions",
            json={"interactions": valid_ints},
        ).status_code
        == 200
    )
    rst_exec = client.post(
        f"/api/v1/dashboards/{dash_id}/interactions/execute",
        json={"interaction_id": "rst_1", "source_widget_id": wids[0]},
    )
    assert rst_exec.status_code == 200
    assert rst_exec.json()["reset_filters"] is True

    # Delete target widget W1 -> prunes dangling filter/reset rules cleanly from W0
    assert client.delete(f"/api/v1/dashboards/{dash_id}/widgets/{wids[1]}").status_code == 204
    after_del = client.get(f"/api/v1/dashboards/{dash_id}").json()
    for inter in after_del["interactions"]:
        assert all(t["target_widget_id"] != wids[1] for t in inter["targets"])
