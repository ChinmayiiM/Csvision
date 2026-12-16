"""Domain-agnostic data quality validation rules and severity scoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.models.enums import QualitySeverity

MAX_ISSUE_EXAMPLES = 5

_SEVERITY_ORDER: dict[QualitySeverity, int] = {
    QualitySeverity.CRITICAL: 0,
    QualitySeverity.HIGH: 1,
    QualitySeverity.MEDIUM: 2,
    QualitySeverity.LOW: 3,
    QualitySeverity.INFO: 4,
}


@dataclass(frozen=True, slots=True)
class QualityIssue:
    """Structured, stable data quality finding."""

    issue_code: str
    category: str
    severity: QualitySeverity
    column_name: str | None
    affected_row_count: int
    affected_percentage: float
    description: str
    suggested_remediation: str
    auto_cleanable: bool
    examples: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "issue_code": self.issue_code,
            "category": self.category,
            "severity": self.severity.value,
            "column_name": self.column_name,
            "affected_row_count": self.affected_row_count,
            "affected_percentage": self.affected_percentage,
            "description": self.description,
            "suggested_remediation": self.suggested_remediation,
            "auto_cleanable": self.auto_cleanable,
            "examples": list(self.examples[:MAX_ISSUE_EXAMPLES]),
        }


def _pct(count: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round((count / total) * 100.0, 2)


def evaluate_quality_issues(
    *,
    total_rows: int,
    empty_rows: int,
    duplicate_rows: int,
    duplicate_row_groups: int,
    column_profiles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Evaluate all generic dataset- and column-level data quality rules."""
    issues: list[QualityIssue] = []

    if total_rows == 0:
        issues.append(
            QualityIssue(
                issue_code="EMPTY_DATASET",
                category="structure",
                severity=QualitySeverity.CRITICAL,
                column_name=None,
                affected_row_count=0,
                affected_percentage=100.0,
                description="Dataset version contains zero rows.",
                suggested_remediation="Verify source CSV export and upload a non-empty file.",
                auto_cleanable=False,
            )
        )
        return [issue.to_dict() for issue in issues]

    if empty_rows > 0:
        pct = _pct(empty_rows, total_rows)
        severity = QualitySeverity.MEDIUM if pct >= 5.0 else QualitySeverity.LOW
        issues.append(
            QualityIssue(
                issue_code="EMPTY_ROWS",
                category="completeness",
                severity=severity,
                column_name=None,
                affected_row_count=empty_rows,
                affected_percentage=pct,
                description=f"Detected {empty_rows} fully empty or whitespace-only row(s).",
                suggested_remediation="Run the 'remove_empty_rows' cleaning operation.",
                auto_cleanable=True,
            )
        )

    if duplicate_rows > 0:
        pct = _pct(duplicate_rows, total_rows)
        if pct >= 20.0:
            severity = QualitySeverity.HIGH
        elif pct >= 5.0:
            severity = QualitySeverity.MEDIUM
        else:
            severity = QualitySeverity.LOW
        issues.append(
            QualityIssue(
                issue_code="DUPLICATE_ROWS",
                category="uniqueness",
                severity=severity,
                column_name=None,
                affected_row_count=duplicate_rows,
                affected_percentage=pct,
                description=(
                    f"Detected {duplicate_rows} excess duplicate row(s) across "
                    f"{duplicate_row_groups} distinct duplicate row group(s)."
                ),
                suggested_remediation=(
                    "Review duplicate records and apply 'remove_duplicates' keeping first or last."
                ),
                auto_cleanable=True,
            )
        )

    for col in column_profiles:
        col_name = str(col["column_name"])
        inferred_type = str(col["inferred_type"])
        non_null_count = int(col["non_null_count"])
        null_count = int(col["null_count"])
        distinct_count = int(col["distinct_count"])
        empty_str_count = int(col.get("empty_string_count", 0))
        ws_only_count = int(col.get("whitespace_only_count", 0))
        lead_trail_count = int(col.get("leading_trailing_whitespace_count", 0))
        is_identifier_like = bool(col.get("is_identifier_like", False))
        dup_val_count = int(col.get("duplicate_value_count", 0))

        # 1. Empty column check (all null, or all null/empty/whitespace)
        effectively_non_empty = non_null_count - empty_str_count - ws_only_count
        if total_rows > 0 and (non_null_count == 0 or effectively_non_empty <= 0):
            issues.append(
                QualityIssue(
                    issue_code="EMPTY_COLUMN",
                    category="completeness",
                    severity=QualitySeverity.MEDIUM,
                    column_name=col_name,
                    affected_row_count=total_rows,
                    affected_percentage=100.0,
                    description=f"Column '{col_name}' contains no populated values.",
                    suggested_remediation=(
                        "Verify if this column is needed or remove it via 'drop_empty_columns'."
                    ),
                    auto_cleanable=True,
                )
            )
        else:
            # 2. Ordinary missing values (never labeled CRITICAL by default)
            if null_count > 0:
                pct = _pct(null_count, total_rows)
                if pct >= 50.0:
                    severity = QualitySeverity.HIGH
                elif pct >= 10.0:
                    severity = QualitySeverity.MEDIUM
                else:
                    severity = QualitySeverity.LOW
                issues.append(
                    QualityIssue(
                        issue_code="MISSING_VALUES",
                        category="completeness",
                        severity=severity,
                        column_name=col_name,
                        affected_row_count=null_count,
                        affected_percentage=pct,
                        description=f"Column '{col_name}' has {null_count} NULL value(s) ({pct}%).",
                        suggested_remediation=(
                            "Inspect whether missing values are expected or handle downstream."
                        ),
                        auto_cleanable=False,
                    )
                )

            # 3. Constant column check
            if distinct_count == 1 and non_null_count > 1:
                top_vals = col.get("top_values") or []
                examples = [str(top_vals[0]["value"])] if top_vals else []
                issues.append(
                    QualityIssue(
                        issue_code="CONSTANT_COLUMN",
                        category="structure",
                        severity=QualitySeverity.INFO,
                        column_name=col_name,
                        affected_row_count=non_null_count,
                        affected_percentage=_pct(non_null_count, total_rows),
                        description=(
                            f"Column '{col_name}' contains only a single distinct non-null value."
                        ),
                        suggested_remediation=(
                            "Verify whether a constant column adds analytical value."
                        ),
                        auto_cleanable=False,
                        examples=examples,
                    )
                )

        # 4. Empty string values
        if empty_str_count > 0:
            pct = _pct(empty_str_count, total_rows)
            issues.append(
                QualityIssue(
                    issue_code="EMPTY_STRINGS",
                    category="formatting",
                    severity=QualitySeverity.MEDIUM if pct >= 10.0 else QualitySeverity.LOW,
                    column_name=col_name,
                    affected_row_count=empty_str_count,
                    affected_percentage=pct,
                    description=(
                        f"Column '{col_name}' contains {empty_str_count} empty string "
                        "('') value(s)."
                    ),
                    suggested_remediation=("Convert empty strings to NULL using 'empty_to_null'."),
                    auto_cleanable=True,
                )
            )

        # 5. Whitespace-only values
        if ws_only_count > 0:
            pct = _pct(ws_only_count, total_rows)
            issues.append(
                QualityIssue(
                    issue_code="WHITESPACE_VALUES",
                    category="formatting",
                    severity=QualitySeverity.MEDIUM if pct >= 10.0 else QualitySeverity.LOW,
                    column_name=col_name,
                    affected_row_count=ws_only_count,
                    affected_percentage=pct,
                    description=(
                        f"Column '{col_name}' contains {ws_only_count} whitespace-only value(s)."
                    ),
                    suggested_remediation=(
                        "Convert whitespace-only cells to NULL using 'empty_to_null'."
                    ),
                    auto_cleanable=True,
                )
            )

        # 6. Leading / trailing whitespace
        if lead_trail_count > 0:
            pct = _pct(lead_trail_count, total_rows)
            issues.append(
                QualityIssue(
                    issue_code="LEADING_TRAILING_WHITESPACE",
                    category="formatting",
                    severity=QualitySeverity.LOW,
                    column_name=col_name,
                    affected_row_count=lead_trail_count,
                    affected_percentage=pct,
                    description=(
                        f"Column '{col_name}' has {lead_trail_count} value(s) with leading or "
                        "trailing whitespace."
                    ),
                    suggested_remediation="Apply 'trim_whitespace' on this column.",
                    auto_cleanable=True,
                    examples=list(col.get("whitespace_examples", []))[:MAX_ISSUE_EXAMPLES],
                )
            )

        # 7. Duplicate values in identifier-like columns
        if is_identifier_like and dup_val_count > 0 and non_null_count > 0:
            pct = _pct(dup_val_count, non_null_count)
            issues.append(
                QualityIssue(
                    issue_code="DUPLICATE_VALUES",
                    category="uniqueness",
                    severity=QualitySeverity.HIGH if pct >= 20.0 else QualitySeverity.MEDIUM,
                    column_name=col_name,
                    affected_row_count=dup_val_count,
                    affected_percentage=pct,
                    description=(
                        f"Identifier-like column '{col_name}' contains {dup_val_count} duplicate "
                        "non-null value occurrence(s)."
                    ),
                    suggested_remediation=(
                        "Investigate duplicate identifier keys or deduplicate using subset_columns."
                    ),
                    auto_cleanable=False,
                    examples=list(col.get("duplicate_examples", []))[:MAX_ISSUE_EXAMPLES],
                )
            )

        # 8. Invalid numeric / date / boolean / mixed-type inconsistency checks
        type_failures = int(col.get("type_conversion_failures", 0))
        failure_examples = list(col.get("type_failure_examples", []))[:MAX_ISSUE_EXAMPLES]
        non_finite_count = int(col.get("non_finite_count", 0))

        if inferred_type in ("INTEGER", "DECIMAL") and (type_failures > 0 or non_finite_count > 0):
            bad_count = type_failures + non_finite_count
            pct = _pct(bad_count, non_null_count or total_rows)
            issues.append(
                QualityIssue(
                    issue_code="INVALID_NUMERIC_VALUES",
                    category="validity",
                    severity=QualitySeverity.HIGH if pct >= 10.0 else QualitySeverity.MEDIUM,
                    column_name=col_name,
                    affected_row_count=bad_count,
                    affected_percentage=pct,
                    description=(
                        f"Numeric column '{col_name}' has {bad_count} invalid or non-finite "
                        "value(s)."
                    ),
                    suggested_remediation=(
                        "Review invalid tokens and apply explicit type casting or null "
                        "normalization."
                    ),
                    auto_cleanable=False,
                    examples=failure_examples,
                )
            )
        elif inferred_type in ("DATE", "DATETIME") and type_failures > 0:
            pct = _pct(type_failures, non_null_count or total_rows)
            issues.append(
                QualityIssue(
                    issue_code="INVALID_DATE_VALUES",
                    category="validity",
                    severity=QualitySeverity.HIGH if pct >= 10.0 else QualitySeverity.MEDIUM,
                    column_name=col_name,
                    affected_row_count=type_failures,
                    affected_percentage=pct,
                    description=(
                        f"Temporal column '{col_name}' has {type_failures} unparseable value(s)."
                    ),
                    suggested_remediation=(
                        "Inspect date formats and apply 'cast_column_type' with explicit format."
                    ),
                    auto_cleanable=False,
                    examples=failure_examples,
                )
            )
        elif inferred_type == "BOOLEAN" and type_failures > 0:
            pct = _pct(type_failures, non_null_count or total_rows)
            issues.append(
                QualityIssue(
                    issue_code="INVALID_BOOLEAN_VALUES",
                    category="validity",
                    severity=QualitySeverity.MEDIUM,
                    column_name=col_name,
                    affected_row_count=type_failures,
                    affected_percentage=pct,
                    description=(
                        f"Boolean column '{col_name}' has {type_failures} unrecognized value(s)."
                    ),
                    suggested_remediation="Normalize boolean representations before casting.",
                    auto_cleanable=False,
                    examples=failure_examples,
                )
            )
        elif bool(col.get("mixed_type_detected", False)):
            mixed_count = int(col.get("mixed_minority_count", 0))
            pct = _pct(mixed_count, non_null_count or total_rows)
            issues.append(
                QualityIssue(
                    issue_code="TYPE_INCONSISTENCY",
                    category="consistency",
                    severity=QualitySeverity.HIGH if pct >= 10.0 else QualitySeverity.MEDIUM,
                    column_name=col_name,
                    affected_row_count=mixed_count,
                    affected_percentage=pct,
                    description=(
                        f"Column '{col_name}' mixes incompatible data representations across rows."
                    ),
                    suggested_remediation=(
                        "Normalize non-conforming tokens or cast column explicitly in safe mode."
                    ),
                    auto_cleanable=False,
                    examples=list(col.get("mixed_examples", []))[:MAX_ISSUE_EXAMPLES],
                )
            )

        # 9. Unusually long text values (>500 characters)
        long_text_count = int(col.get("long_text_count", 0))
        if long_text_count > 0:
            pct = _pct(long_text_count, total_rows)
            issues.append(
                QualityIssue(
                    issue_code="UNUSUALLY_LONG_TEXT",
                    category="structure",
                    severity=QualitySeverity.LOW if pct >= 5.0 else QualitySeverity.INFO,
                    column_name=col_name,
                    affected_row_count=long_text_count,
                    affected_percentage=pct,
                    description=(
                        f"Column '{col_name}' contains {long_text_count} value(s) exceeding "
                        "500 characters."
                    ),
                    suggested_remediation=(
                        "Verify whether free-form notes or malformed unquoted delimiters caused "
                        "long text."
                    ),
                    auto_cleanable=False,
                )
            )

        # 10. Optional generic email-like and URL-like checks
        malformed_email_count = int(col.get("malformed_email_count", 0))
        if malformed_email_count > 0:
            pct = _pct(malformed_email_count, non_null_count or total_rows)
            issues.append(
                QualityIssue(
                    issue_code="POTENTIALLY_MALFORMED_EMAIL",
                    category="validity",
                    severity=QualitySeverity.LOW,
                    column_name=col_name,
                    affected_row_count=malformed_email_count,
                    affected_percentage=pct,
                    description=(
                        f"Column '{col_name}' has {malformed_email_count} value(s) that do not "
                        "match generic email syntax."
                    ),
                    suggested_remediation=(
                        "Review flagged values if this column holds email addresses."
                    ),
                    auto_cleanable=False,
                    examples=list(col.get("malformed_email_examples", []))[:MAX_ISSUE_EXAMPLES],
                )
            )

        malformed_url_count = int(col.get("malformed_url_count", 0))
        if malformed_url_count > 0:
            pct = _pct(malformed_url_count, non_null_count or total_rows)
            issues.append(
                QualityIssue(
                    issue_code="POTENTIALLY_MALFORMED_URL",
                    category="validity",
                    severity=QualitySeverity.LOW,
                    column_name=col_name,
                    affected_row_count=malformed_url_count,
                    affected_percentage=pct,
                    description=(
                        f"Column '{col_name}' has {malformed_url_count} value(s) that do not "
                        "match generic http(s) URL syntax."
                    ),
                    suggested_remediation="Review flagged values if this column holds web URLs.",
                    auto_cleanable=False,
                    examples=list(col.get("malformed_url_examples", []))[:MAX_ISSUE_EXAMPLES],
                )
            )

        # 11. Numeric IQR outliers (never auto-deleted)
        outlier_count = int(col.get("outlier_count", 0))
        if outlier_count > 0 and non_null_count > 0:
            pct = _pct(outlier_count, non_null_count)
            issues.append(
                QualityIssue(
                    issue_code="NUMERIC_OUTLIERS",
                    category="outliers",
                    severity=QualitySeverity.MEDIUM if pct >= 5.0 else QualitySeverity.LOW,
                    column_name=col_name,
                    affected_row_count=outlier_count,
                    affected_percentage=pct,
                    description=(
                        f"Column '{col_name}' has {outlier_count} statistical outlier(s) outside "
                        "1.5 * IQR fences."
                    ),
                    suggested_remediation=(
                        "Use 'handle_outliers' with action='flag' (non-destructive) or explicit "
                        "'clip'/'remove'."
                    ),
                    auto_cleanable=False,
                    examples=list(col.get("outlier_examples", []))[:MAX_ISSUE_EXAMPLES],
                )
            )

    issues.sort(
        key=lambda item: (
            _SEVERITY_ORDER[item.severity],
            item.column_name or "",
            item.issue_code,
        )
    )
    return [issue.to_dict() for issue in issues]
