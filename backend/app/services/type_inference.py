"""Domain-agnostic column type inference engine."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum


class InferredColumnType(StrEnum):
    """Generic column types inferred without business-domain assumptions."""

    INTEGER = "INTEGER"
    DECIMAL = "DECIMAL"
    BOOLEAN = "BOOLEAN"
    DATE = "DATE"
    DATETIME = "DATETIME"
    TEXT = "TEXT"
    UNKNOWN = "UNKNOWN"


_NULL_TOKENS = frozenset({"", "null", "none", "na", "n/a", "nan"})
_BOOL_TOKENS = frozenset({"true", "false", "yes", "no", "t", "f", "y", "n"})
_LEADING_ZERO_INT = re.compile(r"^[+-]?0[0-9]+$")
_INT_PATTERN = re.compile(r"^[+-]?[0-9]+$")
_DECIMAL_PATTERN = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")

# Structural identifier cues (never business-metric cues like revenue or profit).
_IDENTIFIER_NAME_PATTERN = re.compile(
    r"^(?:id|code|sku|zip|zipcode|postal_code|phone|ssn|isbn|uuid|guid)$"
    r"|_(?:id|code|sku|zip|zipcode|postal_code|phone|ssn|isbn|no|number)$"
    r"|(?:^id_|_key$)",
    re.IGNORECASE,
)

_ISO_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d")
_SLASH_US_DATE_FORMATS = ("%m/%d/%Y", "%m-%d-%Y")
_SLASH_EU_DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y")
_ISO_DATE_QUICK_RE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}$")
_DMY_MDY_DATE_QUICK_RE = re.compile(r"^\d{1,2}[-/]\d{1,2}[-/]\d{4}$")
_DATETIME_QUICK_RE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}[T ]\d{1,2}:\d{2}")
_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
)
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1


@dataclass(frozen=True, slots=True)
class InferredColumnSchema:
    """Inferred structural schema metadata for one column."""

    name: str
    inferred_type: InferredColumnType
    confidence: float
    nullable: bool
    is_identifier_like: bool = False
    date_format: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "name": self.name,
            "inferred_type": self.inferred_type.value,
            "confidence": self.confidence,
            "nullable": self.nullable,
        }
        if self.is_identifier_like:
            payload["is_identifier_like"] = True
        if self.date_format:
            payload["date_format"] = self.date_format
        if self.notes:
            payload["notes"] = list(self.notes)
        return payload


def _is_null_token(value: str) -> bool:
    return value.strip().lower() in _NULL_TOKENS


def _is_valid_integer(value: str) -> bool:
    stripped = value.strip()
    if not _INT_PATTERN.match(stripped):
        return False
    if _LEADING_ZERO_INT.match(stripped):
        return False
    # Very long digit sequences (>15 digits) are typically IDs/cards rather than quantities.
    digits = stripped.lstrip("+-")
    if len(digits) > 15:
        return False
    parsed = int(stripped)
    return _INT64_MIN <= parsed <= _INT64_MAX


def _is_valid_decimal(value: str) -> bool:
    stripped = value.strip()
    if not _DECIMAL_PATTERN.match(stripped):
        return False
    if _LEADING_ZERO_INT.match(stripped):
        return False
    try:
        dec = Decimal(stripped)
    except InvalidOperation:
        return False
    return dec.is_finite()


def _matches_date_formats(value: str, formats: tuple[str, ...]) -> str | None:
    stripped = value.strip()
    if formats is _ISO_DATE_FORMATS:
        if not _ISO_DATE_QUICK_RE.match(stripped):
            return None
    elif formats in (_SLASH_US_DATE_FORMATS, _SLASH_EU_DATE_FORMATS):
        if not _DMY_MDY_DATE_QUICK_RE.match(stripped):
            return None
    for fmt in formats:
        try:
            datetime.strptime(stripped, fmt)
            return fmt
        except ValueError:
            continue
    return None


def _matches_datetime(value: str) -> str | None:
    stripped = value.strip()
    if not _DATETIME_QUICK_RE.match(stripped):
        return None
    if stripped.endswith("Z"):
        candidate = stripped[:-1]
        fmt = _matches_date_formats(candidate, _DATETIME_FORMATS)
        if fmt is not None:
            return f"{fmt}Z"
    try:
        # Handle ISO-8601 offsets like +00:00 if time component is present
        if ("T" in stripped or " " in stripped) and ":" in stripped:
            datetime.fromisoformat(stripped.replace("Z", "+00:00"))
            return "ISO8601"
    except ValueError:
        pass
    return _matches_date_formats(stripped, _DATETIME_FORMATS)


def infer_column_schema(name: str, raw_values: list[str]) -> InferredColumnSchema:
    """Infer generic column type safely without business assumptions or lossy conversions."""
    notes: list[str] = []
    non_null: list[str] = []
    null_count = 0

    for raw in raw_values:
        if _is_null_token(raw):
            null_count += 1
        else:
            non_null.append(raw.strip())

    nullable = null_count > 0
    total_non_null = len(non_null)

    if total_non_null == 0:
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.UNKNOWN,
            confidence=1.0,
            nullable=True,
            notes=["All sampled values are null or empty."],
        )

    has_leading_zeros = any(_LEADING_ZERO_INT.match(v) for v in non_null)
    identifier_by_name = bool(_IDENTIFIER_NAME_PATTERN.search(name.strip()))

    if has_leading_zeros:
        notes.append("Leading zeros detected; preserved as TEXT to avoid lossy conversion.")
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.TEXT,
            confidence=0.99,
            nullable=nullable,
            is_identifier_like=True,
            notes=notes,
        )

    if identifier_by_name:
        notes.append("Identifier-like column name preserved as TEXT.")
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.TEXT,
            confidence=0.98,
            nullable=nullable,
            is_identifier_like=True,
            notes=notes,
        )

    # Evaluate scalar candidate types
    bool_matches = sum(1 for v in non_null if v.lower() in _BOOL_TOKENS)
    int_matches = sum(1 for v in non_null if _is_valid_integer(v))
    dec_matches = sum(1 for v in non_null if _is_valid_decimal(v))

    iso_date_matches = sum(1 for v in non_null if _matches_date_formats(v, _ISO_DATE_FORMATS))
    us_date_matches = sum(1 for v in non_null if _matches_date_formats(v, _SLASH_US_DATE_FORMATS))
    eu_date_matches = sum(1 for v in non_null if _matches_date_formats(v, _SLASH_EU_DATE_FORMATS))
    dt_matches = sum(1 for v in non_null if _matches_datetime(v) is not None)

    sample_penalty = 0.05 if total_non_null < 5 else 0.0
    threshold = 0.95

    if bool_matches / total_non_null >= threshold:
        conf = round(max(0.5, (bool_matches / total_non_null) - sample_penalty), 4)
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.BOOLEAN,
            confidence=conf,
            nullable=nullable,
            notes=notes,
        )

    if int_matches / total_non_null >= threshold:
        # Reject mixed numeric+text if non-trivial non-integer values exist
        if int_matches == total_non_null:
            conf = round(max(0.5, 1.0 - sample_penalty), 4)
            return InferredColumnSchema(
                name=name,
                inferred_type=InferredColumnType.INTEGER,
                confidence=conf,
                nullable=nullable,
                notes=notes,
            )

    if dec_matches / total_non_null >= threshold and dec_matches == total_non_null:
        conf = round(max(0.5, 1.0 - sample_penalty), 4)
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.DECIMAL,
            confidence=conf,
            nullable=nullable,
            notes=notes,
        )

    if iso_date_matches == total_non_null:
        conf = round(max(0.5, 1.0 - sample_penalty), 4)
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.DATE,
            confidence=conf,
            nullable=nullable,
            date_format="%Y-%m-%d",
            notes=notes,
        )

    # Check slash/dash dates and detect MM/DD vs DD/MM ambiguity safely
    if us_date_matches == total_non_null and eu_date_matches == total_non_null:
        notes.append(
            "Ambiguous date format (both MM/DD/YYYY and DD/MM/YYYY valid); preserved as TEXT."
        )
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.TEXT,
            confidence=0.65,
            nullable=nullable,
            notes=notes,
        )

    if us_date_matches == total_non_null:
        fmt = _matches_date_formats(non_null[0], _SLASH_US_DATE_FORMATS)
        conf = round(max(0.5, 0.96 - sample_penalty), 4)
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.DATE,
            confidence=conf,
            nullable=nullable,
            date_format=fmt,
            notes=notes,
        )

    if eu_date_matches == total_non_null:
        fmt = _matches_date_formats(non_null[0], _SLASH_EU_DATE_FORMATS)
        conf = round(max(0.5, 0.96 - sample_penalty), 4)
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.DATE,
            confidence=conf,
            nullable=nullable,
            date_format=fmt,
            notes=notes,
        )

    if dt_matches == total_non_null:
        conf = round(max(0.5, 0.97 - sample_penalty), 4)
        return InferredColumnSchema(
            name=name,
            inferred_type=InferredColumnType.DATETIME,
            confidence=conf,
            nullable=nullable,
            notes=notes,
        )

    # Mixed types or plain text safely fall back to TEXT
    best_numeric_ratio = max(int_matches, dec_matches, bool_matches, dt_matches) / total_non_null
    if 0.2 <= best_numeric_ratio < 1.0:
        notes.append("Mixed data types detected across rows; preserved safely as TEXT.")
        confidence = round(max(0.5, 1.0 - best_numeric_ratio), 4)
    else:
        confidence = round(max(0.85, 1.0 - sample_penalty), 4)

    return InferredColumnSchema(
        name=name,
        inferred_type=InferredColumnType.TEXT,
        confidence=confidence,
        nullable=nullable,
        notes=notes,
    )


def infer_dataset_schema(
    column_names: list[str],
    inference_columns: list[list[str]],
) -> list[InferredColumnSchema]:
    """Infer schema descriptors for every column in a dataset."""
    return [
        infer_column_schema(
            col_name, inference_columns[idx] if idx < len(inference_columns) else []
        )
        for idx, col_name in enumerate(column_names)
    ]
