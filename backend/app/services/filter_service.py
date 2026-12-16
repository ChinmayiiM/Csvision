"""Validated, bounded SQL filter AST compiler using parameterized DuckDB bindings."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Any

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.schemas.analytics import FilterGroup, FilterOperator, FilterRule
from app.services.analytics_source import ColumnDescriptor
from app.utils.duckdb_helpers import quote_ident, validate_columns_exist


def _coerce_numeric(val: Any, col_name: str, *, integer_only: bool = False) -> int | float:
    if isinstance(val, bool) or val is None:
        raise ValidationError(
            f"Filter value for numeric column '{col_name}' cannot be boolean or null.",
            details={"code": "INVALID_FILTER_VALUE", "column": col_name},
        )
    try:
        num = int(val) if (integer_only and isinstance(val, int)) else float(val)
    except (TypeError, ValueError) as exc:
        raise ValidationError(
            f"Invalid numeric filter value for column '{col_name}'.",
            details={"code": "INVALID_FILTER_VALUE", "column": col_name},
        ) from exc
    if math.isnan(num) or math.isinf(num):
        raise ValidationError(
            f"Non-finite filter values (NaN/Inf) are not allowed for '{col_name}'.",
            details={"code": "INVALID_FILTER_VALUE", "column": col_name},
        )
    return num


def _coerce_temporal(val: Any, col_name: str) -> str:
    if isinstance(val, datetime):
        return val.isoformat(sep=" ")
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day).isoformat(sep=" ")
    if isinstance(val, str):
        text = val.strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(UTC).replace(tzinfo=None)
            return parsed.isoformat(sep=" ")
        except ValueError:
            try:
                parsed_d = date.fromisoformat(text)
                return datetime(parsed_d.year, parsed_d.month, parsed_d.day).isoformat(sep=" ")
            except ValueError as exc:
                raise ValidationError(
                    f"Invalid ISO date/datetime filter value for column '{col_name}'.",
                    details={"code": "INVALID_FILTER_VALUE", "column": col_name},
                ) from exc
    raise ValidationError(
        f"Invalid temporal filter value type for column '{col_name}'.",
        details={"code": "INVALID_FILTER_VALUE", "column": col_name},
    )


def _coerce_boolean(val: Any, col_name: str) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "t", "yes", "y", "1"):
            return True
        if low in ("false", "f", "no", "n", "0"):
            return False
    raise ValidationError(
        f"Invalid boolean filter value for column '{col_name}'.",
        details={"code": "INVALID_FILTER_VALUE", "column": col_name},
    )


def _coerce_scalar_value(
    val: Any,
    descriptor: ColumnDescriptor,
    settings: Settings,
) -> Any:
    if descriptor.is_numeric:
        return _coerce_numeric(
            val, descriptor.name, integer_only=descriptor.inferred_type == "INTEGER"
        )
    if descriptor.is_temporal:
        return _coerce_temporal(val, descriptor.name)
    if descriptor.is_boolean:
        return _coerce_boolean(val, descriptor.name)
    if val is None or isinstance(val, dict | list):
        raise ValidationError(
            f"Filter value for text column '{descriptor.name}' must be a scalar string or number.",
            details={"code": "INVALID_FILTER_VALUE", "column": descriptor.name},
        )
    text = str(val)
    if len(text) > settings.ANALYTICS_MAX_FILTER_STRING_LENGTH:
        raise ValidationError(
            f"Filter string value exceeds maximum length of "
            f"{settings.ANALYTICS_MAX_FILTER_STRING_LENGTH} characters.",
            details={"code": "FILTER_LIMIT_EXCEEDED", "column": descriptor.name},
        )
    return text


def _compile_rule(
    rule: FilterRule,
    descriptors_by_name: dict[str, ColumnDescriptor],
    settings: Settings,
    params: list[Any],
) -> str:
    validate_columns_exist([rule.column], descriptors_by_name.keys())
    desc = descriptors_by_name[rule.column]
    op = rule.operator

    if desc.is_numeric:
        target_sql = desc.numeric_expr()
    elif desc.is_temporal:
        target_sql = desc.temporal_expr()
    else:
        target_sql = quote_ident(desc.name)

    if op == FilterOperator.IS_NULL:
        return f"({target_sql} IS NULL)"
    if op == FilterOperator.IS_NOT_NULL:
        return f"({target_sql} IS NOT NULL)"

    if op in (FilterOperator.CONTAINS, FilterOperator.STARTS_WITH, FilterOperator.ENDS_WITH):
        if not desc.is_text:
            raise ValidationError(
                f"String filter operator '{op.value}' requires a text column; "
                f"'{desc.name}' has type '{desc.inferred_type}'.",
                details={"code": "INCOMPATIBLE_FILTER_OPERATOR", "column": desc.name},
            )
        if rule.value is None or isinstance(rule.value, dict | list):
            raise ValidationError(
                f"Operator '{op.value}' requires a non-null scalar value.",
                details={"code": "INVALID_FILTER_VALUE", "column": desc.name},
            )
        needle = str(rule.value)
        if not needle or len(needle) > settings.ANALYTICS_MAX_FILTER_STRING_LENGTH:
            raise ValidationError(
                f"Search substring length must be between 1 and "
                f"{settings.ANALYTICS_MAX_FILTER_STRING_LENGTH} characters.",
                details={"code": "FILTER_LIMIT_EXCEEDED", "column": desc.name},
            )
        col_cast = f"CAST({target_sql} AS VARCHAR)"
        lhs = col_cast if rule.case_sensitive else f"LOWER({col_cast})"
        rhs_val = needle if rule.case_sensitive else needle.lower()
        params.append(rhs_val)
        fn = {
            FilterOperator.CONTAINS: "contains",
            FilterOperator.STARTS_WITH: "starts_with",
            FilterOperator.ENDS_WITH: "ends_with",
        }[op]
        return f"({target_sql} IS NOT NULL AND {fn}({lhs}, ?))"

    if op in (FilterOperator.IN, FilterOperator.NOT_IN):
        raw_vals = rule.values
        if not raw_vals:
            raise ValidationError(
                f"Operator '{op.value}' requires a non-empty 'values' list.",
                details={"code": "INVALID_FILTER_VALUE", "column": desc.name},
            )
        if len(raw_vals) > settings.ANALYTICS_MAX_FILTER_IN_VALUES:
            raise ValidationError(
                f"Operator '{op.value}' exceeds maximum of "
                f"{settings.ANALYTICS_MAX_FILTER_IN_VALUES} items.",
                details={"code": "FILTER_LIMIT_EXCEEDED", "column": desc.name},
            )
        coerced_list = [_coerce_scalar_value(v, desc, settings) for v in raw_vals]
        placeholders = ", ".join(
            "CAST(? AS TIMESTAMP)" if desc.is_temporal else "?" for _ in coerced_list
        )
        params.extend(coerced_list)
        sql_op = "IN" if op == FilterOperator.IN else "NOT IN"
        return f"({target_sql} IS NOT NULL AND {target_sql} {sql_op} ({placeholders}))"

    if op == FilterOperator.BETWEEN:
        if desc.is_boolean or desc.is_text:
            raise ValidationError(
                f"Operator 'between' requires a numeric or date/datetime column; "
                f"'{desc.name}' has type '{desc.inferred_type}'.",
                details={"code": "INCOMPATIBLE_FILTER_OPERATOR", "column": desc.name},
            )
        if not rule.values or len(rule.values) != 2:
            raise ValidationError(
                "Operator 'between' requires exactly 2 items in 'values' [low, high].",
                details={"code": "INVALID_FILTER_VALUE", "column": desc.name},
            )
        low = _coerce_scalar_value(rule.values[0], desc, settings)
        high = _coerce_scalar_value(rule.values[1], desc, settings)
        if low > high:
            raise ValidationError(
                "Operator 'between' requires lower bound <= upper bound.",
                details={"code": "INVALID_FILTER_RANGE", "column": desc.name},
            )
        params.extend([low, high])
        bound_ph = "CAST(? AS TIMESTAMP)" if desc.is_temporal else "?"
        return f"({target_sql} IS NOT NULL AND {target_sql} BETWEEN {bound_ph} AND {bound_ph})"

    if op in (
        FilterOperator.GREATER_THAN,
        FilterOperator.GREATER_THAN_OR_EQUAL,
        FilterOperator.LESS_THAN,
        FilterOperator.LESS_THAN_OR_EQUAL,
    ):
        if desc.is_boolean or desc.is_text:
            raise ValidationError(
                f"Comparison operator '{op.value}' requires numeric or date/datetime column; "
                f"'{desc.name}' has type '{desc.inferred_type}'.",
                details={"code": "INCOMPATIBLE_FILTER_OPERATOR", "column": desc.name},
            )

    # Scalar equality / inequality / comparisons
    if rule.value is None:
        raise ValidationError(
            f"Operator '{op.value}' requires a non-null 'value' (use is_null / is_not_null).",
            details={"code": "INVALID_FILTER_VALUE", "column": desc.name},
        )
    scalar = _coerce_scalar_value(rule.value, desc, settings)
    op_map = {
        FilterOperator.EQUALS: "=",
        FilterOperator.NOT_EQUALS: "!=",
        FilterOperator.GREATER_THAN: ">",
        FilterOperator.GREATER_THAN_OR_EQUAL: ">=",
        FilterOperator.LESS_THAN: "<",
        FilterOperator.LESS_THAN_OR_EQUAL: "<=",
    }
    sql_op = op_map[op]
    ph = "CAST(? AS TIMESTAMP)" if desc.is_temporal else "?"
    params.append(scalar)
    return f"({target_sql} IS NOT NULL AND {target_sql} {sql_op} {ph})"


def compile_filter_group(
    filter_group: FilterGroup | None,
    descriptors_by_name: dict[str, ColumnDescriptor],
    settings: Settings,
) -> tuple[str, list[Any], int]:
    """Compile a FilterGroup tree into parameterized DuckDB WHERE SQL (without leading WHERE).

    Returns (sql_predicate, bound_params, leaf_rule_count).
    """
    if filter_group is None:
        return "TRUE", [], 0

    params: list[Any] = []
    rule_counter = [0]

    def _walk(node: FilterGroup, depth: int) -> str:
        if depth > settings.ANALYTICS_MAX_FILTER_DEPTH:
            raise ValidationError(
                f"Filter nesting exceeds maximum depth of {settings.ANALYTICS_MAX_FILTER_DEPTH}.",
                details={"code": "FILTER_DEPTH_EXCEEDED"},
            )
        clauses: list[str] = []
        for item in node.conditions:
            if isinstance(item, FilterGroup):
                clauses.append(_walk(item, depth + 1))
            else:
                rule_counter[0] += 1
                if rule_counter[0] > settings.ANALYTICS_MAX_FILTERS:
                    raise ValidationError(
                        f"Filter rule count exceeds maximum of {settings.ANALYTICS_MAX_FILTERS}.",
                        details={"code": "FILTER_COUNT_EXCEEDED"},
                    )
                clauses.append(_compile_rule(item, descriptors_by_name, settings, params))
        joiner = f" {node.logic} "
        return "(" + joiner.join(clauses) + ")"

    predicate = _walk(filter_group, 1)
    return predicate, params, rule_counter[0]
