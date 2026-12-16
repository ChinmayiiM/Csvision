"""Atomic Phase 8 dataset versioning, promotion, rollback, archival, deletion & lineage service."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.dataset import Dataset
from app.models.dataset_lifecycle_event import DatasetLifecycleEvent
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    DashboardStatus,
    DatasetStatus,
    LifecycleEventType,
    ProfileStatus,
    ProjectRole,
    QualitySeverity,
    VersionLifecycleStatus,
    VersionProcessingStatus,
)
from app.repositories.dashboard_repository import DashboardRepository
from app.repositories.dataset_lifecycle_repository import DatasetLifecycleRepository
from app.repositories.dataset_repository import DatasetRepository
from app.repositories.profiling_repository import ProfilingRepository
from app.schemas.dashboard_customization import DashboardConfigurationPatchRequest
from app.schemas.dataset_lifecycle import (
    DatasetArchiveRequest,
    DatasetRestoreRequest,
    DraftSourceRebindRequest,
    VersionArchiveRequest,
    VersionPromotionRequest,
    VersionRollbackRequest,
)
from app.services.dashboard_service import (
    DashboardService,
    _bump_dashboard_version_atomic,
    _commit_dashboard_transaction,
    _create_revision_record,
)
from app.services.dashboard_validation_service import validate_proposed_dashboard_configuration
from app.services.permission_service import (
    ActorIdentity,
    ProjectAccessContext,
    ProjectPermission,
)
from app.services.scoping_service import resolve_project_access
from app.storage.base import StorageBackend


def _resolve_dataset_access(
    db: Session,
    actor: ActorIdentity,
    dataset_id: uuid.UUID,
    permission: ProjectPermission,
    *,
    for_update: bool = False,
    expected_lifecycle_revision: int | None = None,
) -> tuple[Dataset, ProjectAccessContext]:
    dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
    if dataset is None:
        raise NotFoundError("Dataset not found.")

    context = resolve_project_access(
        db,
        actor,
        dataset.project_id,
        expected_workspace_id=dataset.workspace_id,
        permission=permission,
    )
    if for_update:
        locked = DatasetRepository.get_dataset_in_project(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            for_update=True,
        )
        assert locked is not None
        dataset = locked

    if (
        expected_lifecycle_revision is not None
        and dataset.lifecycle_revision != expected_lifecycle_revision
    ):
        raise ConflictError(
            "Dataset lifecycle state changed concurrently; refresh to obtain latest revision.",
            details={
                "code": "LIFECYCLE_CONCURRENCY_CONFLICT",
                "expected_lifecycle_revision": expected_lifecycle_revision,
                "current_lifecycle_revision": dataset.lifecycle_revision,
            },
        )
    return dataset, context


def _build_validation_report(
    db: Session,
    settings: Settings,
    storage: StorageBackend,
    *,
    dataset: Dataset,
    version: DatasetVersion,
    require_profile_override: bool | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Run hard integrity/artifact/checksum checks and non-blocking profile quality warnings."""
    hard_failures: list[dict[str, str]] = []
    warnings_diag: list[dict[str, str]] = []
    info_diag: list[dict[str, str]] = []
    warning_msgs: list[str] = []

    raw_exists = bool(version.raw_storage_key and storage.exists(version.raw_storage_key))
    pq_exists = bool(
        version.analytical_storage_key and storage.exists(version.analytical_storage_key)
    )
    artifacts_present = raw_exists and pq_exists
    if not artifacts_present:
        raise ConflictError(
            f"Required source artifacts are missing for version v{version.version_number}.",
            details={
                "code": "VERSION_ARTIFACT_MISSING",
                "raw_exists": raw_exists,
                "analytical_exists": pq_exists,
            },
        )

    raw_meta = storage.get_metadata(version.raw_storage_key)
    checksum_verified = raw_meta.sha256 == version.checksum_sha256
    if not checksum_verified:
        raise ConflictError(
            f"Source artifact checksum mismatch for version v{version.version_number}.",
            details={
                "code": "VERSION_CHECKSUM_MISMATCH",
                "expected_checksum": version.checksum_sha256,
                "actual_checksum": raw_meta.sha256,
            },
        )
    storage.get_metadata(version.analytical_storage_key or "")

    if version.column_count is None or version.column_count <= 0:
        hard_failures.append(
            {
                "code": "NO_COLUMNS",
                "severity": "ERROR",
                "message": "Dataset version contains zero columns.",
            }
        )
    if version.row_count is None or version.row_count <= 0:
        hard_failures.append(
            {
                "code": "EMPTY_DATASET",
                "severity": "ERROR",
                "message": "Dataset version contains zero data rows and cannot be promoted.",
            }
        )

    profile = ProfilingRepository.get_profile_by_version(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=version.id,
    )
    need_profile = (
        require_profile_override
        if require_profile_override is not None
        else settings.DATASET_PROMOTION_REQUIRE_PROFILE
    )

    if profile is None or profile.status != ProfileStatus.COMPLETED:
        msg = "Version has not been profiled yet; promoting based on schema ingestion metadata."
        if need_profile:
            hard_failures.append(
                {
                    "code": "PROFILE_REQUIRED_FOR_PROMOTION",
                    "severity": "ERROR",
                    "message": "Completed profile is required prior to version activation.",
                }
            )
        else:
            warnings_diag.append(
                {"code": "PROFILE_NOT_AVAILABLE", "severity": "WARNING", "message": msg}
            )
            warning_msgs.append(msg)
    else:
        info_diag.append(
            {
                "code": "PROFILE_COMPLETED",
                "severity": "INFO",
                "message": (
                    f"Profiled {profile.total_rows} rows across {profile.total_columns} columns "
                    f"({profile.missing_percentage}% missing cells)."
                ),
            }
        )
        for issue in profile.quality_issues or []:
            sev = str(issue.get("severity", "INFO"))
            icode = str(issue.get("issue_code", "QUALITY_ISSUE"))
            desc = str(issue.get("description", "Quality issue detected."))
            if sev == QualitySeverity.CRITICAL.value and icode == "EMPTY_DATASET":
                hard_failures.append({"code": icode, "severity": "ERROR", "message": desc})
            elif sev in (
                QualitySeverity.CRITICAL.value,
                QualitySeverity.HIGH.value,
                QualitySeverity.MEDIUM.value,
            ):
                warnings_diag.append({"code": icode, "severity": "WARNING", "message": desc})
                warning_msgs.append(f"[{sev}] {desc}")
            else:
                info_diag.append({"code": icode, "severity": "INFO", "message": desc})

    summary = {
        "eligible": len(hard_failures) == 0,
        "artifacts_present": artifacts_present,
        "checksum_verified": checksum_verified,
        "hard_failures": hard_failures,
        "warnings": warnings_diag,
        "info": info_diag,
    }
    return summary, warning_msgs


