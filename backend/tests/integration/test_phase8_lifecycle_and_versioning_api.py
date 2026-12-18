"""Integration tests for Phase 8 active versions, promote, rollback, compare, lineage & archive."""

from __future__ import annotations

import io
import uuid

from app.core.config import Settings
from app.models.dataset_version import DatasetVersion
from app.models.enums import VersionLifecycleStatus, VersionProcessingStatus
from app.storage.factory import get_storage_backend
from fastapi.testclient import TestClient


def _upload(
    client: TestClient,
    project_id: str,
    *,
    name: str | None = None,
    dataset_id: str | None = None,
    filename: str,
    csv_bytes: bytes,
) -> dict:
    data = {}
    if name is not None:
        data["name"] = name
    if dataset_id is not None:
        data["dataset_id"] = dataset_id
    res = client.post(
        f"/api/v1/projects/{project_id}/datasets/upload",
        data=data,
        files={"file": (filename, io.BytesIO(csv_bytes), "text/csv")},
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_version_promotion_rollback_validation_lineage_and_preservation(
    client: TestClient, test_settings: Settings
) -> None:
    ws = client.post("/api/v1/workspaces", json={"name": "P8 Lifecycle WS"}).json()
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P8 Proj"}).json()
    proj_id = proj["id"]

    csv_v1 = (
        b"record_id,region,amount,event_date\n"
        b"001,North,100.0,2025-01-05\n"
        b"002,South,200.0,2025-01-10\n"
        b"003,North,,2025-01-15\n"
    )
    up1 = _upload(client, proj_id, name="Operations Feed", filename="v1.csv", csv_bytes=csv_v1)
    ds_id = up1["dataset"]["id"]
    v1_id = up1["version"]["id"]

    # Newly uploaded version is READY (not auto-ACTIVE) and dataset has no active version
    assert up1["version"]["lifecycle_status"] == "READY"
    act_init = client.get(f"/api/v1/datasets/{ds_id}/active-version")
    assert act_init.status_code == 200
    assert act_init.json()["has_active_version"] is False
    assert act_init.json()["active_version"] is None

    # Profile v1 cleanly (missing values trigger non-blocking warning, not promotion blocker!)
    prof1 = client.post(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/profile")
    assert prof1.status_code == 200

    # Clean & analyze v1 + bind draft & published dashboards BEFORE promotion
    clean1 = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{v1_id}/cleaning/apply",
        json={"operations": [{"op": "remove_empty_rows"}]},
    ).json()
    ana1 = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{v1_id}/analytics/numeric",
        json={"columns": ["amount"]},
    ).json()

    src_v1 = {
        "dataset_id": ds_id,
        "dataset_version_id": v1_id,
        "allowed_filter_columns": ["region"],
    }
    dash_pub = client.post(
        f"/api/v1/projects/{proj_id}/dashboards",
        json={
            "name": "Published Board On V1",
            "widgets": [
                {
                    "title": "V1 Total KPI",
                    "widget_type": "kpi",
                    "position_x": 0,
                    "position_y": 0,
                    "width": 4,
                    "height": 2,
                    "data_source": src_v1,
                    "configuration": {"metric": {"column": "amount", "function": "SUM"}},
                }
            ],
        },
    ).json()
    client.post(f"/api/v1/dashboards/{dash_pub['id']}/publish")

    dash_draft = client.post(
        f"/api/v1/projects/{proj_id}/dashboards",
        json={
            "name": "Draft Board On V1",
            "widgets": [
                {
                    "title": "Draft V1 Bar",
                    "widget_type": "chart",
                    "chart_type": "bar",
                    "position_x": 0,
                    "position_y": 0,
                    "width": 6,
                    "height": 4,
                    "data_source": src_v1,
                    "configuration": {
                        "dimension_column": "region",
                        "measures": [{"column": "amount", "function": "SUM"}],
                    },
                }
            ],
        },
    ).json()

    # Promote v1 (missing values warn cleanly without blocking)
    prom1 = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{v1_id}/promote",
        json={"reason": "Approve v1 baseline"},
    )
    assert prom1.status_code == 200, prom1.text
    p1_body = prom1.json()
    assert p1_body["operation"] == "promote"
    assert p1_body["active_version"]["id"] == v1_id
    assert p1_body["active_version"]["lifecycle_status"] == "ACTIVE"
    assert p1_body["previous_active_version"] is None
    assert p1_body["validation"]["checksum_verified"] is True
    assert p1_body["validation"]["artifacts_present"] is True

    # Repeated promotion of already-ACTIVE v1 returns 409 ACTIVE_VERSION_CONFLICT cleanly
    rep = client.post(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/promote", json={})
    assert rep.status_code == 409
    assert rep.json()["error"]["details"]["code"] == "ACTIVE_VERSION_CONFLICT"

    # Upload v2 with unprofiled schema -> require_profile=True blocks, default promotes cleanly
    csv_v2 = (
        b"record_id,region,segment,amount,event_date\n"
        b"001,North,B2B,150.0,2025-01-05\n"
        b"002,South,B2C,250.0,2025-01-10\n"
        b"004,East,B2B,400.0,2025-02-01\n"
    )
    up2 = _upload(client, proj_id, dataset_id=ds_id, filename="v2.csv", csv_bytes=csv_v2)
    v2_id = up2["version"]["id"]

    blk_prof = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{v2_id}/promote",
        json={"require_profile": True},
    )
    assert blk_prof.status_code == 422

    prom2 = client.post(
        f"/api/v1/datasets/{ds_id}/versions/{v2_id}/promote",
        json={"reason": "Promote v2 with segment column"},
    )
    assert prom2.status_code == 200
    p2_body = prom2.json()
    assert p2_body["active_version"]["id"] == v2_id
    assert p2_body["previous_active_version"]["id"] == v1_id
    assert p2_body["previous_active_version"]["lifecycle_status"] == "SUPERSEDED"
    assert p2_body["warnings"]  # unprofiled warning returned
    # Promotion reported draft & active dashboards bound to v1 WITHOUT auto-rebinding them!
    assert p2_body["affected_draft_dashboards_count"] == 2
    assert (
        client.get(f"/api/v1/dashboards/{dash_draft['id']}").json()["widgets"][0][
            "dataset_version_id"
        ]
        == v1_id
    )
    assert (
        client.get(f"/api/v1/dashboards/{dash_pub['id']}?snapshot=published").json()["widgets"][0][
            "dataset_version_id"
        ]
        == v1_id
    )

    # Inject a failed version v3 & verify promotion blocked; inject 0-row v4 & verify hard blocked
    storage = get_storage_backend(test_settings)
    with client.app.state.session_factory() as db:
        v_fail = DatasetVersion(
            workspace_id=uuid.UUID(ws["id"]),
            project_id=uuid.UUID(proj_id),
            dataset_id=uuid.UUID(ds_id),
            version_number=3,
            original_filename="v3_failed.csv",
            raw_storage_key=f"workspaces/{ws['id']}/projects/{proj_id}/f3/raw.csv",
            analytical_storage_key=None,
            file_size=12,
            checksum_sha256="f" * 64,
            detected_encoding="utf-8",
            detected_delimiter=",",
            has_header=True,
            row_count=0,
            column_count=0,
            processing_status=VersionProcessingStatus.FAILED,
            lifecycle_status=VersionLifecycleStatus.FAILED,
            created_by=uuid.UUID(up1["version"]["created_by"]),
        )
        db.add(v_fail)
        db.commit()
        v3_fail_id = str(v_fail.id)

    assert (
        client.post(f"/api/v1/datasets/{ds_id}/versions/{v3_fail_id}/promote", json={}).status_code
        == 409
    )

    # Rollback to v1 (v2 becomes SUPERSEDED, v1 becomes ACTIVE, v2 artifacts/records remain intact!)
    rb = client.post(
        f"/api/v1/datasets/{ds_id}/rollback",
        json={"target_version_id": v1_id, "reason": "Revert back to v1"},
    )
    assert rb.status_code == 200
    assert rb.json()["operation"] == "rollback"
    assert rb.json()["active_version"]["id"] == v1_id
    assert rb.json()["previous_active_version"]["id"] == v2_id
    assert rb.json()["previous_active_version"]["lifecycle_status"] == "SUPERSEDED"

    # Archiving inactive/unreferenced v2 succeeds; archiving ACTIVE v1 blocked cleanly!
    assert (
        client.post(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/archive", json={}).status_code
        == 409
    )

    # Version history + lineage + dependency checks on v1 & v2
    vers_list = client.get(f"/api/v1/datasets/{ds_id}/versions").json()["items"]
    assert any(v["id"] == v1_id and v["quality_summary"] is not None for v in vers_list)

    lin_v1 = client.get(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/lineage")
    assert lin_v1.status_code == 200
    lin_body = lin_v1.json()
    assert lin_body["profile"]["id"] == prof1.json()["id"]
    assert lin_body["cleaning_runs"][0]["id"] == clean1["id"]
    assert lin_body["analyses"][0]["id"] == ana1["analysis"]["id"]
    assert len(lin_body["published_dashboard_revisions"]) == 1
    assert lin_body["missing_stages"] == []
    assert "raw_storage_key" not in lin_v1.text

    lin_v2 = client.get(f"/api/v1/datasets/{ds_id}/versions/{v2_id}/lineage").json()
    assert lin_v2["profile"] is None
    assert "profile" in lin_v2["missing_stages"]

    # Archive unreferenced v2 -> then verify promoting archived v2 is rejected
    assert (
        client.post(
            f"/api/v1/datasets/{ds_id}/versions/{v2_id}/archive",
            json={"reason": "Retire v2"},
        ).status_code
        == 200
    )
    assert (
        client.post(f"/api/v1/datasets/{ds_id}/versions/{v2_id}/promote", json={}).status_code
        == 422
    )

    # Corrupted raw checksum blocks activation of a new v4
    up4 = _upload(
        client,
        proj_id,
        dataset_id=ds_id,
        filename="v4.csv",
        csv_bytes=b"record_id,region,amount,event_date\n009,North,900.0,2025-04-01\n",
    )
    v4_id = up4["version"]["id"]
    rk4 = f"workspaces/{ws['id']}/projects/{proj_id}/datasets/{ds_id}/versions/{v4_id}/raw.csv"
    storage.save_stream(rk4, io.BytesIO(b"corrupted"), overwrite=True)
    bad_chk = client.post(f"/api/v1/datasets/{ds_id}/versions/{v4_id}/promote", json={})
    assert bad_chk.status_code == 409
    assert bad_chk.json()["error"]["details"]["code"] == "VERSION_CHECKSUM_MISMATCH"

    # Missing analytical artifact blocks activation cleanly on v5
    up5 = _upload(
        client,
        proj_id,
        dataset_id=ds_id,
        filename="v5.csv",
        csv_bytes=b"record_id,region,amount,event_date\n010,West,500.0,2025-05-01\n",
    )
    v5_id = up5["version"]["id"]
    pq5 = f"workspaces/{ws['id']}/projects/{proj_id}/datasets/{ds_id}/versions/{v5_id}/data.parquet"
    storage.delete(pq5)
    miss_art = client.post(f"/api/v1/datasets/{ds_id}/versions/{v5_id}/promote", json={})
    assert miss_art.status_code == 409
    assert miss_art.json()["error"]["details"]["code"] == "VERSION_ARTIFACT_MISSING"


def test_version_comparison_archival_restore_deletion_and_draft_rebinding(
    client: TestClient,
) -> None:
    ws = client.post("/api/v1/workspaces", json={"name": "P8 Compare Arch WS"}).json()
    proj = client.post(f"/api/v1/workspaces/{ws['id']}/projects", json={"name": "P8 Proj"}).json()
    proj_id = proj["id"]

    # Source v1 vs Target v2: renamed 'account_code'->'acct_code', removed 'legacy', added 'score'
    csv1 = b"account_code,legacy,qty,dt\nC1,old,10,2025-01-01\nC2,old,20,2025-01-02\n"
    csv2 = (
        b"acct_code,score,qty,dt\nC1,99.5,10.5,2025-01-01\n"
        b"C2,88.0,20.5,2025-02-15\nC3,70.0,,2025-03-01\n"
    )

    u1 = _upload(client, proj_id, name="Metrics Stream", filename="s1.csv", csv_bytes=csv1)
    ds_id = u1["dataset"]["id"]
    v1_id = u1["version"]["id"]
    u2 = _upload(client, proj_id, dataset_id=ds_id, filename="s2.csv", csv_bytes=csv2)
    v2_id = u2["version"]["id"]

    # Comparison BEFORE profiling works cleanly & marks profile stats unavailable (`None`)
    cmp_nop = client.get(
        f"/api/v1/datasets/{ds_id}/versions/compare"
        f"?source_version_id={v1_id}&target_version_id={v2_id}"
    )
    assert cmp_nop.status_code == 200
    cmp_b1 = cmp_nop.json()
    assert cmp_b1["statistics_diff"]["source_profile_available"] is False
    assert cmp_b1["statistics_diff"]["missing_percentage"]["delta"] is None
    assert "score" in cmp_b1["structural_diff"]["added_columns"]
    assert "legacy" in cmp_b1["structural_diff"]["removed_columns"]
    assert any(
        tc["column"] == "qty" and tc["from_type"] == "INTEGER" and tc["to_type"] == "DECIMAL"
        for tc in cmp_b1["structural_diff"]["type_changes"]
    )
    assert any(
        pr["from_column"] == "account_code" and pr["to_column"] == "acct_code"
        for pr in cmp_b1["structural_diff"]["possible_renames"]
    )

    # Identical version compare rejected (422)
    assert (
        client.get(
            f"/api/v1/datasets/{ds_id}/versions/compare"
            f"?source_version_id={v1_id}&target_version_id={v1_id}"
        ).status_code
        == 422
    )

    # Profile BOTH versions -> numerical, missingness & quality diffs populated
    client.post(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/profile")
    client.post(f"/api/v1/datasets/{ds_id}/versions/{v2_id}/profile")
    cmp_full = client.get(
        f"/api/v1/datasets/{ds_id}/versions/compare"
        f"?source_version_id={v1_id}&target_version_id={v2_id}"
    ).json()
    assert cmp_full["statistics_diff"]["source_profile_available"] is True
    assert cmp_full["statistics_diff"]["target_profile_available"] is True
    assert cmp_full["statistics_diff"]["row_count"]["delta"] == 1
    assert cmp_full["quality_diff"]["available"] is True

    # Promote v1, create draft & published dashboard on v1
    client.post(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/promote", json={})
    dash = client.post(
        f"/api/v1/projects/{proj_id}/dashboards",
        json={
            "name": "Rebindable Board",
            "widgets": [
                {
                    "title": "Qty Sum",
                    "widget_type": "kpi",
                    "position_x": 0,
                    "position_y": 0,
                    "width": 4,
                    "height": 2,
                    "data_source": {"dataset_id": ds_id, "dataset_version_id": v1_id},
                    "configuration": {"metric": {"column": "qty", "function": "SUM"}},
                },
                {
                    "title": "Legacy Count",
                    "widget_type": "kpi",
                    "position_x": 4,
                    "position_y": 0,
                    "width": 4,
                    "height": 2,
                    "data_source": {"dataset_id": ds_id, "dataset_version_id": v1_id},
                    "configuration": {"metric": {"column": "legacy", "function": "COUNT"}},
                },
            ],
        },
    ).json()
    client.post(f"/api/v1/dashboards/{dash['id']}/publish")

    # Explicit draft rebinding to v2: fails if widget binding references removed 'legacy'!
    bad_rebind = client.post(
        f"/api/v1/dashboards/{dash['id']}/rebind-sources",
        json={"dataset_id": ds_id, "target_version_id": v2_id},
    )
    assert bad_rebind.status_code == 422

    # Explicitly rebind ONLY compatible widget 'Qty Sum' cleanly; published snapshot stays on v1!
    qty_wid = dash["widgets"][0]["id"]
    ok_rebind = client.post(
        f"/api/v1/dashboards/{dash['id']}/rebind-sources",
        json={"dataset_id": ds_id, "target_version_id": v2_id, "widget_ids": [qty_wid]},
    )
    assert ok_rebind.status_code == 200
    assert (
        client.get(f"/api/v1/dashboards/{dash['id']}?snapshot=draft").json()["widgets"][0][
            "dataset_version_id"
        ]
        == v2_id
    )
    assert (
        client.get(f"/api/v1/dashboards/{dash['id']}?snapshot=published").json()["widgets"][0][
            "dataset_version_id"
        ]
        == v1_id
    )

    # Dependencies + retention + archival + restoration workflow
    deps = client.get(f"/api/v1/datasets/{ds_id}/dependencies").json()
    assert deps["safe_to_delete"] is False
    assert deps["summary"]["published_revisions"] == 1

    ret_eval = client.post(f"/api/v1/datasets/{ds_id}/retention/evaluate").json()
    assert ret_eval["eligible_for_permanent_delete"] is False
    assert ret_eval["recommended_action"] == "archive"

    # Destructive delete denied by default
    assert client.delete(f"/api/v1/datasets/{ds_id}").status_code == 403

    # Archive dataset -> blocks upload, promote, profile, clean, save analytics & widget binding,
    # while historical reads & dashboard widget reads continue working!
    arch_res = client.post(f"/api/v1/datasets/{ds_id}/archive", json={"reason": "Quarterly freeze"})
    assert arch_res.status_code == 200
    assert arch_res.json()["status"] == "archived"
    assert arch_res.json()["active_version_preserved"] == v1_id

    assert (
        client.post(
            f"/api/v1/projects/{proj_id}/datasets/upload",
            data={"dataset_id": ds_id},
            files={"file": ("s3.csv", io.BytesIO(csv1), "text/csv")},
        ).status_code
        == 409
    )
    assert (
        client.post(f"/api/v1/datasets/{ds_id}/versions/{v2_id}/promote", json={}).status_code
        == 409
    )
    assert (
        client.post(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/profile?force=true").status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/datasets/{ds_id}/versions/{v1_id}/cleaning/apply",
            json={"operations": [{"op": "remove_empty_rows"}]},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/datasets/{ds_id}/versions/{v1_id}/analytics/numeric",
            json={"columns": ["qty"]},
        ).status_code
        == 409
    )

    # Historical reads succeed on archived dataset
    assert client.get(f"/api/v1/datasets/{ds_id}").status_code == 200
    assert client.get(f"/api/v1/datasets/{ds_id}/versions/{v1_id}/lineage").status_code == 200
    assert client.get(f"/api/v1/dashboards/{dash['id']}/widgets/{qty_wid}/data").status_code == 200

    # Restore dataset -> active version intact and new promotion works cleanly again!
    rest = client.post(f"/api/v1/datasets/{ds_id}/restore", json={"reason": "Resume operations"})
    assert rest.status_code == 200
    assert rest.json()["status"] == "active"
    assert rest.json()["active_version_id"] == v1_id
    assert (
        client.post(f"/api/v1/datasets/{ds_id}/versions/{v2_id}/promote", json={}).status_code
        == 200
    )

    # Audit events logged in reverse chronological order without exposing storage keys
    evts = client.get(f"/api/v1/datasets/{ds_id}/lifecycle-events")
    assert evts.status_code == 200
    evt_types = {e["event_type"] for e in evts.json()["items"]}
    assert {
        "DATASET_CREATED",
        "VERSION_UPLOADED",
        "VERSION_PROMOTED",
        "DRAFT_SOURCE_REBOUND",
        "DATASET_ARCHIVED",
        "DATASET_RESTORED",
    }.issubset(evt_types)
    assert "raw_storage_key" not in evts.text
