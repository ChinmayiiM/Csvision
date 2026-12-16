"""Bounded, profile-aware dataset version comparison engine."""

from __future__ import annotations

import difflib
import re
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.dataset_profile import DatasetProfile
from app.models.dataset_version import DatasetVersion
from app.models.enums import ProfileStatus, VersionProcessingStatus
from app.repositories.dataset_lifecycle_repository import DatasetLifecycleRepository
from app.repositories.dataset_repository import DatasetRepository
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.scoping_service import resolve_project_access

_RENAME_MIN_SIMILARITY = 0.72
_MAX_COLUMN_STATS_COMPARE = 50


def _normalize_col_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _safe_delta(a: Any, b: Any) -> int | float | None:
    if a is None or b is None:
        return None
    if isinstance(a, bool) or isinstance(b, bool):
        return None
    if isinstance(a, int | float) and isinstance(b, int | float):
        if isinstance(a, float) or isinstance(b, float):
            return round(float(b) - float(a), 6)
        return int(b) - int(a)
    return None


def _detect_candidate_renames(
    removed_entries: list[dict[str, Any]],
    added_entries: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Identify deterministic 1-to-1 candidate renames without claiming ambiguous matches."""
    if not removed_entries or not added_entries:
        return [], []

    rem_candidates: dict[str, list[tuple[str, float]]] = {}
    add_candidates: dict[str, list[tuple[str, float]]] = {}

    for r_col in removed_entries:
        r_name = str(r_col["name"])
        r_norm = _normalize_col_key(r_name)
        r_type = str(r_col.get("inferred_type", "TEXT"))
        r_id = bool(r_col.get("is_identifier_like", False))
        for a_col in added_entries:
            a_name = str(a_col["name"])
            if str(a_col.get("inferred_type", "TEXT")) != r_type:
                continue
            if bool(a_col.get("is_identifier_like", False)) != r_id:
                continue
            a_norm = _normalize_col_key(a_name)
            if r_norm and a_norm and r_norm == a_norm:
                score = 0.99
            else:
                score = difflib.SequenceMatcher(None, r_name.lower(), a_name.lower()).ratio()
            if score >= _RENAME_MIN_SIMILARITY:
                rem_candidates.setdefault(r_name, []).append((a_name, round(score, 3)))
                add_candidates.setdefault(a_name, []).append((r_name, round(score, 3)))

    unique_renames: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []
    for r_name, targets in rem_candidates.items():
        if len(targets) == 1:
            tgt_name, sim = targets[0]
            reverse = add_candidates.get(tgt_name, [])
            if len(reverse) == 1 and reverse[0][0] == r_name:
                unique_renames.append(
                    {
                        "from_column": r_name,
                        "to_column": tgt_name,
                        "similarity": sim,
                        "confidence": "candidate",
                        "rule": "unique_type_and_name_similarity",
                    }
                )
                continue
        ambiguous.append(
            {
                "removed_column": r_name,
                "candidate_added_columns": [t[0] for t in targets],
                "reason": "multiple_matching_columns_ambiguous",
            }
        )
    return unique_renames, ambiguous


def _compare_profiles(
    source_ver: DatasetVersion,
    target_ver: DatasetVersion,
    src_prof: DatasetProfile | None,
    tgt_prof: DatasetProfile | None,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    warnings: list[str] = []
    src_ok = src_prof is not None and src_prof.status == ProfileStatus.COMPLETED
    tgt_ok = tgt_prof is not None and tgt_prof.status == ProfileStatus.COMPLETED

    if not src_ok or not tgt_ok:
        warnings.append(
            "Completed profile missing for one or both versions; detailed numeric/quality "
            "deltas are marked unavailable."
        )

    stats_diff: dict[str, Any] = {
        "source_profile_available": src_ok,
        "target_profile_available": tgt_ok,
        "row_count": {
            "source": source_ver.row_count,
            "target": target_ver.row_count,
            "delta": _safe_delta(source_ver.row_count, target_ver.row_count),
        },
        "column_count": {
            "source": source_ver.column_count,
            "target": target_ver.column_count,
            "delta": _safe_delta(source_ver.column_count, target_ver.column_count),
        },
        "missing_cells": {
            "source": src_prof.missing_cells if src_ok and src_prof else None,
            "target": tgt_prof.missing_cells if tgt_ok and tgt_prof else None,
            "delta": _safe_delta(
                src_prof.missing_cells if src_ok and src_prof else None,
                tgt_prof.missing_cells if tgt_ok and tgt_prof else None,
            ),
        },
        "missing_percentage": {
            "source": src_prof.missing_percentage if src_ok and src_prof else None,
            "target": tgt_prof.missing_percentage if tgt_ok and tgt_prof else None,
            "delta": _safe_delta(
                src_prof.missing_percentage if src_ok and src_prof else None,
                tgt_prof.missing_percentage if tgt_ok and tgt_prof else None,
            ),
        },
        "duplicate_rows": {
            "source": src_prof.duplicate_rows if src_ok and src_prof else None,
            "target": tgt_prof.duplicate_rows if tgt_ok and tgt_prof else None,
            "delta": _safe_delta(
                src_prof.duplicate_rows if src_ok and src_prof else None,
                tgt_prof.duplicate_rows if tgt_ok and tgt_prof else None,
            ),
        },
        "distinct_rows": {
            "source": src_prof.distinct_rows if src_ok and src_prof else None,
            "target": tgt_prof.distinct_rows if tgt_ok and tgt_prof else None,
            "delta": _safe_delta(
                src_prof.distinct_rows if src_ok and src_prof else None,
                tgt_prof.distinct_rows if tgt_ok and tgt_prof else None,
            ),
        },
        "column_stat_changes": [],
    }

    if src_ok and tgt_ok and src_prof and tgt_prof:
        src_cols = {
            str(c["column_name"]): c for c in (src_prof.column_profiles or []) if "column_name" in c
        }
        tgt_cols = {
            str(c["column_name"]): c for c in (tgt_prof.column_profiles or []) if "column_name" in c
        }
        shared = sorted(set(src_cols) & set(tgt_cols))[:_MAX_COLUMN_STATS_COMPARE]
        col_changes: list[dict[str, Any]] = []
        for cname in shared:
            sc = src_cols[cname]
            tc = tgt_cols[cname]
            col_changes.append(
                {
                    "column_name": cname,
                    "distinct_count_delta": _safe_delta(
                        sc.get("distinct_count"), tc.get("distinct_count")
                    ),
                    "missing_percentage_delta": _safe_delta(
                        sc.get("missing_percentage"), tc.get("missing_percentage")
                    ),
                    "numeric_mean_delta": _safe_delta(sc.get("mean"), tc.get("mean")),
                    "numeric_min_delta": _safe_delta(sc.get("min"), tc.get("min")),
                    "numeric_max_delta": _safe_delta(sc.get("max"), tc.get("max")),
                    "outlier_count_delta": _safe_delta(
                        sc.get("outlier_count"), tc.get("outlier_count")
                    ),
                    "source_min_value": sc.get("min"),
                    "target_min_value": tc.get("min"),
                    "source_max_value": sc.get("max"),
                    "target_max_value": tc.get("max"),
                }
            )
        stats_diff["column_stat_changes"] = col_changes

        src_sev: dict[str, int] = {}
        for i in src_prof.quality_issues or []:
            sev = str(i.get("severity", "INFO"))
            src_sev[sev] = src_sev.get(sev, 0) + 1
        tgt_sev: dict[str, int] = {}
        for i in tgt_prof.quality_issues or []:
            sev = str(i.get("severity", "INFO"))
            tgt_sev[sev] = tgt_sev.get(sev, 0) + 1

        src_keys = {
            (str(i.get("issue_code", "")), str(i.get("column_name", "")))
            for i in (src_prof.quality_issues or [])
        }
        tgt_keys = {
            (str(i.get("issue_code", "")), str(i.get("column_name", "")))
            for i in (tgt_prof.quality_issues or [])
        }
        quality_diff: dict[str, Any] = {
            "available": True,
            "source_issue_count": src_prof.issue_count,
            "target_issue_count": tgt_prof.issue_count,
            "issue_count_delta": tgt_prof.issue_count - src_prof.issue_count,
            "columns_with_issues_delta": (
                tgt_prof.columns_with_issues - src_prof.columns_with_issues
            ),
            "severity_counts_source": src_sev,
            "severity_counts_target": tgt_sev,
            "newly_introduced_issues": [
                {"issue_code": k[0], "column_name": k[1] or None}
                for k in sorted(tgt_keys - src_keys)[:50]
            ],
            "resolved_issues": [
                {"issue_code": k[0], "column_name": k[1] or None}
                for k in sorted(src_keys - tgt_keys)[:50]
            ],
        }
    else:
        quality_diff = {
            "available": False,
            "source_issue_count": src_prof.issue_count if src_ok and src_prof else None,
            "target_issue_count": tgt_prof.issue_count if tgt_ok and tgt_prof else None,
            "issue_count_delta": None,
            "columns_with_issues_delta": None,
            "severity_counts_source": None,
            "severity_counts_target": None,
            "newly_introduced_issues": [],
            "resolved_issues": [],
        }

    return stats_diff, quality_diff, warnings


def compare_dataset_versions(
    db: Session,
    actor: ActorIdentity,
    settings: Settings,
    *,
    dataset_id: uuid.UUID,
    source_version_id: uuid.UUID,
    target_version_id: uuid.UUID,
) -> dict[str, Any]:
    """Compare structure, persisted statistics, quality & lineage of two versions safely."""
    dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
    if dataset is None:
        raise NotFoundError("Dataset not found.")
    resolve_project_access(
        db,
        actor,
        dataset.project_id,
        expected_workspace_id=dataset.workspace_id,
        permission=ProjectPermission.INSPECT_DATA,
    )

    if source_version_id == target_version_id:
        raise ValidationError(
            "source_version_id and target_version_id must refer to distinct versions.",
            details={"code": "INVALID_VERSION_COMPARISON"},
        )

    source_ver = DatasetRepository.get_version_in_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=source_version_id,
    )
    target_ver = DatasetRepository.get_version_in_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=target_version_id,
    )
    if source_ver is None or target_ver is None:
        raise NotFoundError(
            "One or both requested versions do not belong to this dataset.",
            details={"code": "INVALID_VERSION_COMPARISON"},
        )

    for label, v in (("source", source_ver), ("target", target_ver)):
        if v.processing_status != VersionProcessingStatus.COMPLETED:
            raise ConflictError(
                f"Cannot compare incomplete {label} version (v{v.version_number}, "
                f"status={v.processing_status.value}).",
                details={"code": "VERSION_NOT_ELIGIBLE"},
            )

    raw_src_cols = list((source_ver.schema_metadata or {}).get("columns", []))
    raw_tgt_cols = list((target_ver.schema_metadata or {}).get("columns", []))
    max_cols = settings.VERSION_COMPARE_MAX_COLUMNS
    truncated = len(raw_src_cols) > max_cols or len(raw_tgt_cols) > max_cols
    src_cols = raw_src_cols[:max_cols]
    tgt_cols = raw_tgt_cols[:max_cols]

    src_map = {str(c["name"]): (idx, c) for idx, c in enumerate(src_cols) if "name" in c}
    tgt_map = {str(c["name"]): (idx, c) for idx, c in enumerate(tgt_cols) if "name" in c}

    added_names = [n for n in tgt_map if n not in src_map]
    removed_names = [n for n in src_map if n not in tgt_map]
    shared_names = [n for n in src_map if n in tgt_map]

    type_changes: list[dict[str, Any]] = []
    semantic_changes: list[dict[str, Any]] = []
    nullability_changes: list[dict[str, Any]] = []
    ordering_changes: list[dict[str, Any]] = []

    for col in shared_names:
        s_idx, s_meta = src_map[col]
        t_idx, t_meta = tgt_map[col]
        s_type = str(s_meta.get("inferred_type", "TEXT"))
        t_type = str(t_meta.get("inferred_type", "TEXT"))
        if s_type != t_type:
            type_changes.append({"column": col, "from_type": s_type, "to_type": t_type})
        s_id = bool(s_meta.get("is_identifier_like", False))
        t_id = bool(t_meta.get("is_identifier_like", False))
        if s_id != t_id:
            semantic_changes.append(
                {
                    "column": col,
                    "from_identifier_like": s_id,
                    "to_identifier_like": t_id,
                }
            )
        s_null = bool(s_meta.get("nullable", True))
        t_null = bool(t_meta.get("nullable", True))
        if s_null != t_null:
            nullability_changes.append(
                {"column": col, "from_nullable": s_null, "to_nullable": t_null}
            )
        if s_idx != t_idx:
            ordering_changes.append({"column": col, "source_index": s_idx, "target_index": t_idx})

    possible_renames, ambiguous_renames = _detect_candidate_renames(
        [src_map[n][1] for n in removed_names],
        [tgt_map[n][1] for n in added_names],
    )

    profiles = DatasetLifecycleRepository.list_profiles_for_versions(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        version_ids=[source_ver.id, target_ver.id],
    )
    src_prof = profiles.get(source_ver.id)
    tgt_prof = profiles.get(target_ver.id)

    stats_diff, quality_diff, warnings = _compare_profiles(
        source_ver, target_ver, src_prof, tgt_prof
    )
    if truncated:
        warnings.append(
            f"Column comparison capped at {max_cols} columns to preserve bounded response size."
        )

    runs_src = DatasetLifecycleRepository.list_cleaning_runs_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=source_ver.id,
    )
    runs_tgt = DatasetLifecycleRepository.list_cleaning_runs_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=target_ver.id,
    )
    ana_src = DatasetLifecycleRepository.list_analyses_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=source_ver.id,
    )
    ana_tgt = DatasetLifecycleRepository.list_analyses_for_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=target_ver.id,
    )

    return {
        "dataset_id": dataset.id,
        "source_version": {
            "id": source_ver.id,
            "version_number": source_ver.version_number,
            "original_filename": source_ver.original_filename,
            "processing_status": source_ver.processing_status.value,
            "lifecycle_status": source_ver.lifecycle_status,
            "row_count": source_ver.row_count,
            "column_count": source_ver.column_count,
            "checksum_sha256": source_ver.checksum_sha256,
            "profile_id": src_prof.id if src_prof else None,
            "created_at": source_ver.created_at,
        },
        "target_version": {
            "id": target_ver.id,
            "version_number": target_ver.version_number,
            "original_filename": target_ver.original_filename,
            "processing_status": target_ver.processing_status.value,
            "lifecycle_status": target_ver.lifecycle_status,
            "row_count": target_ver.row_count,
            "column_count": target_ver.column_count,
            "checksum_sha256": target_ver.checksum_sha256,
            "profile_id": tgt_prof.id if tgt_prof else None,
            "created_at": target_ver.created_at,
        },
        "structural_diff": {
            "added_columns": added_names,
            "removed_columns": removed_names,
            "unchanged_columns": [
                c
                for c in shared_names
                if c not in {tc["column"] for tc in type_changes}
                and c not in {sc["column"] for sc in semantic_changes}
            ],
            "type_changes": type_changes,
            "semantic_changes": semantic_changes,
            "nullability_changes": nullability_changes,
            "ordering_changes": ordering_changes,
            "possible_renames": possible_renames,
            "ambiguous_rename_candidates": ambiguous_renames,
        },
        "statistics_diff": stats_diff,
        "quality_diff": quality_diff,
        "lineage_diff": {
            "checksum_changed": source_ver.checksum_sha256 != target_ver.checksum_sha256,
            "file_size_delta_bytes": target_ver.file_size - source_ver.file_size,
            "encoding_changed": source_ver.detected_encoding != target_ver.detected_encoding,
            "delimiter_changed": source_ver.detected_delimiter != target_ver.detected_delimiter,
            "source_cleaning_runs_count": len(runs_src),
            "target_cleaning_runs_count": len(runs_tgt),
            "source_analyses_count": len(ana_src),
            "target_analyses_count": len(ana_tgt),
        },
        "bounded": {
            "max_columns_compared": max_cols,
            "max_column_stats_compared": _MAX_COLUMN_STATS_COMPARE,
            "truncated": truncated,
        },
        "warnings": warnings,
    }