def _collect_dependencies_internal(
    db: Session,
    *,
    dataset: Dataset,
    version_id: uuid.UUID | None,
    hide_drafts: bool,
) -> dict[str, Any]:
    """Assemble batched dependencies without exposing draft titles/IDs to VIEWERs."""
    widget_pairs = DatasetLifecycleRepository.list_widget_bindings_with_dashboards(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=version_id,
    )
    pub_pairs = DatasetLifecycleRepository.list_published_revisions_in_project(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
    )
    cleaning_runs = DatasetLifecycleRepository.list_cleaning_runs_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=version_id,
    )
    analyses = DatasetLifecycleRepository.list_analyses_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=version_id,
    )
    event_count = DatasetLifecycleRepository.count_events_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
    )
    export_jobs_count = DatasetLifecycleRepository.count_export_jobs_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=version_id,
    )
    report_audit_count = DatasetLifecycleRepository.count_report_audit_events_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=version_id,
    )

    draft_by_dash: dict[uuid.UUID, dict[str, Any]] = {}
    all_dashboard_refs_count = len(widget_pairs)
    for w, d in widget_pairs:
        if d.status == DashboardStatus.DRAFT or d.status == DashboardStatus.PUBLISHED:
            entry = draft_by_dash.setdefault(
                d.id,
                {
                    "dashboard_id": d.id,
                    "name": d.name,
                    "status": d.status.value,
                    "widget_count": 0,
                    "bound_version_ids": set(),
                },
            )
            entry["widget_count"] += 1
            if w.dataset_version_id is not None:
                entry["bound_version_ids"].add(w.dataset_version_id)

    ds_str = str(dataset.id)
    ver_str = str(version_id) if version_id else None
    published_revs: list[dict[str, Any]] = []
    for rev, dash in pub_pairs:
        matched_vers: set[uuid.UUID] = set()
        for w_snap in rev.widgets_snapshot or []:
            if str(w_snap.get("dataset_id")) != ds_str:
                continue
            snap_vid = w_snap.get("dataset_version_id")
            if ver_str is not None and str(snap_vid) != ver_str:
                continue
            if snap_vid:
                matched_vers.add(uuid.UUID(str(snap_vid)))
        if matched_vers:
            published_revs.append(
                {
                    "dashboard_id": dash.id,
                    "dashboard_name": dash.name,
                    "revision_id": rev.id,
                    "revision_number": rev.revision_number,
                    "published_at": rev.published_at,
                    "bound_version_ids": sorted(matched_vers, key=str),
                }
            )

    draft_list: list[dict[str, Any]] = []
    redacted_drafts = 0
    for item in draft_by_dash.values():
        if hide_drafts and item["status"] != DashboardStatus.PUBLISHED.value:
            redacted_drafts += 1
            continue
        draft_list.append(
            {
                **item,
                "bound_version_ids": sorted(item["bound_version_ids"], key=str),
            }
        )

    is_target_active = (
        dataset.active_version_id is not None
        if version_id is None
        else (dataset.active_version_id == version_id)
    )
    blocking: list[str] = []
    if is_target_active:
        blocking.append("Active version pointer cannot be deleted while active.")
    if published_revs:
        blocking.append(
            f"Referenced by {len(published_revs)} immutable published dashboard revision(s)."
        )
    if all_dashboard_refs_count > 0:
        blocking.append(f"Referenced by {all_dashboard_refs_count} dashboard widget binding(s).")
    if cleaning_runs:
        blocking.append(f"Has {len(cleaning_runs)} cleaning run lineage record(s).")
    if analyses:
        blocking.append(f"Has {len(analyses)} persisted analytical result(s).")
    if version_id is None and event_count > 0:
        blocking.append(f"Dataset holds {event_count} immutable lifecycle audit event(s).")
    if export_jobs_count > 0:
        blocking.append(f"Referenced by {export_jobs_count} export job record(s).")
    if report_audit_count > 0:
        blocking.append(f"Dataset holds {report_audit_count} immutable report audit event(s).")

    return {
        "dataset_id": dataset.id,
        "dataset_status": dataset.status,
        "version_id": version_id,
        "has_active_version": dataset.active_version_id is not None,
        "safe_to_delete": len(blocking) == 0,
        "blocking_reasons": blocking,
        "summary": {
            "widget_bindings": all_dashboard_refs_count,
            "published_revisions": len(published_revs),
            "cleaning_runs": len(cleaning_runs),
            "analyses": len(analyses),
            "lifecycle_events": event_count,
            "export_jobs": export_jobs_count,
            "report_audit_events": report_audit_count,
        },
        "draft_dashboards": draft_list,
        "redacted_draft_dashboards_count": redacted_drafts,
        "published_dashboard_revisions": published_revs,
        "cleaning_runs_count": len(cleaning_runs),
        "analyses_count": len(analyses),
        "lifecycle_event_count": event_count,
    }


