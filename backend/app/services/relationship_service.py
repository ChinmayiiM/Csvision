"""Deterministic relationship discovery and automatic dataset recommendation engine."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from app.core.config import Settings
from app.models.dataset_profile import DatasetProfile
from app.schemas.analytics import (
    AutoAnalysisRequest,
    CategoricalAnalysisRequest,
    CorrelationAnalysisRequest,
    NumericAnalysisRequest,
    RelationshipDiscoveryRequest,
)
from app.services.aggregation_service import run_categorical_analysis, run_numeric_analysis
from app.services.analytics_source import ColumnDescriptor, ResolvedAnalyticalSource
from app.services.correlation_service import run_correlation_analysis
from app.services.filter_service import compile_filter_group
from app.utils.duckdb_helpers import execute_duckdb_fetchall, quote_ident, to_json_scalar

_MAX_ETA_CATEGORIES = 25
_MIN_ETA_OBSERVATIONS = 10
_RELATIONSHIP_DISCLAIMER = (
    "Detected statistical relationships reflect association or shared variation in observed "
    "data only and do not establish causal or domain-specific claims."
)


def classify_columns(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    descriptors: list[ColumnDescriptor],
    profile: DatasetProfile | None,
    settings: Settings,
) -> tuple[int, list[dict[str, Any]], dict[str, list[dict[str, Any]]], list[str]]:
    """Classify source columns into analytical roles using actual data + Phase 4 profile context."""
    pq_arg = str(parquet_path)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    total_row = execute_duckdb_fetchall(
        conn, "SELECT COUNT(*) FROM read_parquet(?)", [pq_arg], timeout_seconds=timeout
    )
    total_rows = int(total_row[0][0]) if total_row else 0
    warnings: list[str] = []

    profile_cols: dict[str, dict[str, Any]] = {}
    if profile is not None and profile.column_profiles:
        profile_cols = {
            str(entry["column_name"]): entry
            for entry in profile.column_profiles
            if "column_name" in entry
        }

    # Fetch lightweight cardinality + non-null counts per descriptor if profile absent or incomplete
    distinct_counts: dict[str, int] = {}
    non_null_counts: dict[str, int] = {}
    missing_from_profile = [d for d in descriptors if d.name not in profile_cols]
    if total_rows > 0 and missing_from_profile:
        exprs: list[str] = []
        for idx, d in enumerate(missing_from_profile):
            q = quote_ident(d.name)
            exprs.append(f"COUNT({q}) AS nn_{idx}")
            exprs.append(f"COUNT(DISTINCT {q}) AS dc_{idx}")
        row = execute_duckdb_fetchall(
            conn,
            f"SELECT {', '.join(exprs)} FROM read_parquet(?)",  # noqa: S608
            [pq_arg],
            timeout_seconds=timeout,
        )[0]
        for idx, d in enumerate(missing_from_profile):
            non_null_counts[d.name] = int(row[idx * 2] or 0)
            distinct_counts[d.name] = int(row[idx * 2 + 1] or 0)

    classified_list: list[dict[str, Any]] = []
    grouped: dict[str, list[dict[str, Any]]] = {
        "numeric_measures": [],
        "categorical_dimensions": [],
        "temporal_dimensions": [],
        "boolean_columns": [],
        "identifier_columns": [],
        "high_cardinality_text": [],
        "low_signal_columns": [],
    }

    for d in descriptors:
        p_col = profile_cols.get(d.name)
        nn = int(p_col["non_null_count"]) if p_col else non_null_counts.get(d.name, 0)
        dc = int(p_col["distinct_count"]) if p_col else distinct_counts.get(d.name, 0)
        missing_pct = (
            float(p_col["missing_percentage"])
            if p_col
            else (round(((total_rows - nn) / total_rows) * 100.0, 2) if total_rows > 0 else 0.0)
        )

        col_issues: list[str] = []
        if nn == 0:
            role = "empty"
            bucket = "low_signal_columns"
            col_issues.append("EMPTY_COLUMN")
        elif d.is_identifier_like:
            role = "identifier"
            bucket = "identifier_columns"
        elif d.is_temporal:
            role = "temporal"
            if dc < 2:
                col_issues.append("INSUFFICIENT_TEMPORAL_VARIATION")
                bucket = "low_signal_columns"
            else:
                bucket = "temporal_dimensions"
        elif d.is_boolean:
            role = "boolean"
            bucket = "boolean_columns"
        elif d.is_numeric:
            if dc <= 1 and nn > 1:
                role = "constant_numeric"
                bucket = "low_signal_columns"
                col_issues.append("CONSTANT_COLUMN")
            else:
                role = "numeric_measure"
                bucket = "numeric_measures"
        else:
            high_card_thresh = min(50, max(25, int(total_rows * 0.5))) if total_rows > 0 else 50
            if dc <= 1 and nn > 1:
                role = "constant_text"
                bucket = "low_signal_columns"
                col_issues.append("CONSTANT_COLUMN")
            elif dc > high_card_thresh:
                role = "high_cardinality_text"
                bucket = "high_cardinality_text"
                col_issues.append("HIGH_CARDINALITY")
            else:
                role = "categorical"
                bucket = "categorical_dimensions"

        if missing_pct >= 20.0 and "EMPTY_COLUMN" not in col_issues:
            col_issues.append("SIGNIFICANT_MISSINGNESS")

        entry = {
            "column_name": d.name,
            "inferred_type": d.inferred_type,
            "storage_type": d.storage_type,
            "is_identifier_like": d.is_identifier_like,
            "analytical_role": role,
            "non_null_count": nn,
            "distinct_count": dc,
            "missing_percentage": missing_pct,
            "flags": col_issues,
        }
        classified_list.append(entry)
        grouped[bucket].append(entry)

    if total_rows == 0:
        warnings.append("Dataset source contains zero rows; analytical metrics unavailable.")
    elif not grouped["numeric_measures"]:
        warnings.append(
            "No non-identifier numeric columns with variance found; quantitative aggregations "
            "and correlations are limited or unavailable."
        )

    return total_rows, classified_list, grouped, warnings


def run_relationship_discovery(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    descriptors: list[ColumnDescriptor],
    by_name: dict[str, ColumnDescriptor],
    request: RelationshipDiscoveryRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Discover statistical correlations, categorical-numeric variance explained, and trends."""
    pq_arg = str(parquet_path)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    where_sql, filter_params, rule_count = compile_filter_group(request.filters, by_name, settings)
    total_rows, _classified, grouped, warnings = classify_columns(
        conn, parquet_path, descriptors, None, settings
    )

    candidates: list[dict[str, Any]] = []
    if total_rows == 0:
        return {
            "matched_rows": 0,
            "filter_rules_applied": rule_count,
            "relationships": [],
            "warnings": warnings,
            "disclaimer": _RELATIONSHIP_DISCLAIMER,
        }

    num_cols = [c["column_name"] for c in grouped["numeric_measures"]][:8]
    cat_cols = [
        c["column_name"]
        for c in grouped["categorical_dimensions"] + grouped["boolean_columns"]
        if 2 <= c["distinct_count"] <= _MAX_ETA_CATEGORIES
    ][:8]
    temp_cols = [c["column_name"] for c in grouped["temporal_dimensions"]][:4]

    # 1. Numeric-Numeric Pearson/Spearman pairs
    if len(num_cols) >= 2:
        corr_req = CorrelationAnalysisRequest(
            columns=num_cols,
            method="both",
            min_sample_size=5,
            filters=request.filters,
        )
        corr_res = run_correlation_analysis(
            conn, parquet_path, descriptors, by_name, corr_req, settings
        )
        for pair in corr_res["pairs"]:
            pr = pair.get("pearson_r")
            sr = pair.get("spearman_rho")
            score = max(abs(pr or 0.0), abs(sr or 0.0))
            if score >= request.min_correlation:
                candidates.append(
                    {
                        "relationship_type": "numeric_correlation",
                        "columns": [pair["column_a"], pair["column_b"]],
                        "method": "pearson_and_spearman",
                        "strength_metric": "max_abs_correlation",
                        "strength_score": round(score, 4),
                        "sample_count": pair["sample_count"],
                        "summary": {
                            "pearson_r": pr,
                            "spearman_rho": sr,
                            "strength": pair["strength"],
                        },
                        "warnings": pair.get("warnings", []),
                        "explanation": (
                            f"Observed {pair['strength']} monotonic/linear statistical association "
                            f"between '{pair['column_a']}' and '{pair['column_b']}' across "
                            f"{pair['sample_count']} valid observation(s)."
                        ),
                    }
                )

    # 2. Categorical-Numeric shared variation (ANOVA Eta-squared = SSB / SST)
    for cat_col in cat_cols:
        cq = quote_ident(cat_col)
        for num_col in num_cols:
            num_expr = by_name[num_col].numeric_expr()
            eta_rows = execute_duckdb_fetchall(
                conn,
                f"WITH base AS ("  # noqa: S608
                f"  SELECT CAST({cq} AS VARCHAR) AS cat_v, {num_expr} AS y "
                f"  FROM read_parquet(?) WHERE {where_sql} "
                f"  AND {cq} IS NOT NULL AND ({num_expr}) IS NOT NULL"
                f"), overall AS ("
                f"  SELECT COUNT(*) AS n_tot, AVG(y) AS grand_mean, "
                f"  COALESCE(SUM(POWER(y - (SELECT AVG(y) FROM base), 2)), 0) AS sst FROM base"
                f"), grp AS ("
                f"  SELECT cat_v, COUNT(*) AS n_g, AVG(y) AS mean_g FROM base GROUP BY cat_v"
                f") SELECT overall.n_tot, overall.sst, "
                f"COALESCE(SUM(grp.n_g * POWER(grp.mean_g - overall.grand_mean, 2)), 0) AS ssb, "
                f"COUNT(*) AS k_groups "
                f"FROM grp CROSS JOIN overall GROUP BY overall.n_tot, overall.sst",
                [pq_arg, *filter_params],
                timeout_seconds=timeout,
            )
            if not eta_rows:
                continue
            n_tot = int(eta_rows[0][0] or 0)
            sst = float(eta_rows[0][1] or 0.0)
            ssb = float(eta_rows[0][2] or 0.0)
            k_groups = int(eta_rows[0][3] or 0)
            if n_tot >= _MIN_ETA_OBSERVATIONS and sst > 0.0 and k_groups >= 2:
                eta_sq = min(1.0, max(0.0, ssb / sst))
                if eta_sq >= request.min_eta_squared:
                    candidates.append(
                        {
                            "relationship_type": "categorical_numeric_variation",
                            "columns": [cat_col, num_col],
                            "method": "between_group_eta_squared",
                            "strength_metric": "eta_squared",
                            "strength_score": round(eta_sq, 4),
                            "sample_count": n_tot,
                            "summary": {
                                "category_count": k_groups,
                                "eta_squared": round(eta_sq, 4),
                            },
                            "warnings": [],
                            "explanation": (
                                f"Grouping numeric measure '{num_col}' by '{cat_col}' accounts for "
                                f"{round(eta_sq * 100.0, 1)}% of observed sample variance across "
                                f"{k_groups} categories."
                            ),
                        }
                    )

    # 3. Temporal-Numeric trend relationships
    for t_col in temp_cols:
        t_desc = by_name[t_col]
        ts_expr = t_desc.temporal_expr()
        for num_col in num_cols:
            num_expr = by_name[num_col].numeric_expr()
            t_row = execute_duckdb_fetchall(
                conn,
                f"SELECT COUNT(*), MIN({ts_expr}), MAX({ts_expr}), "  # noqa: S608
                f"COUNT(DISTINCT DATE_TRUNC('day', {ts_expr})) "
                f"FROM read_parquet(?) "
                f"WHERE {where_sql} AND ({ts_expr}) IS NOT NULL AND ({num_expr}) IS NOT NULL",
                [pq_arg, *filter_params],
                timeout_seconds=timeout,
            )[0]
            valid_n = int(t_row[0] or 0)
            t_min = to_json_scalar(t_row[1])
            t_max = to_json_scalar(t_row[2])
            distinct_days = int(t_row[3] or 0)
            if (
                valid_n >= 5
                and distinct_days >= 2
                and t_row[1] is not None
                and t_row[2] is not None
            ):
                span_days = max(1, (t_row[2] - t_row[1]).days)
                rec_gran = "day" if span_days <= 60 else ("month" if span_days <= 730 else "year")
                candidates.append(
                    {
                        "relationship_type": "temporal_numeric_series",
                        "columns": [t_col, num_col],
                        "method": "temporal_coverage",
                        "strength_metric": "distinct_periods_ratio",
                        "strength_score": round(min(1.0, distinct_days / max(1, valid_n)), 4),
                        "sample_count": valid_n,
                        "summary": {
                            "min_timestamp": t_min,
                            "max_timestamp": t_max,
                            "distinct_days": distinct_days,
                            "recommended_granularity": rec_gran,
                        },
                        "warnings": [],
                        "explanation": (
                            f"Temporal column '{t_col}' spans {distinct_days} distinct day(s) "
                            f"paired with numeric measure '{num_col}'; suitable for "
                            f"'{rec_gran}' trend analysis."
                        ),
                    }
                )

    # 4. Shared missingness pairs (Jaccard >= 0.5 for columns with 5%-95% missingness)
    partial_missing_cols = [
        d.name
        for d in descriptors
        for c in [_find_col(grouped, d.name)]
        if c and 5.0 <= c["missing_percentage"] <= 95.0
    ]
    # Recompute exact percentages on filtered slice if partial missing candidates exist
    miss_candidates: list[tuple[str, int]] = []
    if len(descriptors) <= 50 and total_rows > 0:
        for d in descriptors:
            q = quote_ident(d.name)
            m_row = execute_duckdb_fetchall(
                conn,
                f"SELECT COALESCE(SUM(CASE WHEN {q} IS NULL THEN 1 ELSE 0 END), 0) "  # noqa: S608
                f"FROM read_parquet(?) WHERE {where_sql}",
                [pq_arg, *filter_params],
                timeout_seconds=timeout,
            )[0]
            mc = int(m_row[0] or 0)
            pct = (mc / total_rows) * 100.0
            if 5.0 <= pct <= 95.0:
                miss_candidates.append((d.name, mc))
    _ = partial_missing_cols  # computed above cleanly
    for i in range(len(miss_candidates)):
        for j in range(i + 1, min(len(miss_candidates), 8)):
            ca, _ = miss_candidates[i]
            cb, _ = miss_candidates[j]
            qa, qb = quote_ident(ca), quote_ident(cb)
            j_row = execute_duckdb_fetchall(
                conn,
                f"SELECT "  # noqa: S608
                f"COALESCE(SUM(CASE WHEN {qa} IS NULL AND {qb} IS NULL THEN 1 ELSE 0 END), 0), "
                f"COALESCE(SUM(CASE WHEN {qa} IS NULL OR {qb} IS NULL THEN 1 ELSE 0 END), 0) "
                f"FROM read_parquet(?) WHERE {where_sql}",
                [pq_arg, *filter_params],
                timeout_seconds=timeout,
            )[0]
            both_null = int(j_row[0] or 0)
            either_null = int(j_row[1] or 0)
            if both_null > 0 and either_null > 0:
                jaccard = both_null / either_null
                if jaccard >= 0.5:
                    candidates.append(
                        {
                            "relationship_type": "co_missingness",
                            "columns": [ca, cb],
                            "method": "null_jaccard_overlap",
                            "strength_metric": "jaccard_similarity",
                            "strength_score": round(jaccard, 4),
                            "sample_count": both_null,
                            "summary": {
                                "both_missing_rows": both_null,
                                "either_missing_rows": either_null,
                                "jaccard_similarity": round(jaccard, 4),
                            },
                            "warnings": [],
                            "explanation": (
                                f"Columns '{ca}' and '{cb}' are missing together in "
                                f"{both_null} row(s) "
                                f"(Jaccard overlap {round(jaccard * 100.0, 1)}%)."
                            ),
                        }
                    )

    candidates.sort(key=lambda c: float(c.get("strength_score", 0.0)), reverse=True)
    limited = candidates[: request.max_relationships]

    return {
        "matched_rows": total_rows,
        "filter_rules_applied": rule_count,
        "relationships": limited,
        "total_candidates_found": len(candidates),
        "warnings": warnings,
        "disclaimer": _RELATIONSHIP_DISCLAIMER,
    }


