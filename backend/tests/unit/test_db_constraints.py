"""Database integrity tests for foreign keys, composite constraints, and rollbacks."""

from __future__ import annotations

import pytest
from app.core.exceptions import ConflictError
from app.models.dashboard import Dashboard
from app.models.dashboard_revision import DashboardRevision
from app.models.dashboard_share import DashboardShare
from app.models.dashboard_widget import DashboardWidget
from app.models.dataset import Dataset
from app.models.dataset_analysis import DatasetAnalysis
from app.models.dataset_cleaning_run import DatasetCleaningRun
from app.models.dataset_job import DatasetProcessingJob
from app.models.dataset_lifecycle_event import DatasetLifecycleEvent
from app.models.dataset_profile import DatasetProfile
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    AnalysisStatus,
    AnalysisType,
    CleaningRunStatus,
    DashboardShareStatus,
    DashboardStatus,
    ExportFormat,
    ExportJobStatus,
    ExportSourceType,
    JobStatus,
    LifecycleEventType,
    MembershipStatus,
    ProfileStatus,
    ProjectRole,
    ReportAuditEventType,
    UserStatus,
    VersionLifecycleStatus,
    VersionProcessingStatus,
    WidgetType,
    WorkspaceRole,
)
from app.models.export_job import ExportJob
from app.models.project import Project
from app.models.project_membership import ProjectMembership
from app.models.report_audit_event import ReportAuditEvent
from app.models.user import User
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership
from app.repositories.workspace_repository import WorkspaceRepository
from app.services.permission_service import ActorIdentity
from app.services.workspace_service import WorkspaceService
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def test_composite_foreign_keys_block_cross_workspace_membership_at_db_level(
    db_session: Session,
) -> None:
    user_owner = User(email="owner@test.local", full_name="Owner", status=UserStatus.ACTIVE)
    outsider = User(email="outsider@test.local", full_name="Outsider", status=UserStatus.ACTIVE)
    ws_a = Workspace(name="Workspace A", slug="workspace-a")
    ws_b = Workspace(name="Workspace B", slug="workspace-b")
    db_session.add_all([user_owner, outsider, ws_a, ws_b])
    db_session.flush()

    db_session.add_all(
        [
            WorkspaceMembership(
                workspace_id=ws_a.id,
                user_id=user_owner.id,
                workspace_role=WorkspaceRole.OWNER,
                status=MembershipStatus.ACTIVE,
            ),
            WorkspaceMembership(
                workspace_id=ws_b.id,
                user_id=outsider.id,
                workspace_role=WorkspaceRole.MEMBER,
                status=MembershipStatus.ACTIVE,
            ),
        ]
    )
    proj_a = Project(
        workspace_id=ws_a.id,
        name="Project A",
        slug="project-a",
        created_by=user_owner.id,
    )
    db_session.add(proj_a)
    db_session.commit()

    # Outsider is a member of Workspace B, NOT Workspace A: DB composite FK must reject!
    db_session.add(
        ProjectMembership(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            user_id=outsider.id,
            role=ProjectRole.VIEWER,
            status=MembershipStatus.ACTIVE,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Mismatched workspace_id vs project.workspace_id must also fail composite FK!
    db_session.add(
        ProjectMembership(
            workspace_id=ws_b.id,
            project_id=proj_a.id,
            user_id=outsider.id,
            role=ProjectRole.VIEWER,
            status=MembershipStatus.ACTIVE,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_restrict_foreign_keys_prevent_deleting_workspace_with_dependents(
    db_session: Session,
) -> None:
    user = User(email="owner2@test.local", full_name="Owner Two", status=UserStatus.ACTIVE)
    ws = Workspace(name="Protected WS", slug="protected-ws")
    db_session.add_all([user, ws])
    db_session.flush()
    db_session.add(
        WorkspaceMembership(
            workspace_id=ws.id,
            user_id=user.id,
            workspace_role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
    )
    db_session.commit()

    db_session.delete(ws)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_transaction_rollback_leaves_no_orphan_workspace_on_failure(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = User(email="tx@test.local", full_name="Tx User", status=UserStatus.ACTIVE)
    db_session.add(user)
    db_session.commit()

    actor = ActorIdentity(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        auth_mode="development_fixed",
    )

    def fail_add_membership(*_args, **_kwargs) -> None:
        raise IntegrityError("simulated constraint failure", None, BaseException())

    monkeypatch.setattr(WorkspaceRepository, "add_membership", fail_add_membership)

    with pytest.raises(ConflictError):
        WorkspaceService.create_workspace(db_session, actor, name="Rollback WS", slug="rollback-ws")

    assert WorkspaceRepository.get_by_slug(db_session, "rollback-ws") is None


def test_dataset_composite_fks_and_duplicate_active_job_prevention(
    db_session: Session,
) -> None:
    user = User(email="dsowner@test.local", full_name="DS Owner", status=UserStatus.ACTIVE)
    ws_a = Workspace(name="DS WS A", slug="ds-ws-a")
    ws_b = Workspace(name="DS WS B", slug="ds-ws-b")
    db_session.add_all([user, ws_a, ws_b])
    db_session.flush()

    proj_a = Project(workspace_id=ws_a.id, name="Proj A", slug="proj-a", created_by=user.id)
    db_session.add(proj_a)
    db_session.commit()

    # Cross-workspace project reference blocked at DB level
    db_session.add(
        Dataset(
            workspace_id=ws_b.id,
            project_id=proj_a.id,
            name="Cross Tenant DS",
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    dataset = Dataset(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        name="Valid DS",
        created_by=user.id,
    )
    db_session.add(dataset)
    db_session.flush()

    version = DatasetVersion(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dataset_id=dataset.id,
        version_number=1,
        original_filename="valid.csv",
        raw_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v1/raw.csv",
        analytical_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v1/data.parquet",
        file_size=100,
        checksum_sha256="a" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.PROCESSING,
        created_by=user.id,
    )
    db_session.add(version)
    db_session.flush()

    db_session.add(
        DatasetProcessingJob(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dataset_id=dataset.id,
            dataset_version_id=version.id,
            status=JobStatus.PROCESSING,
            progress=50,
            created_by=user.id,
        )
    )
    db_session.flush()

    # Partial unique index prevents duplicate active job for the same dataset version
    db_session.add(
        DatasetProcessingJob(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dataset_id=dataset.id,
            dataset_version_id=version.id,
            status=JobStatus.PENDING,
            progress=0,
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_profile_and_cleaning_run_composite_fks_and_active_run_uniqueness(
    db_session: Session,
) -> None:
    user = User(email="p4const@test.local", full_name="P4 Constraints", status=UserStatus.ACTIVE)
    ws_a = Workspace(name="P4 WS A", slug="p4-ws-a")
    ws_b = Workspace(name="P4 WS B", slug="p4-ws-b")
    db_session.add_all([user, ws_a, ws_b])
    db_session.flush()

    proj_a = Project(workspace_id=ws_a.id, name="P4 Proj A", slug="p4-proj-a", created_by=user.id)
    db_session.add(proj_a)
    db_session.flush()

    ds_a = Dataset(workspace_id=ws_a.id, project_id=proj_a.id, name="P4 DS", created_by=user.id)
    db_session.add(ds_a)
    db_session.flush()

    ver_a = DatasetVersion(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dataset_id=ds_a.id,
        version_number=1,
        original_filename="p4.csv",
        raw_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v1/raw.csv",
        analytical_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v1/data.parquet",
        file_size=50,
        checksum_sha256="b" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        created_by=user.id,
    )
    db_session.add(ver_a)
    db_session.commit()

    # Cross-workspace profile FK rejected
    db_session.add(
        DatasetProfile(
            workspace_id=ws_b.id,
            project_id=proj_a.id,
            dataset_id=ds_a.id,
            dataset_version_id=ver_a.id,
            status=ProfileStatus.COMPLETED,
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Active cleaning run partial unique constraint rejects concurrent duplicate config_hash
    db_session.add(
        DatasetCleaningRun(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dataset_id=ds_a.id,
            source_version_id=ver_a.id,
            status=CleaningRunStatus.PROCESSING,
            config_hash="hash123",
            cleaning_config={"operations": []},
            created_by=user.id,
        )
    )
    db_session.flush()

    db_session.add(
        DatasetCleaningRun(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dataset_id=ds_a.id,
            source_version_id=ver_a.id,
            status=CleaningRunStatus.PENDING,
            config_hash="hash123",
            cleaning_config={"operations": []},
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_dataset_analysis_composite_fks_and_active_uniqueness(
    db_session: Session,
) -> None:
    user = User(email="p5const@test.local", full_name="P5 Constraints", status=UserStatus.ACTIVE)
    ws_a = Workspace(name="P5 WS A", slug="p5-ws-a")
    ws_b = Workspace(name="P5 WS B", slug="p5-ws-b")
    db_session.add_all([user, ws_a, ws_b])
    db_session.flush()

    proj_a = Project(workspace_id=ws_a.id, name="P5 Proj A", slug="p5-proj-a", created_by=user.id)
    db_session.add(proj_a)
    db_session.flush()

    ds_a = Dataset(workspace_id=ws_a.id, project_id=proj_a.id, name="P5 DS", created_by=user.id)
    db_session.add(ds_a)
    db_session.flush()

    ver_a1 = DatasetVersion(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dataset_id=ds_a.id,
        version_number=1,
        original_filename="p5_v1.csv",
        raw_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v1/raw.csv",
        analytical_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v1/data.parquet",
        file_size=50,
        checksum_sha256="c" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        created_by=user.id,
    )
    ver_a2 = DatasetVersion(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dataset_id=ds_a.id,
        version_number=2,
        original_filename="p5_v2.csv",
        raw_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v2/raw.csv",
        analytical_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v2/data.parquet",
        file_size=50,
        checksum_sha256="d" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        created_by=user.id,
    )
    db_session.add_all([ver_a1, ver_a2])
    db_session.flush()

    run_v1 = DatasetCleaningRun(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dataset_id=ds_a.id,
        source_version_id=ver_a1.id,
        status=CleaningRunStatus.COMPLETED,
        config_hash="cleanhash1",
        cleaning_config={"operations": []},
        created_by=user.id,
    )
    db_session.add(run_v1)
    db_session.commit()

    # Cross-workspace FK rejected
    db_session.add(
        DatasetAnalysis(
            workspace_id=ws_b.id,
            project_id=proj_a.id,
            dataset_id=ds_a.id,
            source_version_id=ver_a1.id,
            analysis_type=AnalysisType.NUMERIC_SUMMARY,
            analysis_name="Bad Tenant",
            analysis_config={},
            config_hash="h1",
            source_checksum_sha256="c" * 64,
            engine_version="2.0.1",
            status=AnalysisStatus.COMPLETED,
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Cross-version cleaning run FK rejected (run_v1 belongs to ver_a1, not ver_a2)
    db_session.add(
        DatasetAnalysis(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dataset_id=ds_a.id,
            source_version_id=ver_a2.id,
            source_cleaning_run_id=run_v1.id,
            analysis_type=AnalysisType.NUMERIC_SUMMARY,
            analysis_name="Mismatched Run",
            analysis_config={},
            config_hash="h2",
            source_checksum_sha256="d" * 64,
            engine_version="2.0.1",
            status=AnalysisStatus.COMPLETED,
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Partial unique index blocks duplicate active analysis with same version & config_hash
    db_session.add(
        DatasetAnalysis(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dataset_id=ds_a.id,
            source_version_id=ver_a1.id,
            source_cleaning_run_id=run_v1.id,
            analysis_type=AnalysisType.NUMERIC_SUMMARY,
            analysis_name="Active 1",
            analysis_config={},
            config_hash="activehash",
            source_checksum_sha256="c" * 64,
            engine_version="2.0.1",
            status=AnalysisStatus.PROCESSING,
            created_by=user.id,
        )
    )
    db_session.flush()

    db_session.add(
        DatasetAnalysis(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dataset_id=ds_a.id,
            source_version_id=ver_a1.id,
            source_cleaning_run_id=run_v1.id,
            analysis_type=AnalysisType.NUMERIC_SUMMARY,
            analysis_name="Active 2",
            analysis_config={},
            config_hash="activehash",
            source_checksum_sha256="c" * 64,
            engine_version="2.0.1",
            status=AnalysisStatus.PENDING,
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_dashboard_widget_and_revision_composite_fks_and_name_uniqueness(
    db_session: Session,
) -> None:
    user = User(email="p6const@test.local", full_name="P6 Constraints", status=UserStatus.ACTIVE)
    ws_a = Workspace(name="P6 WS A", slug="p6-ws-a")
    ws_b = Workspace(name="P6 WS B", slug="p6-ws-b")
    db_session.add_all([user, ws_a, ws_b])
    db_session.flush()

    proj_a = Project(workspace_id=ws_a.id, name="P6 Proj A", slug="p6-proj-a", created_by=user.id)
    proj_b = Project(workspace_id=ws_b.id, name="P6 Proj B", slug="p6-proj-b", created_by=user.id)
    db_session.add_all([proj_a, proj_b])
    db_session.flush()

    ds_a = Dataset(workspace_id=ws_a.id, project_id=proj_a.id, name="P6 DS A", created_by=user.id)
    ds_b = Dataset(workspace_id=ws_b.id, project_id=proj_b.id, name="P6 DS B", created_by=user.id)
    db_session.add_all([ds_a, ds_b])
    db_session.flush()

    ver_a = DatasetVersion(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dataset_id=ds_a.id,
        version_number=1,
        original_filename="p6_a.csv",
        raw_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v1/raw.csv",
        analytical_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/v1/data.parquet",
        file_size=50,
        checksum_sha256="e" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        created_by=user.id,
    )
    ver_b = DatasetVersion(
        workspace_id=ws_b.id,
        project_id=proj_b.id,
        dataset_id=ds_b.id,
        version_number=1,
        original_filename="p6_b.csv",
        raw_storage_key=f"workspaces/{ws_b.id}/projects/{proj_b.id}/v1/raw.csv",
        analytical_storage_key=f"workspaces/{ws_b.id}/projects/{proj_b.id}/v1/data.parquet",
        file_size=50,
        checksum_sha256="f" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        created_by=user.id,
    )
    db_session.add_all([ver_a, ver_b])
    db_session.flush()

    dash_a = Dashboard(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        name="Executive Overview",
        status=DashboardStatus.DRAFT,
        created_by=user.id,
        updated_by=user.id,
    )
    db_session.add(dash_a)
    db_session.commit()

    # Non-archived duplicate name in same project blocked by partial unique index
    db_session.add(
        Dashboard(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            name="  executive   overview ",
            status=DashboardStatus.PUBLISHED,
            created_by=user.id,
            updated_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Cross-project dataset FK on DashboardWidget blocked at DB level
    db_session.add(
        DashboardWidget(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dashboard_id=dash_a.id,
            dataset_id=ds_b.id,
            dataset_version_id=ver_b.id,
            title="Illegal Cross Tenant Widget",
            widget_type=WidgetType.KPI,
            configuration={},
            data_source_config={},
            display_options={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Cross-dataset version FK blocked at DB level
    db_session.add(
        DashboardWidget(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dashboard_id=dash_a.id,
            dataset_id=ds_a.id,
            dataset_version_id=ver_b.id,
            title="Wrong Version",
            widget_type=WidgetType.KPI,
            configuration={},
            data_source_config={},
            display_options={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Duplicate revision_number per dashboard blocked
    db_session.add(
        DashboardRevision(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dashboard_id=dash_a.id,
            revision_number=1,
            change_summary="Rev 1",
            created_by=user.id,
        )
    )
    db_session.flush()
    db_session.add(
        DashboardRevision(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dashboard_id=dash_a.id,
            revision_number=1,
            change_summary="Dup Rev 1",
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_dataset_single_active_version_and_lifecycle_event_constraints(
    db_session: Session,
) -> None:
    user = User(email="p8const@test.local", full_name="P8 Constraints", status=UserStatus.ACTIVE)
    ws_a = Workspace(name="P8 WS A", slug="p8-ws-a")
    ws_b = Workspace(name="P8 WS B", slug="p8-ws-b")
    db_session.add_all([user, ws_a, ws_b])
    db_session.flush()

    proj_a = Project(workspace_id=ws_a.id, name="P8 Proj A", slug="p8-proj-a", created_by=user.id)
    proj_b = Project(workspace_id=ws_b.id, name="P8 Proj B", slug="p8-proj-b", created_by=user.id)
    db_session.add_all([proj_a, proj_b])
    db_session.flush()

    ds_a = Dataset(workspace_id=ws_a.id, project_id=proj_a.id, name="P8 DS A", created_by=user.id)
    ds_b = Dataset(workspace_id=ws_b.id, project_id=proj_b.id, name="P8 DS B", created_by=user.id)
    db_session.add_all([ds_a, ds_b])
    db_session.flush()

    v1 = DatasetVersion(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dataset_id=ds_a.id,
        version_number=1,
        original_filename="v1.csv",
        raw_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/p8_v1/raw.csv",
        analytical_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/p8_v1/data.parquet",
        file_size=10,
        checksum_sha256="1" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        lifecycle_status=VersionLifecycleStatus.ACTIVE,
        created_by=user.id,
    )
    v2 = DatasetVersion(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dataset_id=ds_a.id,
        version_number=2,
        original_filename="v2.csv",
        raw_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/p8_v2/raw.csv",
        analytical_storage_key=f"workspaces/{ws_a.id}/projects/{proj_a.id}/p8_v2/data.parquet",
        file_size=10,
        checksum_sha256="2" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        lifecycle_status=VersionLifecycleStatus.READY,
        created_by=user.id,
    )
    v_b = DatasetVersion(
        workspace_id=ws_b.id,
        project_id=proj_b.id,
        dataset_id=ds_b.id,
        version_number=1,
        original_filename="vb.csv",
        raw_storage_key=f"workspaces/{ws_b.id}/projects/{proj_b.id}/p8_vb/raw.csv",
        analytical_storage_key=f"workspaces/{ws_b.id}/projects/{proj_b.id}/p8_vb/data.parquet",
        file_size=10,
        checksum_sha256="3" * 64,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        lifecycle_status=VersionLifecycleStatus.READY,
        created_by=user.id,
    )
    db_session.add_all([v1, v2, v_b])
    db_session.flush()
    ds_a.active_version_id = v1.id
    db_session.commit()

    # Partial unique index blocks promoting v2 to ACTIVE without superseding v1
    v2.lifecycle_status = VersionLifecycleStatus.ACTIVE
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Cross-tenant version reference inside DatasetLifecycleEvent blocked at DB level
    db_session.add(
        DatasetLifecycleEvent(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dataset_id=ds_a.id,
            version_id=v_b.id,
            event_type=LifecycleEventType.VERSION_PROMOTED,
            actor_id=user.id,
            reason="Illegal cross-tenant link",
            previous_state={},
            resulting_state={},
            metadata_json={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Deleting active version blocked by RESTRICT
    db_session.delete(v1)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_phase9_export_share_and_audit_constraints(db_session: Session) -> None:
    user = User(email="p9const@test.local", full_name="P9 Const", status=UserStatus.ACTIVE)
    ws_a = Workspace(name="P9 WS A", slug="p9-ws-a")
    ws_b = Workspace(name="P9 WS B", slug="p9-ws-b")
    db_session.add_all([user, ws_a, ws_b])
    db_session.flush()

    proj_a = Project(workspace_id=ws_a.id, name="P9 Proj A", slug="p9-proj-a", created_by=user.id)
    proj_b = Project(workspace_id=ws_b.id, name="P9 Proj B", slug="p9-proj-b", created_by=user.id)
    db_session.add_all([proj_a, proj_b])
    db_session.flush()

    ds_b = Dataset(workspace_id=ws_b.id, project_id=proj_b.id, name="P9 DS B", created_by=user.id)
    dash_a = Dashboard(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        name="P9 Dash A",
        name_normalized="p9 dash a",
        status=DashboardStatus.PUBLISHED,
        created_by=user.id,
        updated_by=user.id,
    )
    dash_b = Dashboard(
        workspace_id=ws_b.id,
        project_id=proj_b.id,
        name="P9 Dash B",
        name_normalized="p9 dash b",
        status=DashboardStatus.PUBLISHED,
        created_by=user.id,
        updated_by=user.id,
    )
    db_session.add_all([ds_b, dash_a, dash_b])
    db_session.flush()

    rev_a = DashboardRevision(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dashboard_id=dash_a.id,
        revision_number=1,
        change_summary="Pub",
        is_published_snapshot=True,
        created_by=user.id,
    )
    rev_b = DashboardRevision(
        workspace_id=ws_b.id,
        project_id=proj_b.id,
        dashboard_id=dash_b.id,
        revision_number=1,
        change_summary="Pub B",
        is_published_snapshot=True,
        created_by=user.id,
    )
    db_session.add_all([rev_a, rev_b])
    db_session.commit()

    # 1. Cross-tenant ExportJob dataset link blocked at DB level
    db_session.add(
        ExportJob(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            requested_by=user.id,
            export_type=ExportSourceType.DATASET_ROWS,
            export_format=ExportFormat.CSV,
            dataset_id=ds_b.id,
            config_hash="0" * 64,
            output_filename="out.csv",
            content_type="text/csv",
            status=ExportJobStatus.PENDING,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # 2. ExportJob idempotency index blocks duplicate active key per actor+project
    j1 = ExportJob(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        requested_by=user.id,
        export_type=ExportSourceType.DASHBOARD,
        export_format=ExportFormat.PDF,
        dashboard_id=dash_a.id,
        dashboard_revision_id=rev_a.id,
        config_hash="1" * 64,
        idempotency_key="idem-p9",
        output_filename="d.pdf",
        content_type="application/pdf",
        status=ExportJobStatus.PENDING,
    )
    db_session.add(j1)
    db_session.commit()
    db_session.add(
        ExportJob(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            requested_by=user.id,
            export_type=ExportSourceType.DASHBOARD,
            export_format=ExportFormat.PDF,
            dashboard_id=dash_a.id,
            dashboard_revision_id=rev_a.id,
            config_hash="1" * 64,
            idempotency_key="idem-p9",
            output_filename="d2.pdf",
            content_type="application/pdf",
            status=ExportJobStatus.PROCESSING,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # 3. Cross-tenant DashboardShare revision link & duplicate token_hash blocked at DB level
    db_session.add(
        DashboardShare(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dashboard_id=dash_a.id,
            published_revision_id=rev_b.id,
            token_hash="a" * 64,
            status=DashboardShareStatus.ACTIVE,
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    s1 = DashboardShare(
        workspace_id=ws_a.id,
        project_id=proj_a.id,
        dashboard_id=dash_a.id,
        published_revision_id=rev_a.id,
        token_hash="b" * 64,
        status=DashboardShareStatus.ACTIVE,
        created_by=user.id,
    )
    db_session.add(s1)
    db_session.commit()
    db_session.add(
        DashboardShare(
            workspace_id=ws_a.id,
            project_id=proj_a.id,
            dashboard_id=dash_a.id,
            published_revision_id=rev_a.id,
            token_hash="b" * 64,
            status=DashboardShareStatus.ACTIVE,
            created_by=user.id,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # 4. ReportAuditEvent cross-workspace project link blocked at DB level
    db_session.add(
        ReportAuditEvent(
            workspace_id=ws_a.id,
            project_id=proj_b.id,
            event_type=ReportAuditEventType.SHARE_CREATED,
            status="success",
            actor_id=user.id,
            details_json={},
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()