class DatasetLifecycleService:
    """Orchestrates explicit active versions, promotions, rollbacks, archival & lineage."""

    @staticmethod
    def get_active_version(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
    ) -> dict[str, Any]:
        dataset, _ctx = _resolve_dataset_access(
            db, actor, dataset_id, ProjectPermission.INSPECT_DATA
        )
        active_ver = None
        if dataset.active_version_id is not None:
            active_ver = DatasetRepository.get_version_in_dataset(
                db,
                workspace_id=dataset.workspace_id,
                project_id=dataset.project_id,
                dataset_id=dataset.id,
                version_id=dataset.active_version_id,
            )

        last_evt = DatasetLifecycleRepository.get_latest_activation_event(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
        )
        prev_id = None
        prev_num = None
        if last_evt and last_evt.previous_state.get("active_version_id"):
            prev_id = uuid.UUID(str(last_evt.previous_state["active_version_id"]))
            prev_num = last_evt.previous_state.get("active_version_number")

        return {
            "dataset_id": dataset.id,
            "dataset_status": dataset.status,
            "lifecycle_revision": dataset.lifecycle_revision,
            "has_active_version": active_ver is not None,
            "active_version": active_ver,
            "previous_active_version_id": prev_id,
            "previous_active_version_number": prev_num,
        }

    @staticmethod
    def _activate_version(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        *,
        dataset_id: uuid.UUID,
        target_version_id: uuid.UUID,
        operation: str,
        reason: str | None,
        expected_lifecycle_revision: int | None,
        require_profile: bool | None = None,
    ) -> dict[str, Any]:
        dataset, _ctx = _resolve_dataset_access(
            db,
            actor,
            dataset_id,
            ProjectPermission.MANAGE_PROJECT_SETTINGS,
            for_update=True,
            expected_lifecycle_revision=expected_lifecycle_revision,
        )
        if dataset.status != DatasetStatus.ACTIVE:
            raise ConflictError(
                f"Cannot {operation} version on an archived dataset.",
                details={"code": "DATASET_ARCHIVED"},
            )

        target = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=target_version_id,
            for_update=True,
        )
        if target is None:
            raise NotFoundError("Requested version not found in this dataset.")

        if target.lifecycle_status == VersionLifecycleStatus.ACTIVE:
            raise ConflictError(
                f"Version v{target.version_number} is already the active version.",
                details={"code": "ACTIVE_VERSION_CONFLICT"},
            )
        if target.processing_status != VersionProcessingStatus.COMPLETED:
            raise ConflictError(
                f"Cannot {operation} version v{target.version_number} in processing status "
                f"'{target.processing_status.value}'.",
                details={"code": "VERSION_NOT_ELIGIBLE"},
            )
        if target.lifecycle_status not in (
            VersionLifecycleStatus.READY,
            VersionLifecycleStatus.SUPERSEDED,
        ):
            raise ValidationError(
                f"Version v{target.version_number} lifecycle status "
                f"'{target.lifecycle_status.value}' is not eligible for {operation}.",
                details={"code": "INVALID_VERSION_TRANSITION"},
            )

        validation, warning_msgs = _build_validation_report(
            db,
            settings,
            storage,
            dataset=dataset,
            version=target,
            require_profile_override=require_profile,
        )
        if not validation["eligible"]:
            raise ValidationError(
                f"Version v{target.version_number} failed pre-{operation} validation checks.",
                details={"code": "VERSION_NOT_ELIGIBLE", "validation": validation},
            )

        prev_active = DatasetRepository.get_active_version_in_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            for_update=True,
        )
        expected_rev = dataset.lifecycle_revision
        now = datetime.now(UTC)
        prev_state = {
            "active_version_id": str(prev_active.id) if prev_active else None,
            "active_version_number": prev_active.version_number if prev_active else None,
            "target_version_lifecycle": target.lifecycle_status.value,
        }
        event_type = (
            LifecycleEventType.VERSION_PROMOTED
            if operation == "promote"
            else LifecycleEventType.VERSION_ROLLED_BACK
        )

        # Report drafts bound to other versions cleanly WITHOUT modifying or rebinding them
        widget_pairs = DatasetLifecycleRepository.list_widget_bindings_with_dashboards(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
        )
        affected_by_dash: dict[uuid.UUID, dict[str, Any]] = {}
        for w, dash in widget_pairs:
            if w.dataset_version_id != target.id and dash.status != DashboardStatus.ARCHIVED:
                item = affected_by_dash.setdefault(
                    dash.id,
                    {
                        "dashboard_id": dash.id,
                        "name": dash.name,
                        "status": dash.status.value,
                        "widget_count": 0,
                        "bound_version_ids": set(),
                    },
                )
                item["widget_count"] += 1
                if w.dataset_version_id is not None:
                    item["bound_version_ids"].add(w.dataset_version_id)

        affected_list = [
            {**v, "bound_version_ids": sorted(v["bound_version_ids"], key=str)}
            for v in affected_by_dash.values()
        ]

        try:
            cas = db.execute(
                update(Dataset)
                .where(
                    Dataset.id == dataset.id,
                    Dataset.lifecycle_revision == expected_rev,
                )
                .values(
                    lifecycle_revision=expected_rev + 1,
                    active_version_id=None,
                    updated_at=now,
                )
            )
            if cas.rowcount != 1:
                db.rollback()
                raise ConflictError(
                    "Concurrent active version transition conflict; retry with latest state.",
                    details={"code": "LIFECYCLE_CONCURRENCY_CONFLICT"},
                )

            if prev_active is not None:
                prev_active.lifecycle_status = VersionLifecycleStatus.SUPERSEDED
                prev_active.superseded_at = now
                db.flush()

            target.lifecycle_status = VersionLifecycleStatus.ACTIVE
            target.promoted_at = now
            target.promoted_by = actor.user_id
            target.promotion_reason = reason
            dataset.active_version_id = target.id
            dataset.lifecycle_revision = expected_rev + 1

            event = DatasetLifecycleEvent(
                id=uuid.uuid4(),
                workspace_id=dataset.workspace_id,
                project_id=dataset.project_id,
                dataset_id=dataset.id,
                version_id=target.id,
                event_type=event_type,
                actor_id=actor.user_id,
                reason=reason or f"{operation.title()}d version v{target.version_number} to ACTIVE",
                previous_state=prev_state,
                resulting_state={
                    "active_version_id": str(target.id),
                    "active_version_number": target.version_number,
                    "target_version_lifecycle": target.lifecycle_status.value,
                    "previous_version_lifecycle": (
                        prev_active.lifecycle_status.value if prev_active else None
                    ),
                },
                metadata_json={
                    "checksum_sha256": target.checksum_sha256,
                    "warnings": warning_msgs,
                },
            )
            DatasetLifecycleRepository.create_event(db, event)
            db.commit()
            db.refresh(dataset)
            db.refresh(target)
            if prev_active is not None:
                db.refresh(prev_active)
        except (IntegrityError, OperationalError) as exc:
            db.rollback()
            raise ConflictError(
                "Concurrent active version transition conflict; retry with latest state.",
                details={"code": "LIFECYCLE_CONCURRENCY_CONFLICT"},
            ) from exc

        return {
            "event_id": event.id,
            "operation": operation,
            "dataset_id": dataset.id,
            "lifecycle_revision": dataset.lifecycle_revision,
            "previous_active_version": prev_active,
            "active_version": target,
            "validation": validation,
            "warnings": warning_msgs,
            "affected_draft_dashboards_count": len(affected_list),
            "affected_draft_dashboards": affected_list,
            "transitioned_at": now,
        }

    @staticmethod
    def promote_version(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: VersionPromotionRequest,
    ) -> dict[str, Any]:
        return DatasetLifecycleService._activate_version(
            db,
            actor,
            settings,
            storage,
            dataset_id=dataset_id,
            target_version_id=version_id,
            operation="promote",
            reason=request.reason,
            expected_lifecycle_revision=request.expected_lifecycle_revision,
            require_profile=request.require_profile,
        )

    @staticmethod
    def rollback_version(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        request: VersionRollbackRequest,
    ) -> dict[str, Any]:
        return DatasetLifecycleService._activate_version(
            db,
            actor,
            settings,
            storage,
            dataset_id=dataset_id,
            target_version_id=request.target_version_id,
            operation="rollback",
            reason=request.reason,
            expected_lifecycle_revision=request.expected_lifecycle_revision,
            require_profile=False,
        )

    @staticmethod
    def archive_version(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: VersionArchiveRequest,
    ) -> DatasetVersion:
        dataset, _ctx = _resolve_dataset_access(
            db,
            actor,
            dataset_id,
            ProjectPermission.MANAGE_PROJECT_SETTINGS,
            for_update=True,
            expected_lifecycle_revision=request.expected_lifecycle_revision,
        )
        version = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=version_id,
            for_update=True,
        )
        if version is None:
            raise NotFoundError("Dataset version not found.")
        if (
            dataset.active_version_id == version.id
            or version.lifecycle_status == VersionLifecycleStatus.ACTIVE
        ):
            raise ConflictError(
                "Cannot archive the currently active version; promote another version first.",
                details={"code": "ACTIVE_VERSION_CONFLICT"},
            )
        if version.lifecycle_status == VersionLifecycleStatus.ARCHIVED:
            raise ConflictError(
                "Dataset version is already archived.",
                details={"code": "INVALID_VERSION_TRANSITION"},
            )

        deps = _collect_dependencies_internal(
            db, dataset=dataset, version_id=version.id, hide_drafts=False
        )
        if deps["published_dashboard_revisions"]:
            raise ConflictError(
                "Cannot archive a version referenced by published dashboard snapshots.",
                details={"code": "VERSION_IN_USE"},
            )

        prev_status = version.lifecycle_status.value
        now = datetime.now(UTC)
        version.lifecycle_status = VersionLifecycleStatus.ARCHIVED
        version.archived_at = now
        dataset.lifecycle_revision += 1

        DatasetLifecycleRepository.create_event(
            db,
            DatasetLifecycleEvent(
                id=uuid.uuid4(),
                workspace_id=dataset.workspace_id,
                project_id=dataset.project_id,
                dataset_id=dataset.id,
                version_id=version.id,
                event_type=LifecycleEventType.VERSION_ARCHIVED,
                actor_id=actor.user_id,
                reason=request.reason or f"Archived version v{version.version_number}",
                previous_state={"lifecycle_status": prev_status},
                resulting_state={"lifecycle_status": VersionLifecycleStatus.ARCHIVED.value},
                metadata_json={"artifacts_preserved": True},
            ),
        )
        db.commit()
        db.refresh(version)
        return version

    @staticmethod
    def get_version_lineage(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
    ) -> dict[str, Any]:
        dataset, ctx = _resolve_dataset_access(
            db, actor, dataset_id, ProjectPermission.INSPECT_DATA
        )
        version = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=version_id,
        )
        if version is None:
            raise NotFoundError("Dataset version not found in this dataset.")

        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER
        jobs, _total_jobs = DatasetRepository.list_jobs_for_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            limit=50,
            offset=0,
        )
        version_jobs = [
            {
                "id": j.id,
                "status": j.status.value,
                "progress": j.progress,
                "completed_at": j.completed_at,
                "created_at": j.created_at,
            }
            for j in jobs
            if j.dataset_version_id == version.id
        ]

        profile = ProfilingRepository.get_profile_by_version(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=version.id,
        )
        runs = DatasetLifecycleRepository.list_cleaning_runs_for_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=version.id,
        )
        analyses = DatasetLifecycleRepository.list_analyses_for_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=version.id,
        )
        deps = _collect_dependencies_internal(
            db, dataset=dataset, version_id=version.id, hide_drafts=is_viewer
        )
        widget_pairs = DatasetLifecycleRepository.list_widget_bindings_with_dashboards(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=version.id,
        )

        visible_widgets: list[dict[str, Any]] = []
        redacted_drafts = 0
        for w, d in widget_pairs:
            if is_viewer and d.status != DashboardStatus.PUBLISHED:
                redacted_drafts += 1
                continue
            visible_widgets.append(
                {
                    "widget_id": w.id,
                    "widget_title": w.title,
                    "dashboard_id": d.id,
                    "dashboard_name": d.name,
                    "dashboard_status": d.status.value,
                    "cleaning_run_id": w.cleaning_run_id,
                }
            )

        missing_stages: list[str] = []
        if profile is None:
            missing_stages.append("profile")
        if not runs:
            missing_stages.append("cleaning_runs")
        if not analyses:
            missing_stages.append("analyses")
        if not visible_widgets and redacted_drafts == 0:
            missing_stages.append("dashboard_widgets")
        if not deps["published_dashboard_revisions"]:
            missing_stages.append("published_dashboard_revisions")

        return {
            "dataset_id": dataset.id,
            "version_id": version.id,
            "version_number": version.version_number,
            "lifecycle_status": version.lifecycle_status,
            "processing_status": version.processing_status.value,
            "raw_upload": {
                "original_filename": version.original_filename,
                "file_size": version.file_size,
                "checksum_sha256": version.checksum_sha256,
                "detected_encoding": version.detected_encoding,
                "detected_delimiter": version.detected_delimiter,
                "row_count": version.row_count,
                "column_count": version.column_count,
                "created_at": version.created_at,
                "created_by": version.created_by,
            },
            "processing_jobs": version_jobs,
            "profile": (
                {
                    "id": profile.id,
                    "status": profile.status.value,
                    "issue_count": profile.issue_count,
                    "missing_percentage": profile.missing_percentage,
                    "completed_at": profile.completed_at,
                }
                if profile is not None
                else None
            ),
            "cleaning_runs": [
                {
                    "id": r.id,
                    "status": r.status.value,
                    "output_row_count": r.output_row_count,
                    "output_column_count": r.output_column_count,
                    "output_checksum_sha256": r.output_checksum_sha256,
                    "completed_at": r.completed_at,
                }
                for r in runs
            ],
            "analyses": [
                {
                    "id": a.id,
                    "analysis_type": a.analysis_type.value,
                    "analysis_name": a.analysis_name,
                    "status": a.status.value,
                    "source_cleaning_run_id": a.source_cleaning_run_id,
                    "completed_at": a.completed_at,
                }
                for a in analyses
            ],
            "dashboard_widgets": visible_widgets,
            "published_dashboard_revisions": deps["published_dashboard_revisions"],
            "redacted_draft_widget_count": redacted_drafts,
            "missing_stages": missing_stages,
        }

    @staticmethod
    def get_dependencies(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        *,
        version_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        dataset, ctx = _resolve_dataset_access(
            db, actor, dataset_id, ProjectPermission.INSPECT_DATA
        )
        if version_id is not None:
            v = DatasetRepository.get_version_in_dataset(
                db,
                workspace_id=dataset.workspace_id,
                project_id=dataset.project_id,
                dataset_id=dataset.id,
                version_id=version_id,
            )
            if v is None:
                raise NotFoundError("Dataset version not found in this dataset.")
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER
        return _collect_dependencies_internal(
            db,
            dataset=dataset,
            version_id=version_id,
            hide_drafts=is_viewer,
        )

    @staticmethod
    def archive_dataset(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        request: DatasetArchiveRequest,
    ) -> dict[str, Any]:
        dataset, _ctx = _resolve_dataset_access(
            db,
            actor,
            dataset_id,
            ProjectPermission.MANAGE_PROJECT_SETTINGS,
            for_update=True,
            expected_lifecycle_revision=request.expected_lifecycle_revision,
        )
        if dataset.status == DatasetStatus.ARCHIVED:
            raise ConflictError(
                "Dataset is already archived.",
                details={"code": "DATASET_ARCHIVED"},
            )

        now = datetime.now(UTC)
        prev_state = {
            "status": dataset.status.value,
            "active_version_id": str(dataset.active_version_id)
            if dataset.active_version_id
            else None,
        }
        dataset.status = DatasetStatus.ARCHIVED
        dataset.archived_at = now
        dataset.archived_by = actor.user_id
        dataset.lifecycle_revision += 1

        deps = _collect_dependencies_internal(
            db, dataset=dataset, version_id=None, hide_drafts=False
        )
        deps["dataset_status"] = DatasetStatus.ARCHIVED
        event = DatasetLifecycleEvent(
            id=uuid.uuid4(),
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=dataset.active_version_id,
            event_type=LifecycleEventType.DATASET_ARCHIVED,
            actor_id=actor.user_id,
            reason=request.reason or "Archived dataset",
            previous_state=prev_state,
            resulting_state={
                "status": DatasetStatus.ARCHIVED.value,
                "active_version_id": str(dataset.active_version_id)
                if dataset.active_version_id
                else None,
            },
            metadata_json={"dependency_summary": deps["summary"]},
        )
        DatasetLifecycleRepository.create_event(db, event)
        db.commit()
        db.refresh(dataset)
        return {
            "dataset_id": dataset.id,
            "status": dataset.status,
            "lifecycle_revision": dataset.lifecycle_revision,
            "archived_at": now,
            "event_id": event.id,
            "active_version_preserved": dataset.active_version_id,
            "dependencies": deps,
        }

    @staticmethod
    def restore_dataset(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        request: DatasetRestoreRequest,
    ) -> dict[str, Any]:
        dataset, _ctx = _resolve_dataset_access(
            db,
            actor,
            dataset_id,
            ProjectPermission.MANAGE_PROJECT_SETTINGS,
            for_update=True,
            expected_lifecycle_revision=request.expected_lifecycle_revision,
        )
        if dataset.status != DatasetStatus.ARCHIVED:
            raise ConflictError(
                "Dataset is not archived and cannot be restored.",
                details={"code": "DATASET_NOT_ARCHIVED"},
            )

        warnings: list[str] = []
        active_valid = True
        preserved_active = dataset.active_version_id
        prev_state = {
            "status": dataset.status.value,
            "active_version_id": str(preserved_active) if preserved_active else None,
        }

        if preserved_active is not None:
            active_ver = DatasetRepository.get_version_in_dataset(
                db,
                workspace_id=dataset.workspace_id,
                project_id=dataset.project_id,
                dataset_id=dataset.id,
                version_id=preserved_active,
                for_update=True,
            )
            if (
                active_ver is None
                or active_ver.lifecycle_status != VersionLifecycleStatus.ACTIVE
                or not active_ver.raw_storage_key
                or not active_ver.analytical_storage_key
                or not storage.exists(active_ver.raw_storage_key)
                or not storage.exists(active_ver.analytical_storage_key)
                or storage.get_metadata(active_ver.raw_storage_key).sha256
                != active_ver.checksum_sha256
            ):
                active_valid = False
                dataset.active_version_id = None
                if (
                    active_ver is not None
                    and active_ver.lifecycle_status == VersionLifecycleStatus.ACTIVE
                ):
                    active_ver.lifecycle_status = VersionLifecycleStatus.ARCHIVED
                warnings.append(
                    "Previously active version artifacts failed revalidation upon restoration; "
                    "active pointer cleared cleanly."
                )

        dataset.status = DatasetStatus.ACTIVE
        dataset.archived_at = None
        dataset.archived_by = None
        dataset.lifecycle_revision += 1

        event = DatasetLifecycleEvent(
            id=uuid.uuid4(),
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=dataset.active_version_id,
            event_type=LifecycleEventType.DATASET_RESTORED,
            actor_id=actor.user_id,
            reason=request.reason or "Restored dataset to ACTIVE status",
            previous_state=prev_state,
            resulting_state={
                "status": DatasetStatus.ACTIVE.value,
                "active_version_id": str(dataset.active_version_id)
                if dataset.active_version_id
                else None,
            },
            metadata_json={"active_version_valid": active_valid, "warnings": warnings},
        )
        DatasetLifecycleRepository.create_event(db, event)
        db.commit()
        db.refresh(dataset)
        return {
            "dataset_id": dataset.id,
            "status": dataset.status,
            "lifecycle_revision": dataset.lifecycle_revision,
            "active_version_id": dataset.active_version_id,
            "active_version_valid": active_valid,
            "warnings": warnings,
            "event_id": event.id,
        }

    @staticmethod
    def evaluate_retention(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        dataset_id: uuid.UUID,
    ) -> dict[str, Any]:
        dataset, _ctx = _resolve_dataset_access(
            db, actor, dataset_id, ProjectPermission.MANAGE_PROJECT_SETTINGS
        )
        deps = _collect_dependencies_internal(
            db, dataset=dataset, version_id=None, hide_drafts=False
        )
        eligible = bool(settings.DATASET_ALLOW_DESTRUCTIVE_DELETE and deps["safe_to_delete"])
        if eligible:
            rec = "delete_eligible"
        elif dataset.status != DatasetStatus.ARCHIVED:
            rec = "archive"
        else:
            rec = "preserve"
        return {
            "dataset_id": dataset.id,
            "dataset_status": dataset.status,
            "destructive_delete_enabled": settings.DATASET_ALLOW_DESTRUCTIVE_DELETE,
            "eligible_for_permanent_delete": eligible,
            "recommended_action": rec,
            "blocking_reasons": deps["blocking_reasons"],
            "dependencies": deps,
        }

    @staticmethod
    def delete_dataset(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        dataset_id: uuid.UUID,
    ) -> dict[str, Any]:
        dataset, _ctx = _resolve_dataset_access(
            db,
            actor,
            dataset_id,
            ProjectPermission.MANAGE_PROJECT_SETTINGS,
            for_update=True,
        )
        if not settings.DATASET_ALLOW_DESTRUCTIVE_DELETE:
            raise ForbiddenError(
                "Destructive dataset deletion is disabled by retention policy; use dataset "
                "archival instead.",
                details={"code": "DESTRUCTIVE_DELETION_DISABLED"},
            )

        deps = _collect_dependencies_internal(
            db, dataset=dataset, version_id=None, hide_drafts=False
        )
        if not deps["safe_to_delete"]:
            # Persist blocked outcome cleanly without breaking history
            DatasetLifecycleRepository.create_event(
                db,
                DatasetLifecycleEvent(
                    id=uuid.uuid4(),
                    workspace_id=dataset.workspace_id,
                    project_id=dataset.project_id,
                    dataset_id=dataset.id,
                    version_id=dataset.active_version_id,
                    event_type=LifecycleEventType.DATASET_DELETION_BLOCKED,
                    actor_id=actor.user_id,
                    reason="Deletion blocked due to existing dependencies or audit lineage",
                    previous_state={"status": dataset.status.value},
                    resulting_state={"status": dataset.status.value},
                    metadata_json={"blocking_reasons": deps["blocking_reasons"]},
                ),
            )
            db.commit()
            raise ConflictError(
                "Dataset cannot be permanently deleted because dependent records or immutable "
                "lineage history exist.",
                details={
                    "code": "DATASET_HAS_DEPENDENCIES",
                    "blocking_reasons": deps["blocking_reasons"],
                },
            )

        return {
            "dataset_id": dataset.id,
            "deleted": False,
            "action_taken": "preserved",
            "message": "Dataset history preserved; archive instead.",
        }

    @staticmethod
    def list_lifecycle_events(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        *,
        event_type: LifecycleEventType | None = None,
        version_id: uuid.UUID | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetLifecycleEvent], int]:
        dataset, ctx = _resolve_dataset_access(
            db, actor, dataset_id, ProjectPermission.MANAGE_DATASET_VERSIONS
        )
        if ctx.effective_project_role == ProjectRole.VIEWER:
            raise ForbiddenError("Viewers cannot access dataset lifecycle audit history.")
        return DatasetLifecycleRepository.list_events(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            event_type=event_type,
            version_id=version_id,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def rebind_draft_dashboard_sources(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        request: DraftSourceRebindRequest,
    ) -> dict[str, Any]:
        """Explicitly rebind selected draft dashboard widgets cleanly via Phase 7 validation."""
        dash = DashboardRepository.get_dashboard_by_id(
            db, dashboard_id, for_update=True, include_widgets=True
        )
        if dash is None:
            raise NotFoundError("Dashboard not found.")

        ctx = resolve_project_access(
            db,
            actor,
            dash.project_id,
            expected_workspace_id=dash.workspace_id,
            permission=ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
        )
        if dash.status == DashboardStatus.ARCHIVED:
            raise ConflictError(
                "Archived dashboards cannot rebind sources.",
                details={"code": "DASHBOARD_ARCHIVED"},
            )
        if request.expected_version is not None and dash.version_number != request.expected_version:
            raise ConflictError(
                "Dashboard was modified concurrently; refresh latest version_number.",
                details={
                    "code": "OPTIMISTIC_LOCK_CONFLICT",
                    "expected_version": request.expected_version,
                    "current_version": dash.version_number,
                },
            )

        ds = DatasetRepository.get_dataset_in_project(
            db,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            dataset_id=request.dataset_id,
        )
        if ds is None:
            raise NotFoundError("Target dataset not found in dashboard project.")
        if ds.status != DatasetStatus.ACTIVE:
            raise ConflictError(
                "Cannot rebind draft dashboard widgets to an archived dataset.",
                details={"code": "ARCHIVED_DATASET_SOURCE"},
            )

        target_ver = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=ds.workspace_id,
            project_id=ds.project_id,
            dataset_id=ds.id,
            version_id=request.target_version_id,
        )
        if target_ver is None:
            raise NotFoundError("Target version not found in dataset.")
        if target_ver.processing_status != VersionProcessingStatus.COMPLETED:
            raise ConflictError(
                "Target version has not completed processing.",
                details={"code": "VERSION_NOT_ELIGIBLE"},
            )
        if target_ver.lifecycle_status == VersionLifecycleStatus.ARCHIVED:
            raise ConflictError(
                "Cannot rebind draft widgets to an archived dataset version.",
                details={"code": "VERSION_NOT_ELIGIBLE"},
            )

        target_set = set(request.widget_ids) if request.widget_ids is not None else None
        widget_updates: list[dict[str, Any]] = []
        rebound_ids: list[str] = []
        for w in dash.widgets:
            if w.dataset_id != ds.id:
                continue
            if target_set is not None and w.id not in target_set:
                continue
            allowed_cols = list((w.data_source_config or {}).get("allowed_filter_columns") or [])
            widget_updates.append(
                {
                    "widget_id": w.id,
                    "data_source": {
                        "dataset_id": str(ds.id),
                        "dataset_version_id": str(target_ver.id),
                        "cleaning_run_id": (
                            str(request.target_cleaning_run_id)
                            if request.target_cleaning_run_id
                            else None
                        ),
                        "allowed_filter_columns": allowed_cols,
                    },
                }
            )
            rebound_ids.append(str(w.id))

        if target_set is not None:
            found_wids = {w.id for w in dash.widgets}
            missing = target_set - found_wids
            if missing:
                raise NotFoundError("One or more widget_ids do not belong to this dashboard.")

        if not widget_updates:
            raise ValidationError(
                "No matching draft widgets found on this dashboard to rebind.",
                details={"code": "NO_REBIND_TARGETS"},
            )

        patch = DashboardConfigurationPatchRequest(
            widget_updates=widget_updates,
            change_summary=request.change_summary,
            expected_version=dash.version_number,
        )
        sim = validate_proposed_dashboard_configuration(
            db,
            actor,
            settings,
            storage,
            dashboard=dash,
            widgets=list(dash.widgets),
            patch=patch,
            strict_raise=True,
        )
        sim_by_id = {sw["id"]: sw for sw in sim.widgets}
        for w in dash.widgets:
            sw = sim_by_id[w.id]
            w.dataset_version_id = sw["dataset_version_id"]
            w.cleaning_run_id = sw["cleaning_run_id"]
            w.expected_source_checksum = sw["expected_source_checksum"]
            w.data_source_config = sw["data_source_config"]
            w.configuration = sw["configuration"]
            w.display_options = sw["display_options"]

        _bump_dashboard_version_atomic(db, dash, updated_by=actor.user_id)
        _create_revision_record(
            db,
            dash,
            list(dash.widgets),
            actor_id=actor.user_id,
            change_summary=request.change_summary,
        )
        DatasetLifecycleRepository.create_event(
            db,
            DatasetLifecycleEvent(
                id=uuid.uuid4(),
                workspace_id=ds.workspace_id,
                project_id=ds.project_id,
                dataset_id=ds.id,
                version_id=target_ver.id,
                event_type=LifecycleEventType.DRAFT_SOURCE_REBOUND,
                actor_id=actor.user_id,
                reason=request.change_summary,
                previous_state={"dashboard_id": str(dash.id)},
                resulting_state={
                    "dashboard_id": str(dash.id),
                    "target_version_id": str(target_ver.id),
                    "target_version_number": target_ver.version_number,
                },
                metadata_json={"rebound_widget_ids": rebound_ids},
            ),
        )
        _commit_dashboard_transaction(db)
        db.refresh(dash)
        return DashboardService._format_dashboard_detail(
            dash, list(dash.widgets), serving_snapshot="draft"
        )