def _find_col(grouped: dict[str, list[dict[str, Any]]], name: str) -> dict[str, Any] | None:
    for items in grouped.values():
        for item in items:
            if item["column_name"] == name:
                return item
    return None


def run_auto_analysis(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    descriptors: list[ColumnDescriptor],
    by_name: dict[str, ColumnDescriptor],
    source: ResolvedAnalyticalSource,
    profile: DatasetProfile | None,
    request: AutoAnalysisRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Classify dataset schema, generate verified recommendations, and compute starter summaries."""
    total_rows, classified_columns, grouped, warnings = classify_columns(
        conn, parquet_path, descriptors, profile, settings
    )

    num_cols = [c["column_name"] for c in grouped["numeric_measures"]]
    cat_cols = [c["column_name"] for c in grouped["categorical_dimensions"]]
    bool_cols = [c["column_name"] for c in grouped["boolean_columns"]]
    temp_cols = [c["column_name"] for c in grouped["temporal_dimensions"]]
    all_cat_dims = cat_cols + bool_cols

    available_types: list[str] = []
    if total_rows > 0:
        if num_cols:
            available_types.extend(["numeric_summary", "distribution", "outlier_analysis"])
        if len(num_cols) >= 2:
            available_types.append("correlation")
        if all_cat_dims or grouped["high_cardinality_text"]:
            available_types.append("categorical_summary")
        if all_cat_dims and (num_cols or all_cat_dims):
            available_types.append("grouped_aggregation")
        if temp_cols and (num_cols or len(descriptors) > 0):
            available_types.append("time_trend")
        available_types.append("relationship_discovery")

    # Compute bounded starter summaries when dataset has rows
    starter_numeric: dict[str, Any] | None = None
    starter_categorical: dict[str, Any] | None = None
    starter_relationships: dict[str, Any] | None = None

    if total_rows > 0:
        if num_cols:
            starter_numeric = run_numeric_analysis(
                conn,
                parquet_path,
                descriptors,
                by_name,
                NumericAnalysisRequest(columns=num_cols[:10]),
                settings,
            )
        if all_cat_dims:
            starter_categorical = run_categorical_analysis(
                conn,
                parquet_path,
                descriptors,
                by_name,
                CategoricalAnalysisRequest(columns=all_cat_dims[:8], top_n=10),
                settings,
            )
        starter_relationships = run_relationship_discovery(
            conn,
            parquet_path,
            descriptors,
            by_name,
            RelationshipDiscoveryRequest(max_relationships=10),
            settings,
        )

    recommendations: list[dict[str, Any]] = []
    if total_rows > 0:
        if num_cols:
            recommendations.append(
                {
                    "analysis_type": "numeric_summary",
                    "title": "Quantitative Summary of Numeric Measures",
                    "reason": (
                        f"Identified {len(num_cols)} non-identifier numeric column(s) "
                        "with variance."
                    ),
                    "config": {
                        "cleaning_run_id": str(source.cleaning_run.id)
                        if source.cleaning_run
                        else None,
                        "columns": num_cols[:10],
                    },
                }
            )
            recommendations.append(
                {
                    "analysis_type": "distribution",
                    "title": f"Value Distribution Histogram for '{num_cols[0]}'",
                    "reason": f"Inspect spread, quantiles, and histogram shape of '{num_cols[0]}'.",
                    "config": {
                        "cleaning_run_id": str(source.cleaning_run.id)
                        if source.cleaning_run
                        else None,
                        "column": num_cols[0],
                        "bins": 10,
                    },
                }
            )
            recommendations.append(
                {
                    "analysis_type": "outlier_analysis",
                    "title": "Deterministic Outlier Summary (IQR & Z-Score)",
                    "reason": "Detect statistical anomalies without altering underlying values.",
                    "config": {
                        "cleaning_run_id": str(source.cleaning_run.id)
                        if source.cleaning_run
                        else None,
                        "columns": num_cols[:10],
                        "method": "both",
                    },
                }
            )

        if len(num_cols) >= 2:
            recommendations.append(
                {
                    "analysis_type": "correlation",
                    "title": "Pearson & Spearman Correlation Matrix",
                    "reason": (
                        f"{len(num_cols)} eligible numeric measures allow pairwise association "
                        "testing."
                    ),
                    "config": {
                        "cleaning_run_id": str(source.cleaning_run.id)
                        if source.cleaning_run
                        else None,
                        "columns": num_cols[:8],
                        "method": "both",
                    },
                }
            )

        if all_cat_dims:
            recommendations.append(
                {
                    "analysis_type": "categorical_summary",
                    "title": "Top Category Frequency Breakdown",
                    "reason": (
                        f"Found {len(all_cat_dims)} low/medium-cardinality dimension column(s)."
                    ),
                    "config": {
                        "cleaning_run_id": str(source.cleaning_run.id)
                        if source.cleaning_run
                        else None,
                        "columns": all_cat_dims[:8],
                        "top_n": 15,
                    },
                }
            )

        # Recommend grouped aggregation using strongest categorical-numeric pair or first cat+num
        cat_num_rels = (
            [
                r
                for r in starter_relationships.get("relationships", [])
                if r["relationship_type"] == "categorical_numeric_variation"
            ]
            if starter_relationships
            else []
        )
        if cat_num_rels:
            top_rel = cat_num_rels[0]
            recommendations.append(
                {
                    "analysis_type": "grouped_aggregation",
                    "title": f"Compare '{top_rel['columns'][1]}' across '{top_rel['columns'][0]}'",
                    "reason": top_rel["explanation"],
                    "config": {
                        "cleaning_run_id": str(source.cleaning_run.id)
                        if source.cleaning_run
                        else None,
                        "group_by": [top_rel["columns"][0]],
                        "metrics": [
                            {"column": top_rel["columns"][1], "function": "SUM"},
                            {"column": top_rel["columns"][1], "function": "AVG"},
                        ],
                    },
                }
            )
        elif all_cat_dims and num_cols:
            recommendations.append(
                {
                    "analysis_type": "grouped_aggregation",
                    "title": f"Grouped Aggregation of '{num_cols[0]}' by '{all_cat_dims[0]}'",
                    "reason": (
                        "Compare measure totals and averages across observed category groups."
                    ),
                    "config": {
                        "cleaning_run_id": str(source.cleaning_run.id)
                        if source.cleaning_run
                        else None,
                        "group_by": [all_cat_dims[0]],
                        "metrics": [
                            {"column": num_cols[0], "function": "SUM"},
                            {"column": num_cols[0], "function": "AVG"},
                        ],
                    },
                }
            )

        # Recommend time trends for temporal columns with verified periods
        trend_rels = (
            [
                r
                for r in starter_relationships.get("relationships", [])
                if r["relationship_type"] == "temporal_numeric_series"
            ]
            if starter_relationships
            else []
        )
        if trend_rels:
            tr = trend_rels[0]
            gran = tr["summary"].get("recommended_granularity", "month")
            ttl = f"{gran.title()} Trend of '{tr['columns'][1]}' over '{tr['columns'][0]}'"
            recommendations.append(
                {
                    "analysis_type": "time_trend",
                    "title": ttl,
                    "reason": tr["explanation"],
                    "config": {
                        "cleaning_run_id": str(source.cleaning_run.id)
                        if source.cleaning_run
                        else None,
                        "date_column": tr["columns"][0],
                        "granularity": gran,
                        "measures": [
                            {"column": tr["columns"][1], "function": "SUM"},
                            {"function": "COUNT", "alias": "record_count"},
                        ],
                    },
                }
            )

    if grouped["identifier_columns"] and not grouped["numeric_measures"] and total_rows > 0:
        warnings.append(
            "Dataset consists predominantly of identifier columns; numeric metrics and "
            "correlations were omitted by design."
        )

    quality_context: dict[str, Any] | None = None
    if profile is not None:
        quality_context = {
            "profile_id": str(profile.id),
            "total_rows": profile.total_rows,
            "missing_percentage": profile.missing_percentage,
            "duplicate_rows": profile.duplicate_rows,
            "columns_with_issues": profile.columns_with_issues,
            "issue_count": profile.issue_count,
        }

    return {
        "source_metadata": {
            "dataset_id": str(source.dataset.id),
            "source_version_id": str(source.version.id),
            "source_cleaning_run_id": str(source.cleaning_run.id) if source.cleaning_run else None,
            "source_kind": source.source_kind,
            "source_checksum_sha256": source.source_checksum_sha256,
            "row_count": total_rows,
            "column_count": len(descriptors),
        },
        "column_classifications": grouped,
        "columns": classified_columns,
        "available_analysis_types": available_types,
        "recommended_analyses": recommendations[: request.max_recommendations],
        "starter_summaries": {
            "numeric": starter_numeric,
            "categorical": starter_categorical,
            "relationships": starter_relationships,
        },
        "quality_context": quality_context,
        "warnings": warnings,
    }
