"""Unit tests for Phase 5 filter compilation, validation, limits, and query timeouts."""

from __future__ import annotations

import duckdb
import pytest
from app.core.config import Settings
from app.core.exceptions import AppError, ValidationError
from app.schemas.analytics import FilterGroup, FilterOperator, FilterRule
from app.services.analytics_source import ColumnDescriptor
from app.services.filter_service import compile_filter_group
from app.utils.duckdb_helpers import execute_duckdb_fetchall


def _descriptors() -> dict[str, ColumnDescriptor]:
    return {
        "amount": ColumnDescriptor("amount", "DECIMAL", "DOUBLE", False),
        "qty": ColumnDescriptor("qty", "INTEGER", "BIGINT", False),
        "category": ColumnDescriptor("category", "TEXT", "VARCHAR", False),
        "active": ColumnDescriptor("active", "BOOLEAN", "BOOLEAN", False),
        "event_date": ColumnDescriptor("event_date", "DATE", "DATE", False),
        'bad"; DROP TABLE x; --': ColumnDescriptor(
            'bad"; DROP TABLE x; --', "TEXT", "VARCHAR", False
        ),
    }


def test_filter_compiler_supports_all_operators_and_parameterizes_values(
    test_settings: Settings,
) -> None:
    descs = _descriptors()
    fg = FilterGroup(
        logic="AND",
        conditions=[
            FilterRule(column="amount", operator=FilterOperator.BETWEEN, values=[10.0, 50.0]),
            FilterRule(column="qty", operator=FilterOperator.GREATER_THAN_OR_EQUAL, value=2),
            FilterRule(column="category", operator=FilterOperator.CONTAINS, value="pro%"),
            FilterRule(column="category", operator=FilterOperator.STARTS_WITH, value="A"),
            FilterRule(column="category", operator=FilterOperator.ENDS_WITH, value="Z"),
            FilterRule(column="active", operator=FilterOperator.EQUALS, value=True),
            FilterRule(
                column="event_date",
                operator=FilterOperator.GREATER_THAN,
                value="2025-01-01",
            ),
            FilterGroup(
                logic="OR",
                conditions=[
                    FilterRule(column="category", operator=FilterOperator.IN, values=["AlphaZ"]),
                    FilterRule(column="qty", operator=FilterOperator.IS_NOT_NULL),
                ],
            ),
        ],
    )
    sql_where, params, count = compile_filter_group(fg, descs, test_settings)
    assert count == 9
    assert "DROP" not in sql_where
    assert len(params) == 9
    assert "starts_with" in sql_where
    assert "ends_with" in sql_where
    assert "contains" in sql_where
    assert "BETWEEN" in sql_where


def test_filter_compiler_blocks_sqli_invalid_types_and_bounds(
    test_settings: Settings,
) -> None:
    descs = _descriptors()

    # Unknown column rejected cleanly
    with pytest.raises(ValidationError):
        compile_filter_group(
            FilterGroup(
                conditions=[
                    FilterRule(column="no_such_col", operator=FilterOperator.EQUALS, value=1)
                ]
            ),
            descs,
            test_settings,
        )

    # Boolean rejected as numeric value (Python bool is a subclass of int)
    with pytest.raises(ValidationError):
        compile_filter_group(
            FilterGroup(
                conditions=[FilterRule(column="qty", operator=FilterOperator.EQUALS, value=True)]
            ),
            descs,
            test_settings,
        )

    # Non-finite float rejected
    with pytest.raises(ValidationError):
        compile_filter_group(
            FilterGroup(
                conditions=[
                    FilterRule(
                        column="amount", operator=FilterOperator.GREATER_THAN, value=float("nan")
                    )
                ]
            ),
            descs,
            test_settings,
        )

    # Reversed between bounds rejected
    with pytest.raises(ValidationError):
        compile_filter_group(
            FilterGroup(
                conditions=[
                    FilterRule(column="amount", operator=FilterOperator.BETWEEN, values=[50, 10])
                ]
            ),
            descs,
            test_settings,
        )

    # String operator rejected on numeric column
    with pytest.raises(ValidationError):
        compile_filter_group(
            FilterGroup(
                conditions=[
                    FilterRule(column="amount", operator=FilterOperator.CONTAINS, value="1")
                ]
            ),
            descs,
            test_settings,
        )

    # Depth > max rejected (max depth default = 3)
    deep = FilterGroup(
        conditions=[
            FilterGroup(
                conditions=[
                    FilterGroup(
                        conditions=[
                            FilterGroup(
                                conditions=[
                                    FilterRule(
                                        column="qty", operator=FilterOperator.EQUALS, value=1
                                    )
                                ]
                            )
                        ]
                    )
                ]
            )
        ]
    )
    with pytest.raises(ValidationError):
        compile_filter_group(deep, descs, test_settings)

    # Exceeding IN list limit rejected
    with pytest.raises(ValidationError):
        compile_filter_group(
            FilterGroup(
                conditions=[
                    FilterRule(
                        column="qty",
                        operator=FilterOperator.IN,
                        values=list(range(test_settings.ANALYTICS_MAX_FILTER_IN_VALUES + 1)),
                    )
                ]
            ),
            descs,
            test_settings,
        )

    # Exceeding string length rejected
    with pytest.raises(ValidationError):
        compile_filter_group(
            FilterGroup(
                conditions=[
                    FilterRule(
                        column="category",
                        operator=FilterOperator.EQUALS,
                        value="x" * (test_settings.ANALYTICS_MAX_FILTER_STRING_LENGTH + 1),
                    )
                ]
            ),
            descs,
            test_settings,
        )

    # SQL injection value stays harmlessly parameterized on malicious identifier
    inj_group = FilterGroup(
        conditions=[
            FilterRule(
                column='bad"; DROP TABLE x; --',
                operator=FilterOperator.EQUALS,
                value="a' OR '1'='1",
            )
        ]
    )
    sql_where, params, _ = compile_filter_group(inj_group, descs, test_settings)
    assert '"bad""; DROP TABLE x; --"' in sql_where
    assert params == ["a' OR '1'='1"]


def test_duckdb_query_timeout_interrupt_raises_clean_error() -> None:
    conn = duckdb.connect(":memory:")
    try:
        # Cross join of 10k x 10k takes > 0.1s so 0.05s timeout safely triggers interrupt
        with pytest.raises(AppError) as exc_info:
            execute_duckdb_fetchall(
                conn,
                "SELECT COUNT(*) FROM range(20000) a, range(20000) b",
                timeout_seconds=0.05,
            )
        assert exc_info.value.code == "ANALYTICAL_QUERY_TIMEOUT"
    finally:
        conn.close()
