"""Unit tests for domain-agnostic column type inference."""

from __future__ import annotations

from app.services.type_inference import (
    InferredColumnType,
    infer_column_schema,
    infer_dataset_schema,
)


def test_infers_scalar_types_and_nullable_columns() -> None:
    schema = infer_dataset_schema(
        ["quantity", "unit_cost", "is_verified", "event_date", "logged_at", "empty_col"],
        [
            ["10", "25", "0", "-4", "100"],
            ["12.50", "9.99", "null", "0.75", "18.0"],
            ["true", "false", "TRUE", "no", "yes"],
            ["2025-01-05", "2025-02-14", "2025-03-01", "N/A", "2025-04-02"],
            [
                "2025-01-05T10:15:00Z",
                "2025-01-06T12:00:00Z",
                "2025-01-07 08:30:00",
                "2025-01-08T14:45:00",
                "2025-01-09T09:00:00",
            ],
            ["", "null", "NA", "none", ""],
        ],
    )

    by_name = {col.name: col for col in schema}
    assert by_name["quantity"].inferred_type == InferredColumnType.INTEGER
    assert by_name["quantity"].nullable is False

    assert by_name["unit_cost"].inferred_type == InferredColumnType.DECIMAL
    assert by_name["unit_cost"].nullable is True

    assert by_name["is_verified"].inferred_type == InferredColumnType.BOOLEAN
    assert by_name["event_date"].inferred_type == InferredColumnType.DATE
    assert by_name["event_date"].nullable is True
    assert by_name["logged_at"].inferred_type == InferredColumnType.DATETIME
    assert by_name["empty_col"].inferred_type == InferredColumnType.UNKNOWN
    assert by_name["empty_col"].nullable is True


def test_preserves_leading_zeros_and_numeric_identifiers_as_text() -> None:
    zip_col = infer_column_schema("region", ["07001", "02138", "00901", "10001", "94107"])
    assert zip_col.inferred_type == InferredColumnType.TEXT
    assert zip_col.is_identifier_like is True

    order_id_col = infer_column_schema("order_id", ["1001", "1002", "1003", "1004", "1005"])
    assert order_id_col.inferred_type == InferredColumnType.TEXT
    assert order_id_col.is_identifier_like is True

    sku_col = infer_column_schema("sku", ["889911", "889912", "889913", "889914", "889915"])
    assert sku_col.inferred_type == InferredColumnType.TEXT
    assert sku_col.is_identifier_like is True


def test_mixed_types_and_ambiguous_dates_remain_safe_text() -> None:
    mixed = infer_column_schema("reading", ["10", "20", "30", "pending", "40"])
    assert mixed.inferred_type == InferredColumnType.TEXT
    assert mixed.confidence < 0.9

    ambiguous_dates = infer_column_schema("entry_dt", ["01/02/2025", "03/04/2025", "05/06/2025"])
    assert ambiguous_dates.inferred_type == InferredColumnType.TEXT
    assert ambiguous_dates.confidence <= 0.7

    unambiguous_eu = infer_column_schema("entry_dt", ["15/02/2025", "20/04/2025", "28/06/2025"])
    assert unambiguous_eu.inferred_type == InferredColumnType.DATE
    assert unambiguous_eu.date_format == "%d/%m/%Y"


def test_small_sample_lowers_confidence_without_hardcoded_business_labels() -> None:
    small = infer_column_schema("metric_x", ["10", "20"])
    assert small.inferred_type == InferredColumnType.INTEGER
    assert small.confidence < 1.0
    assert "revenue" not in small.to_dict()
