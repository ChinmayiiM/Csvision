"""Analytical report builder delegating strictly to Phase 4, 5, and 8 services."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, ValidationError
from app.models.enums import ProfileStatus
from app.repositories.profiling_repository import ProfilingRepository
from app.schemas.analytics import (
    AutoAnalysisRequest,
    CategoricalAnalysisRequest,
    CorrelationAnalysisRequest,
    DistributionAnalysisRequest,
    FilterGroup,
    GroupedAggregationRequest,
    NumericAnalysisRequest,
    OutlierAnalysisRequest,
    RelationshipDiscoveryRequest,
    TrendAnalysisRequest,
    TrendMeasureSpec,
)
from app.schemas.export_report import AnalyticalReportSpec
from app.services.aggregation_service import (
    run_categorical_analysis,
    run_grouped_aggregation,
    run_numeric_analysis,
)
from app.services.analytics_source import ResolvedAnalyticalSource, inspect_parquet_descriptors
from app.services.anomaly_service import run_outlier_analysis
from app.services.correlation_service import run_correlation_analysis
from app.services.dataset_comparison_service import compare_dataset_versions
from app.services.distribution_service import run_distribution_analysis
from app.services.export_chart_renderer import render_widget_chart_png
from app.services.permission_service import ActorIdentity
from app.services.relationship_service import run_auto_analysis, run_relationship_discovery
from app.services.trend_service import run_trend_analysis
from app.storage.base import StorageBackend
from app.utils.duckdb_helpers import duckdb_connection, materialized_storage_file


def _trend_measures_from_spec(spec: AnalyticalReportSpec) -> list[TrendMeasureSpec]:
    allowed = {"COUNT", "COUNT_DISTINCT", "SUM", "AVG", "MIN", "MAX", "MEDIAN"}
    measures: list[TrendMeasureSpec] = []
    for m in spec.metrics or []:
        fn = m.function.value
        if fn not in allowed:
            raise ValidationError(
                f"Trend reports do not support aggregation '{fn}'.",
                details={"code": "INVALID_EXPORT_CONFIGURATION"},
            )
        measures.append(
            TrendMeasureSpec(column=m.column, function=fn, alias=m.alias)  # type: ignore[arg-type]
        )
    return measures


def build_analytical_report_sections(
    db: Session,
    actor: ActorIdentity,
    settings: Settings,
    storage: StorageBackend,
    *,
    source: ResolvedAnalyticalSource,
    spec: AnalyticalReportSpec,
    filters: FilterGroup | None,
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    """Execute Phase 4/5/8 calculation path and format deterministic report sections."""
    rt = spec.report_type
    sections: list[dict[str, Any]] = []
    warnings: list[str] = []

    if rt == "quality":
        profile = ProfilingRepository.get_profile_by_version(
            db,
            workspace_id=source.workspace_id,
            project_id=source.project_id,
            dataset_id=source.dataset.id,
            version_id=source.version.id,
        )
        if profile is None or profile.status != ProfileStatus.COMPLETED:
            raise ConflictError(
                "No completed data quality profile is available for this dataset version.",
                details={"code": "EXPORT_SOURCE_UNAVAILABLE"},
            )
        issues = list(profile.quality_issues or [])
        sections.append(
            {
                "title": "Quality Summary",
                "key_values": [
                    ("Dataset ID", str(source.dataset.id)),
                    ("Version Number", source.version.version_number),
                    ("Profile ID", str(profile.id)),
                    ("Total Rows", profile.total_rows),
                    ("Total Columns", profile.total_columns),
                    ("Missing Cells", profile.missing_cells),
                    ("Missing Percentage", profile.missing_percentage),
                    ("Duplicate Rows", profile.duplicate_rows),
                    ("Columns With Issues", profile.columns_with_issues),
                    ("Total Quality Issues", profile.issue_count),
                ],
            }
        )
        sections.append(
            {
                "title": "Detected Quality Issues",
                "headers": [
                    "Issue Code",
                    "Category",
                    "Severity",
                    "Column",
                    "Affected Rows",
                    "Affected %",
                    "Description",
                ],
                "rows": [
                    [
                        i.get("issue_code"),
                        i.get("category"),
                        i.get("severity"),
                        i.get("column_name"),
                        i.get("affected_row_count"),
                        i.get("affected_percentage"),
                        i.get("description"),
                    ]
                    for i in issues
                ],
            }
        )
        raw = {
            "profile_id": str(profile.id),
            "issue_count": profile.issue_count,
            "missing_percentage": profile.missing_percentage,
            "issues": issues,
        }
        return raw, sections, max(1, len(issues))

    if rt == "version_comparison":
        assert spec.target_version_id is not None
        cmp_res = compare_dataset_versions(
            db,
            actor,
            settings,
            dataset_id=source.dataset.id,
            source_version_id=source.version.id,
            target_version_id=spec.target_version_id,
        )
        struct = cmp_res["structural_diff"]
        stats = cmp_res["statistics_diff"]
        qdiff = cmp_res["quality_diff"]
        warnings.extend(cmp_res.get("warnings") or [])
        sections.append(
            {
                "title": "Version Comparison Summary",
                "key_values": [
                    ("Dataset ID", str(source.dataset.id)),
                    ("Source Version", cmp_res["source_version"]["version_number"]),
                    ("Target Version", cmp_res["target_version"]["version_number"]),
                    ("Row Count Delta", stats["row_count"]["delta"]),
                    ("Column Count Delta", stats["column_count"]["delta"]),
                    ("Missing % Delta", stats["missing_percentage"]["delta"]),
                    ("Added Columns", ", ".join(struct["added_columns"]) or "None"),
                    ("Removed Columns", ", ".join(struct["removed_columns"]) or "None"),
                    ("Quality Available", qdiff["available"]),
                ],
                "warnings": warnings,
            }
        )
        if struct["type_changes"]:
            sections.append(
                {
                    "title": "Type Changes",
                    "headers": ["Column", "From Type", "To Type"],
                    "rows": [
                        [t["column"], t["from_type"], t["to_type"]] for t in struct["type_changes"]
                    ],
                }
            )
        if stats.get("column_stat_changes"):
            sections.append(
                {
                    "title": "Column Statistical Deltas",
                    "headers": [
                        "Column",
                        "Distinct Delta",
                        "Missing % Delta",
                        "Mean Delta",
                        "Min Delta",
                        "Max Delta",
                    ],
                    "rows": [
                        [
                            c["column_name"],
                            c["distinct_count_delta"],
                            c["missing_percentage_delta"],
                            c["numeric_mean_delta"],
                            c["numeric_min_delta"],
                            c["numeric_max_delta"],
                        ]
                        for c in stats["column_stat_changes"]
                    ],
                }
            )
        return cmp_res, sections, max(1, len(stats.get("column_stat_changes") or []))

    # Phase 5 DuckDB-backed analytical calculations (exact shared runner calls)
    cleaning_run_id: uuid.UUID | None = source.cleaning_run.id if source.cleaning_run else None
    with (
        materialized_storage_file(
            storage, source.storage_key, settings.CSV_TEMP_DIR
        ) as parquet_path,
        duckdb_connection(settings.CSV_TEMP_DIR) as conn,
    ):
        descriptors, by_name = inspect_parquet_descriptors(
            conn, parquet_path, source.schema_columns_raw
        )

        if rt == "overview":
            profile = ProfilingRepository.get_profile_by_version(
                db,
                workspace_id=source.workspace_id,
                project_id=source.project_id,
                dataset_id=source.dataset.id,
                version_id=source.version.id,
            )
            res = run_auto_analysis(
                conn,
                parquet_path,
                descriptors,
                by_name,
                source,
                profile,
                AutoAnalysisRequest(cleaning_run_id=cleaning_run_id, save_result=False),
                settings,
            )
            warnings.extend(res.get("warnings") or [])
            src_meta = res["source_metadata"]
            sections.append(
                {
                    "title": "Dataset Overview",
                    "key_values": [
                        ("Dataset ID", src_meta["dataset_id"]),
                        ("Version ID", src_meta["source_version_id"]),
                        ("Cleaning Run ID", src_meta["source_cleaning_run_id"] or "None"),
                        ("Source Checksum", src_meta["source_checksum_sha256"]),
                        ("Row Count", src_meta["row_count"]),
                        ("Column Count", src_meta["column_count"]),
                        ("Available Analyses", ", ".join(res["available_analysis_types"])),
                    ],
                    "warnings": warnings,
                }
            )
            sections.append(
                {
                    "title": "Column Classifications",
                    "headers": [
                        "Column",
                        "Inferred Type",
                        "Storage Type",
                        "Semantic Role",
                        "Distinct Count",
                        "Missing %",
                    ],
                    "rows": [
                        [
                            c["column_name"],
                            c["inferred_type"],
                            c["storage_type"],
                            c.get("analytical_role"),
                            c.get("distinct_count"),
                            c.get("missing_percentage"),
                        ]
                        for c in res.get("columns", [])
                    ],
                }
            )
            if res.get("recommended_analyses"):
                sections.append(
                    {
                        "title": "Recommended Analyses",
                        "headers": ["Type", "Title", "Reason"],
                        "rows": [
                            [r["analysis_type"], r["title"], r["reason"]]
                            for r in res["recommended_analyses"]
                        ],
                    }
                )
            return res, sections, max(1, len(res.get("columns", [])))

        if rt == "numeric":
            req = NumericAnalysisRequest(
                cleaning_run_id=cleaning_run_id,
                columns=spec.numeric_columns,
                allow_identifier_metrics=spec.include_identifiers,
                filters=filters,
                save_result=False,
            )
            res = run_numeric_analysis(conn, parquet_path, descriptors, by_name, req, settings)
            warnings.extend(res.get("warnings") or [])
            cols = res.get("columns", [])
            sections.append(
                {
                    "title": "Numeric Summary Report",
                    "key_values": [
                        ("Matched Rows", res["matched_rows"]),
                        ("Filter Rules Applied", res["filter_rules_applied"]),
                    ],
                    "headers": [
                        "Column",
                        "Valid Count",
                        "Missing",
                        "Min",
                        "Max",
                        "Mean",
                        "Median",
                        "StdDev",
                        "Sum",
                        "Outliers",
                    ],
                    "rows": [
                        [
                            c["column_name"],
                            c["valid_count"],
                            c["missing_count"],
                            c["min"],
                            c["max"],
                            c["mean"],
                            c["median"],
                            c["stddev"],
                            c["sum"],
                            c["outlier_count"],
                        ]
                        for c in cols
                    ],
                    "warnings": warnings,
                }
            )
            return res, sections, max(1, len(cols))

        if rt == "categorical":
            assert spec.categorical_column is not None
            req = CategoricalAnalysisRequest(
                cleaning_run_id=cleaning_run_id,
                columns=[spec.categorical_column],
                top_n=min(spec.top_n, settings.ANALYTICS_MAX_TOP_N_CATEGORIES),
                filters=filters,
                save_result=False,
            )
            res = run_categorical_analysis(conn, parquet_path, descriptors, by_name, req, settings)
            warnings.extend(res.get("warnings") or [])
            col_entry = (res.get("columns") or [{}])[0]
            top_vals = col_entry.get("top_values", [])
            sections.append(
                {
                    "title": f"Categorical Distribution — {spec.categorical_column}",
                    "key_values": [
                        ("Matched Rows", res["matched_rows"]),
                        ("Distinct Count", col_entry.get("distinct_count", 0)),
                        ("Missing Count", col_entry.get("missing_count", 0)),
                    ],
                    "headers": ["Category Value", "Count", "% of Non-Null", "% of Total"],
                    "rows": [
                        [
                            tv["value"],
                            tv["count"],
                            tv["percentage_of_non_null"],
                            tv["percentage_of_total"],
                        ]
                        for tv in top_vals
                    ],
                    "chart_png": render_widget_chart_png(
                        title=f"Top Values: {spec.categorical_column}",
                        chart_type="bar",
                        widget_data={
                            "labels": [tv["value"] for tv in top_vals],
                            "series": [{"name": "Count", "data": [tv["count"] for tv in top_vals]}],
                        },
                        max_points=settings.EXPORT_MAX_CHART_POINTS,
                    ),
                    "warnings": warnings,
                }
            )
            return res, sections, max(1, len(top_vals))

        if rt == "grouped_aggregation":
            assert spec.group_by and spec.metrics
            req = GroupedAggregationRequest(
                cleaning_run_id=cleaning_run_id,
                group_by=spec.group_by,
                metrics=spec.metrics,
                filters=filters,
                sort_by=spec.order_by,
                sort_order=spec.order_direction,
                limit=min(spec.max_rows, settings.ANALYTICS_MAX_GROUP_RESULT_ROWS),
                save_result=False,
            )
            res = run_grouped_aggregation(conn, parquet_path, by_name, req, settings)
            warnings.extend(res.get("warnings") or [])
            rows_dict = res.get("rows", [])
            headers = [*res.get("group_by", spec.group_by), "_group_count"]
            headers.extend([m["alias"] for m in res.get("metrics", [])])
            sections.append(
                {
                    "title": "Grouped Aggregation Report",
                    "key_values": [
                        ("Matched Rows", res["matched_rows"]),
                        ("Total Groups", res["total_groups"]),
                    ],
                    "headers": headers,
                    "rows": [[r.get(h) for h in headers] for r in rows_dict],
                    "warnings": warnings,
                }
            )
            return res, sections, max(1, len(rows_dict))

        if rt == "trend":
            assert spec.date_column and spec.metrics
            req = TrendAnalysisRequest(
                cleaning_run_id=cleaning_run_id,
                date_column=spec.date_column,
                granularity=spec.granularity,
                measures=_trend_measures_from_spec(spec),
                date_range_start=spec.date_from,
                date_range_end=spec.date_to,
                missing_periods="zero" if spec.fill_missing_periods else "omit",
                filters=filters,
                save_result=False,
            )
            res = run_trend_analysis(conn, parquet_path, by_name, req, settings)
            warnings.extend(res.get("warnings") or [])
            points = res.get("points", [])
            m_aliases = [m["alias"] for m in res.get("measures", [])]
            headers = ["period", "observation_count", *m_aliases]
            sections.append(
                {
                    "title": f"Time Trend ({res['granularity']}) — {spec.date_column}",
                    "key_values": [
                        ("Matched Rows", res["matched_rows"]),
                        ("Valid Date Rows", res["valid_date_count"]),
                        ("Invalid Date Rows", res["invalid_date_count"]),
                    ],
                    "headers": headers,
                    "rows": [[p.get(h) for h in headers] for p in points],
                    "chart_png": render_widget_chart_png(
                        title=f"{res['granularity'].title()} Trend",
                        chart_type="line",
                        widget_data={
                            "labels": [p["period"] for p in points],
                            "series": [
                                {"name": alias, "data": [p.get(alias) for p in points]}
                                for alias in m_aliases
                            ],
                        },
                        max_points=settings.EXPORT_MAX_CHART_POINTS,
                    ),
                    "warnings": warnings,
                }
            )
            return res, sections, max(1, len(points))

        if rt == "correlation":
            corr_method = spec.correlation_method
            req = CorrelationAnalysisRequest(
                cleaning_run_id=cleaning_run_id,
                columns=spec.correlation_columns,
                method=corr_method,
                filters=filters,
                save_result=False,
            )
            res = run_correlation_analysis(conn, parquet_path, descriptors, by_name, req, settings)
            warnings.extend(res.get("warnings") or [])
            pairs = res.get("pairs", [])
            sections.append(
                {
                    "title": f"Correlation Matrix ({corr_method})",
                    "key_values": [
                        ("Columns Analyzed", ", ".join(res.get("columns", []))),
                        ("Constant Columns", ", ".join(res.get("constant_columns", [])) or "None"),
                    ],
                    "headers": [
                        "Column A",
                        "Column B",
                        "Sample Count",
                        "Pearson r",
                        "Spearman rho",
                        "Strength",
                    ],
                    "rows": [
                        [
                            p["column_a"],
                            p["column_b"],
                            p["sample_count"],
                            p.get("pearson_r"),
                            p.get("spearman_rho"),
                            p.get("strength"),
                        ]
                        for p in pairs
                    ],
                    "warnings": warnings,
                }
            )
            return res, sections, max(1, len(pairs))

        if rt == "distribution":
            assert spec.distribution_column is not None
            req = DistributionAnalysisRequest(
                cleaning_run_id=cleaning_run_id,
                column=spec.distribution_column,
                bins=min(spec.bins, settings.ANALYTICS_MAX_HISTOGRAM_BINS),
                filters=filters,
                save_result=False,
            )
            res = run_distribution_analysis(conn, parquet_path, descriptors, by_name, req, settings)
            warnings.extend(res.get("warnings") or [])
            if res.get("distribution_kind") == "categorical":
                cat_block = res.get("categorical") or {}
                top_v = cat_block.get("top_values") or []
                sections.append(
                    {
                        "title": f"Distribution — {spec.distribution_column}",
                        "headers": ["Value", "Count", "% Non-Null"],
                        "rows": [
                            [v["value"], v["count"], v.get("percentage_of_non_null")] for v in top_v
                        ],
                        "warnings": warnings,
                    }
                )
                return res, sections, max(1, len(top_v))

            num_block = res.get("numeric") or {}
            bins_list = num_block.get("bins") or []
            lbls = [f"{b.get('lower_bound')}..{b.get('upper_bound')}" for b in bins_list]
            sections.append(
                {
                    "title": f"Histogram Distribution — {spec.distribution_column}",
                    "headers": [
                        "Bin Index",
                        "Lower Bound",
                        "Upper Bound",
                        "Count",
                        "Relative Freq",
                    ],
                    "rows": [
                        [
                            b.get("bin_index"),
                            b.get("lower_bound"),
                            b.get("upper_bound"),
                            b.get("count"),
                            b.get("relative_frequency"),
                        ]
                        for b in bins_list
                    ],
                    "chart_png": render_widget_chart_png(
                        title=f"Distribution: {spec.distribution_column}",
                        chart_type="histogram",
                        widget_data={
                            "labels": lbls,
                            "series": [
                                {"name": "Count", "data": [b.get("count", 0) for b in bins_list]}
                            ],
                        },
                        max_points=settings.EXPORT_MAX_CHART_POINTS,
                    ),
                    "warnings": warnings,
                }
            )
            return res, sections, max(1, len(bins_list))

        if rt == "outliers":
            req = OutlierAnalysisRequest(
                cleaning_run_id=cleaning_run_id,
                columns=spec.outlier_columns,
                method=spec.outlier_method,
                filters=filters,
                save_result=False,
            )
            res = run_outlier_analysis(conn, parquet_path, descriptors, by_name, req, settings)
            warnings.extend(res.get("warnings") or [])
            cols = res.get("columns", [])
            sections.append(
                {
                    "title": f"Outlier Summary ({res['method']})",
                    "key_values": [("Matched Rows", res["matched_rows"])],
                    "headers": [
                        "Column",
                        "Valid Count",
                        "Anomaly Count",
                        "Anomaly %",
                        "IQR Lower Fence",
                        "IQR Upper Fence",
                    ],
                    "rows": [
                        [
                            c["column_name"],
                            c["valid_count"],
                            c["anomaly_count"],
                            c["anomaly_percentage"],
                            (c.get("iqr_summary") or {}).get("lower_fence"),
                            (c.get("iqr_summary") or {}).get("upper_fence"),
                        ]
                        for c in cols
                    ],
                    "warnings": warnings,
                }
            )
            return res, sections, max(1, len(cols))

        # rt == "relationships"
        req = RelationshipDiscoveryRequest(
            cleaning_run_id=cleaning_run_id,
            filters=filters,
            save_result=False,
        )
        res = run_relationship_discovery(conn, parquet_path, descriptors, by_name, req, settings)
        warnings.extend(res.get("warnings") or [])
        rels = res.get("relationships", [])
        sections.append(
            {
                "title": "Relationship Discovery Report",
                "headers": [
                    "Type",
                    "Columns",
                    "Method",
                    "Metric",
                    "Strength Score",
                    "Sample Count",
                    "Explanation",
                ],
                "rows": [
                    [
                        r["relationship_type"],
                        ", ".join(r["columns"]),
                        r["method"],
                        r["strength_metric"],
                        r["strength_score"],
                        r["sample_count"],
                        r["explanation"],
                    ]
                    for r in rels
                ],
                "warnings": warnings,
            }
        )
        return res, sections, max(1, len(rels))
