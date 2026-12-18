"""Unit tests for data quality rule evaluation, severities, and example capping."""

from __future__ import annotations

from app.services.quality_service import MAX_ISSUE_EXAMPLES, evaluate_quality_issues


def test_quality_rules_emit_all_expected_codes_with_consistent_severities() -> None:
    empty_issues = evaluate_quality_issues(
        total_rows=0,
        empty_rows=0,
        duplicate_rows=0,
        duplicate_row_groups=0,
        column_profiles=[],
    )
    assert len(empty_issues) == 1
    assert empty_issues[0]["issue_code"] == "EMPTY_DATASET"
    assert empty_issues[0]["severity"] == "CRITICAL"

    col_profiles = [
        {
            "column_name": "record_id",
            "inferred_type": "TEXT",
            "is_identifier_like": True,
            "non_null_count": 100,
            "null_count": 0,
            "distinct_count": 85,
            "duplicate_value_count": 15,
            "duplicate_examples": ["ID-1", "ID-2", "ID-3", "ID-4", "ID-5", "ID-6"],
        },
        {
            "column_name": "empty_col",
            "inferred_type": "UNKNOWN",
            "is_identifier_like": False,
            "non_null_count": 0,
            "null_count": 100,
            "distinct_count": 0,
        },
        {
            "column_name": "const_col",
            "inferred_type": "TEXT",
            "is_identifier_like": False,
            "non_null_count": 100,
            "null_count": 0,
            "distinct_count": 1,
            "top_values": [{"value": "ACTIVE", "count": 100, "percentage": 100.0}],
        },
        {
            "column_name": "notes",
            "inferred_type": "TEXT",
            "is_identifier_like": False,
            "non_null_count": 90,
            "null_count": 10,
            "distinct_count": 50,
            "empty_string_count": 12,
            "whitespace_only_count": 3,
            "leading_trailing_whitespace_count": 4,
            "whitespace_examples": ["' a '"],
            "long_text_count": 2,
            "mixed_type_detected": True,
            "mixed_minority_count": 15,
            "mixed_examples": ["N/A", "bad"],
        },
        {
            "column_name": "amount",
            "inferred_type": "DECIMAL",
            "is_identifier_like": False,
            "non_null_count": 95,
            "null_count": 5,
            "distinct_count": 90,
            "type_conversion_failures": 2,
            "non_finite_count": 1,
            "type_failure_examples": ["bad_num"],
            "outlier_count": 6,
            "outlier_examples": ["999999.0"],
        },
        {
            "column_name": "event_date",
            "inferred_type": "DATE",
            "is_identifier_like": False,
            "non_null_count": 98,
            "null_count": 2,
            "distinct_count": 30,
            "type_conversion_failures": 3,
            "type_failure_examples": ["not-a-date"],
        },
        {
            "column_name": "flag",
            "inferred_type": "BOOLEAN",
            "is_identifier_like": False,
            "non_null_count": 100,
            "null_count": 0,
            "distinct_count": 4,
            "type_conversion_failures": 4,
            "type_failure_examples": ["maybe"],
        },
        {
            "column_name": "contact_email",
            "inferred_type": "TEXT",
            "is_identifier_like": False,
            "non_null_count": 100,
            "null_count": 0,
            "distinct_count": 99,
            "malformed_email_count": 2,
            "malformed_email_examples": ["not-an-email"],
        },
        {
            "column_name": "website_url",
            "inferred_type": "TEXT",
            "is_identifier_like": False,
            "non_null_count": 100,
            "null_count": 0,
            "distinct_count": 99,
            "malformed_url_count": 2,
            "malformed_url_examples": ["ftp-broken"],
        },
    ]

    issues = evaluate_quality_issues(
        total_rows=100,
        empty_rows=6,
        duplicate_rows=10,
        duplicate_row_groups=4,
        column_profiles=col_profiles,
    )
    codes = {issue["issue_code"] for issue in issues}
    assert {
        "EMPTY_ROWS",
        "DUPLICATE_ROWS",
        "EMPTY_COLUMN",
        "CONSTANT_COLUMN",
        "MISSING_VALUES",
        "EMPTY_STRINGS",
        "WHITESPACE_VALUES",
        "LEADING_TRAILING_WHITESPACE",
        "DUPLICATE_VALUES",
        "TYPE_INCONSISTENCY",
        "INVALID_NUMERIC_VALUES",
        "INVALID_DATE_VALUES",
        "INVALID_BOOLEAN_VALUES",
        "UNUSUALLY_LONG_TEXT",
        "POTENTIALLY_MALFORMED_EMAIL",
        "POTENTIALLY_MALFORMED_URL",
        "NUMERIC_OUTLIERS",
    }.issubset(codes)

    # Ordinary missing values must never default to CRITICAL
    missing_issues = [i for i in issues if i["issue_code"] == "MISSING_VALUES"]
    assert missing_issues
    assert all(i["severity"] != "CRITICAL" for i in missing_issues)

    # Examples must never exceed MAX_ISSUE_EXAMPLES
    dup_id_issue = next(i for i in issues if i["issue_code"] == "DUPLICATE_VALUES")
    assert len(dup_id_issue["examples"]) == MAX_ISSUE_EXAMPLES
