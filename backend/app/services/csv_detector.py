"""Generic CSV encoding, delimiter, header, quoting, and structural detection engine."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.core.exceptions import ValidationError

SUPPORTED_DELIMITERS: tuple[str, ...] = (",", ";", "\t", "|")
ALLOWED_ENCODINGS: dict[str, str] = {
    "utf-8": "utf-8",
    "utf8": "utf-8",
    "utf-8-sig": "utf-8-sig",
    "utf8-sig": "utf-8-sig",
    "utf-8-bom": "utf-8-sig",
    "cp1252": "cp1252",
    "windows-1252": "cp1252",
    "latin-1": "latin-1",
    "latin1": "latin-1",
    "iso-8859-1": "latin-1",
}

_UNDEFINED_CP1252_BYTES = frozenset({0x81, 0x8D, 0x8F, 0x90, 0x9D})
_INT_PATTERN = re.compile(r"^[+-]?[0-9]+$")
_FLOAT_PATTERN = re.compile(r"^[+-]?(?:[0-9]+\.[0-9]+|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_ISO_DATE_PATTERN = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[T ]\d{1,2}:\d{2}.*)?$")
_SLASH_DATE_PATTERN = re.compile(r"^\d{1,2}[-/]\d{1,2}[-/]\d{2,4}$")
_BOOL_LITERALS = frozenset({"true", "false", "yes", "no"})


@dataclass(frozen=True, slots=True)
class CsvDiagnostic:
    """Structured parsing warning or validation error."""

    code: str
    message: str
    row_number: int | None = None
    column_name: str | None = None


@dataclass(slots=True)
class CsvInspectionResult:
    """Complete result of CSV format detection, structural validation, and bounded sampling."""

    detected_encoding: str
    detected_delimiter: str
    has_header: bool
    column_names: list[str]
    column_count: int
    row_count: int
    sample_rows: list[dict[str, str]]
    inference_columns: list[list[str]]
    warnings: list[CsvDiagnostic] = field(default_factory=list)
    errors: list[CsvDiagnostic] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0


def _decode_utf8_prefix_safely(sample: bytes, encoding: str) -> str | None:
    """Decode a bounded byte sample as UTF-8, tolerating up to 3 truncated trailing bytes."""
    for trim in range(0, min(4, len(sample)) + 1):
        chunk = sample if trim == 0 else sample[:-trim]
        if not chunk:
            break
        try:
            return chunk.decode(encoding, errors="strict")
        except UnicodeDecodeError as exc:
            # Only retry trimming if the error occurred right at the buffer boundary.
            if exc.end < len(sample) - 3:
                return None
    return None


def _is_plausible_cp1252(sample: bytes) -> bool:
    """Check whether raw bytes are safe, printable CP1252 text without undefined control bytes."""
    if b"\x00" in sample:
        return False
    for byte in sample:
        if byte in _UNDEFINED_CP1252_BYTES:
            return False
        if byte < 0x20 and byte not in (0x09, 0x0A, 0x0D):
            return False
        if byte == 0x7F:
            return False
    try:
        sample.decode("cp1252", errors="strict")
    except UnicodeDecodeError:
        return False
    return True


def normalize_encoding_name(raw_encoding: str) -> str:
    """Validate and canonicalize an explicit character encoding name."""
    key = raw_encoding.strip().lower()
    if key not in ALLOWED_ENCODINGS:
        raise ValidationError(
            f"Unsupported encoding '{raw_encoding}'. Allowed: utf-8, utf-8-sig, cp1252, latin-1.",
            details={"code": "UNSUPPORTED_ENCODING", "encoding": raw_encoding},
        )
    return ALLOWED_ENCODINGS[key]


def normalize_delimiter(raw_delimiter: str) -> str:
    """Normalize an explicit delimiter override (supports '\\t' escape notation)."""
    if raw_delimiter == "\\t":
        return "\t"
    if raw_delimiter not in SUPPORTED_DELIMITERS:
        raise ValidationError(
            "Unsupported delimiter. Allowed delimiters: ',', ';', '\\t', '|'.",
            details={"code": "UNSUPPORTED_DELIMITER"},
        )
    return raw_delimiter


def detect_encoding(
    file_path: Path,
    *,
    explicit_encoding: str | None = None,
    sample_size: int = 262_144,
) -> str:
    """Detect CSV character encoding safely without silent character corruption."""
    with file_path.open("rb") as handle:
        sample = handle.read(sample_size)

    if not sample:
        raise ValidationError("Uploaded CSV file is empty.", details={"code": "EMPTY_CSV"})

    if explicit_encoding is not None:
        canonical = normalize_encoding_name(explicit_encoding)
        if canonical in ("utf-8", "utf-8-sig"):
            if _decode_utf8_prefix_safely(sample, canonical) is None:
                raise ValidationError(
                    f"File content is not valid {canonical}.",
                    details={"code": "INVALID_ENCODING", "encoding": canonical},
                )
        else:
            try:
                sample.decode(canonical, errors="strict")
            except UnicodeDecodeError as exc:
                raise ValidationError(
                    f"File content cannot be decoded with encoding '{canonical}'.",
                    details={"code": "INVALID_ENCODING", "encoding": canonical},
                ) from exc
        return canonical

    if sample.startswith(b"\xef\xbb\xbf"):
        if _decode_utf8_prefix_safely(sample, "utf-8-sig") is not None:
            return "utf-8-sig"
        raise ValidationError(
            "File starts with a UTF-8 BOM but contains invalid UTF-8 byte sequences.",
            details={"code": "INVALID_ENCODING"},
        )

    if _decode_utf8_prefix_safely(sample, "utf-8") is not None:
        return "utf-8"

    if _is_plausible_cp1252(sample):
        return "cp1252"

    raise ValidationError(
        "Unable to reliably detect CSV character encoding without data corruption. "
        "Please specify an explicit encoding (e.g., utf-8 or cp1252).",
        details={"code": "INVALID_ENCODING"},
    )


def _read_sample_text(file_path: Path, encoding: str, max_bytes: int = 131_072) -> str:
    """Read a bounded text prefix strictly using the resolved encoding."""
    with file_path.open("rb") as handle:
        raw = handle.read(max_bytes)

    if encoding in ("utf-8", "utf-8-sig"):
        decoded = _decode_utf8_prefix_safely(raw, encoding)
        if decoded is None:
            raise ValidationError(
                f"File contains invalid {encoding} bytes.",
                details={"code": "INVALID_ENCODING"},
            )
        return decoded

    try:
        return raw.decode(encoding, errors="strict")
    except UnicodeDecodeError as exc:
        raise ValidationError(
            f"File contains bytes incompatible with {encoding}.",
            details={"code": "INVALID_ENCODING"},
        ) from exc


def _parse_sample_rows(sample_text: str, delimiter: str, max_rows: int = 50) -> list[list[str]]:
    """Parse up to max_rows records using RFC-4180 quote-aware csv.reader."""
    rows: list[list[str]] = []
    reader = csv.reader(
        io.StringIO(sample_text, newline=""),
        delimiter=delimiter,
        quotechar='"',
        doublequote=True,
    )
    try:
        for row in reader:
            if not row:
                continue
            rows.append(row)
            if len(rows) >= max_rows:
                break
    except csv.Error:
        return rows
    return rows


def detect_delimiter(
    sample_text: str,
    *,
    explicit_delimiter: str | None = None,
) -> tuple[str, list[CsvDiagnostic]]:
    """Detect the CSV field delimiter across comma, semicolon, tab, and pipe."""
    if explicit_delimiter is not None:
        return normalize_delimiter(explicit_delimiter), []

    candidates: list[tuple[int, int, int, int, str]] = []
    for priority, delim in enumerate(SUPPORTED_DELIMITERS):
        parsed = _parse_sample_rows(sample_text, delim, max_rows=50)
        if not parsed:
            continue
        widths = [len(row) for row in parsed]
        max_width = max(widths)
        min_width = min(widths)
        consistent = 1 if (min_width == max_width and max_width >= 2) else 0
        # Score prioritizes: consistent multi-column -> multi-column -> width -> standard priority
        multi_col = 1 if max_width >= 2 else 0
        # Check how many rows share the modal column width
        modal_width = max(set(widths), key=widths.count)
        modal_matches = sum(1 for w in widths if w == modal_width)
        candidates.append(
            (consistent, multi_col, modal_matches, modal_width, -priority, delim)  # type: ignore[arg-type]
        )

    if candidates:
        candidates.sort(reverse=True)
        best = candidates[0]
        chosen_delim = best[5]  # type: ignore[index]
        best_multi = best[1]
        if best_multi == 1:
            return chosen_delim, []

    return ",", [
        CsvDiagnostic(
            code="SINGLE_COLUMN_OR_DEFAULT_DELIMITER",
            message="No multi-column delimiter detected; defaulted to comma (',').",
        )
    ]


def _looks_like_data_token(value: str) -> bool:
    """Return True if a cell string resembles typed scalar data rather than a column header."""
    stripped = value.strip()
    if not stripped:
        return False
    lowered = stripped.lower()
    if lowered in _BOOL_LITERALS:
        return True
    if _INT_PATTERN.match(stripped) or _FLOAT_PATTERN.match(stripped):
        return True
    if _ISO_DATE_PATTERN.match(stripped) or _SLASH_DATE_PATTERN.match(stripped):
        return True
    return False


def detect_header(
    sample_rows: list[list[str]],
    *,
    explicit_has_header: bool | None = None,
) -> tuple[bool, list[CsvDiagnostic]]:
    """Detect whether the first row is a header row or data row."""
    if explicit_has_header is not None:
        return explicit_has_header, []

    if not sample_rows:
        return True, []

    first_row = sample_rows[0]
    if len(sample_rows) == 1:
        # Single row: treat scalar-looking row as data unless text headers.
        data_like_count = sum(1 for cell in first_row if _looks_like_data_token(cell))
        if data_like_count > 0 and data_like_count == len(first_row):
            return False, [
                CsvDiagnostic(
                    code="NO_HEADER_DETECTED",
                    message=(
                        "Single row appears to contain data values rather than column headers; "
                        "synthetic column names were assigned."
                    ),
                )
            ]
        return True, []

    data_rows = sample_rows[1:]
    first_data_like = sum(1 for cell in first_row if _looks_like_data_token(cell))
    first_has_blank = any(not cell.strip() for cell in first_row)

    # Check if row 0 contains distinct non-data labels while subsequent rows contain typed data.
    if first_data_like == 0 and not first_has_blank:
        normalized = [cell.strip().lower() for cell in first_row]
        if len(set(normalized)) == len(normalized):
            return True, []

    # Check if row 0 matches the data-type profile of rows 1..N (strong signal of headerless CSV).
    if first_data_like > 0:
        col_count = len(first_row)
        matching_data_cols = 0
        for col_idx in range(col_count):
            row0_is_data = _looks_like_data_token(first_row[col_idx])
            subsequent_data = sum(
                1 for r in data_rows if col_idx < len(r) and _looks_like_data_token(r[col_idx])
            )
            if row0_is_data and subsequent_data > 0:
                matching_data_cols += 1
        if matching_data_cols > 0:
            return False, [
                CsvDiagnostic(
                    code="NO_HEADER_DETECTED",
                    message=(
                        "First row appears to contain data values rather than headers; "
                        "synthetic column names (column_1..N) were assigned."
                    ),
                )
            ]

    return True, []


def inspect_and_sample_csv(
    file_path: Path,
    *,
    explicit_encoding: str | None = None,
    explicit_delimiter: str | None = None,
    explicit_has_header: bool | None = None,
    max_rows: int = 500_000,
    max_columns: int = 500,
    sample_rows: int = 20,
    inference_sample_rows: int = 5_000,
) -> CsvInspectionResult:
    """Stream the CSV file to detect format, validate structure, and capture bounded samples."""
    encoding = detect_encoding(file_path, explicit_encoding=explicit_encoding)
    sample_text = _read_sample_text(file_path, encoding)
    delimiter, delim_warnings = detect_delimiter(sample_text, explicit_delimiter=explicit_delimiter)

    preview_parsed = _parse_sample_rows(sample_text, delimiter, max_rows=30)
    has_header, header_warnings = detect_header(
        preview_parsed, explicit_has_header=explicit_has_header
    )

    warnings: list[CsvDiagnostic] = [*delim_warnings, *header_warnings]
    errors: list[CsvDiagnostic] = []

    column_names: list[str] = []
    column_count = 0
    data_row_count = 0
    sampled_dicts: list[dict[str, str]] = []
    inference_columns: list[list[str]] = []

    try:
        with file_path.open("r", encoding=encoding, newline="", errors="strict") as handle:
            reader = csv.reader(
                handle,
                delimiter=delimiter,
                quotechar='"',
                doublequote=True,
                strict=True,
            )
            raw_row_index = 0
            for raw_row in reader:
                raw_row_index += 1
                # Ignore completely empty lines at EOF or blank separators only if 0 tokens.
                if not raw_row:
                    continue

                if column_count == 0:
                    column_count = len(raw_row)
                    if column_count > max_columns:
                        errors.append(
                            CsvDiagnostic(
                                code="TOO_MANY_COLUMNS",
                                message=(
                                    f"CSV has {column_count} columns, exceeding maximum limit "
                                    f"of {max_columns}."
                                ),
                                row_number=raw_row_index,
                            )
                        )
                        break

                    if has_header:
                        seen_names: dict[str, int] = {}
                        for col_idx, raw_name in enumerate(raw_row):
                            cleaned_col = raw_name.strip()
                            if not cleaned_col:
                                errors.append(
                                    CsvDiagnostic(
                                        code="BLANK_COLUMN_NAME",
                                        message=f"Blank header name at column index {col_idx + 1}.",
                                        row_number=raw_row_index,
                                    )
                                )
                                cleaned_col = f"column_{col_idx + 1}"
                            lower_key = cleaned_col.lower()
                            if lower_key in seen_names:
                                errors.append(
                                    CsvDiagnostic(
                                        code="DUPLICATE_COLUMN_NAME",
                                        message=(
                                            f"Duplicate column name '{cleaned_col}' "
                                            f"(first seen at column {seen_names[lower_key]})."
                                        ),
                                        row_number=raw_row_index,
                                        column_name=cleaned_col,
                                    )
                                )
                            else:
                                seen_names[lower_key] = col_idx + 1
                            column_names.append(cleaned_col)
                        inference_columns = [[] for _ in range(column_count)]
                        continue

                    column_names = [f"column_{idx + 1}" for idx in range(column_count)]
                    inference_columns = [[] for _ in range(column_count)]

                # Data row processing
                if len(raw_row) != column_count:
                    errors.append(
                        CsvDiagnostic(
                            code="INCONSISTENT_COLUMN_COUNT",
                            message=(
                                f"Row {raw_row_index} has {len(raw_row)} column(s), "
                                f"expected {column_count}."
                            ),
                            row_number=raw_row_index,
                        )
                    )
                    if len(errors) >= 10:
                        break
                    continue

                data_row_count += 1
                if data_row_count > max_rows:
                    errors.append(
                        CsvDiagnostic(
                            code="TOO_MANY_ROWS",
                            message=f"CSV exceeds maximum allowed row count of {max_rows}.",
                            row_number=raw_row_index,
                        )
                    )
                    break

                if len(sampled_dicts) < sample_rows:
                    sampled_dicts.append(
                        {column_names[idx]: raw_row[idx] for idx in range(column_count)}
                    )

                if data_row_count <= inference_sample_rows:
                    for idx in range(column_count):
                        inference_columns[idx].append(raw_row[idx])

    except UnicodeDecodeError as exc:
        errors.append(
            CsvDiagnostic(
                code="INVALID_ENCODING",
                message=(
                    f"Character decoding failed at byte offset {exc.start} using '{encoding}'."
                ),
            )
        )
    except csv.Error as exc:
        errors.append(
            CsvDiagnostic(
                code="MALFORMED_CSV",
                message=f"Malformed CSV syntax: {exc}",
            )
        )

    if column_count == 0 and not errors:
        errors.append(
            CsvDiagnostic(
                code="EMPTY_CSV",
                message="CSV file contains no rows.",
            )
        )
    elif has_header and data_row_count == 0 and not errors:
        errors.append(
            CsvDiagnostic(
                code="HEADER_ONLY_CSV",
                message="CSV file contains headers only and zero data rows.",
            )
        )

    return CsvInspectionResult(
        detected_encoding=encoding,
        detected_delimiter=delimiter,
        has_header=has_header,
        column_names=column_names,
        column_count=column_count,
        row_count=data_row_count,
        sample_rows=sampled_dicts,
        inference_columns=inference_columns,
        warnings=warnings,
        errors=errors,
    )
