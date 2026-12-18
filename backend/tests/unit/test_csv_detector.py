"""Unit tests for generic CSV encoding, delimiter, header, quoting, and validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.core.exceptions import ValidationError
from app.services.csv_detector import inspect_and_sample_csv


def test_detects_utf8_bom_and_unicode_values(tmp_path: Path) -> None:
    csv_file = tmp_path / "bom.csv"
    csv_file.write_bytes(
        "\ufeffemployee_id,full_name,department\nE01,José García,Engineering\n".encode()
    )
    # Write explicitly with utf-8-sig bytes
    csv_file.write_bytes(
        b"\xef\xbb\xbfemployee_id,full_name,department\nE01,Jos\xc3\xa9 Garc\xc3\xada,Ops\n"
    )

    result = inspect_and_sample_csv(csv_file)
    assert result.is_valid is True
    assert result.detected_encoding == "utf-8-sig"
    assert result.detected_delimiter == ","
    assert result.has_header is True
    assert result.column_names == ["employee_id", "full_name", "department"]
    assert result.sample_rows[0]["full_name"] == "José García"


def test_detects_cp1252_encoding_safely(tmp_path: Path) -> None:
    csv_file = tmp_path / "win1252.csv"
    content = "item_code,label,unit_price\nA1,Café €uro,12.50\n"
    csv_file.write_bytes(content.encode("cp1252"))

    result = inspect_and_sample_csv(csv_file)
    assert result.is_valid is True
    assert result.detected_encoding == "cp1252"
    assert result.sample_rows[0]["label"] == "Café €uro"


def test_rejects_undetectable_or_corrupt_encoding(tmp_path: Path) -> None:
    csv_file = tmp_path / "corrupt.csv"
    # Contains undefined CP1252 bytes (0x81, 0x8d) AND invalid UTF-8 sequences
    csv_file.write_bytes(b"col_a,col_b\n\xff\x81\x8d,bad\n")

    with pytest.raises(ValidationError, match="encoding"):
        inspect_and_sample_csv(csv_file)


@pytest.mark.parametrize(
    ("delim", "raw_text"),
    [
        (";", "sku;warehouse;qty\nSKU-1;North;42\nSKU-2;South;17\n"),
        ("\t", "patient_id\tvisit_date\tbp_sys\nP10\t2025-01-12\t120\n"),
        ("|", "sensor_id|reading|unit\nS-01|98.6|F\nS-02|99.1|F\n"),
    ],
)
def test_detects_semicolon_tab_and_pipe_delimiters(
    tmp_path: Path, delim: str, raw_text: str
) -> None:
    csv_file = tmp_path / "delim.csv"
    csv_file.write_text(raw_text, encoding="utf-8")

    result = inspect_and_sample_csv(csv_file)
    assert result.is_valid is True
    assert result.detected_delimiter == delim
    assert result.column_count == 3


def test_supports_quoted_fields_escaped_quotes_and_embedded_newlines(tmp_path: Path) -> None:
    csv_file = tmp_path / "quoted.csv"
    csv_file.write_text(
        "ticket_id,notes,tags\n"
        'T-1,"Line one\nLine ""two"", with comma","ops,urgent"\n'
        'T-2,"Simple note","normal"\n',
        encoding="utf-8",
        newline="\n",
    )

    result = inspect_and_sample_csv(csv_file)
    assert result.is_valid is True
    assert result.row_count == 2
    assert result.sample_rows[0]["notes"] == 'Line one\nLine "two", with comma'
    assert result.sample_rows[0]["tags"] == "ops,urgent"


def test_detects_headerless_csv_without_dropping_first_data_row(tmp_path: Path) -> None:
    csv_file = tmp_path / "no_header.csv"
    csv_file.write_text(
        "1001,2025-01-15,42.50,true\n1002,2025-01-16,18.25,false\n",
        encoding="utf-8",
    )

    result = inspect_and_sample_csv(csv_file)
    assert result.is_valid is True
    assert result.has_header is False
    assert result.column_names == ["column_1", "column_2", "column_3", "column_4"]
    assert result.row_count == 2
    assert any(w.code == "NO_HEADER_DETECTED" for w in result.warnings)


def test_flags_empty_header_only_blank_duplicate_and_malformed_rows(tmp_path: Path) -> None:
    header_only = tmp_path / "header_only.csv"
    header_only.write_text("col_a,col_b\n", encoding="utf-8")
    res_header_only = inspect_and_sample_csv(header_only)
    assert res_header_only.is_valid is False
    assert any(e.code == "HEADER_ONLY_CSV" for e in res_header_only.errors)

    dup_blank = tmp_path / "dup_blank.csv"
    dup_blank.write_text("id,,ID\n1,a,b\n", encoding="utf-8")
    res_dup_blank = inspect_and_sample_csv(dup_blank)
    assert res_dup_blank.is_valid is False
    codes = {e.code for e in res_dup_blank.errors}
    assert "BLANK_COLUMN_NAME" in codes
    assert "DUPLICATE_COLUMN_NAME" in codes

    inconsistent = tmp_path / "inconsistent.csv"
    inconsistent.write_text("a,b,c\n1,2,3\n4,5\n", encoding="utf-8")
    res_inc = inspect_and_sample_csv(inconsistent)
    assert res_inc.is_valid is False
    assert any(e.code == "INCONSISTENT_COLUMN_COUNT" for e in res_inc.errors)

    unclosed_quote = tmp_path / "unclosed.csv"
    unclosed_quote.write_text('a,b\n1,"unclosed\n', encoding="utf-8")
    res_unclosed = inspect_and_sample_csv(unclosed_quote)
    assert res_unclosed.is_valid is False
    assert any(e.code in ("MALFORMED_CSV", "HEADER_ONLY_CSV") for e in res_unclosed.errors)


def test_enforces_row_and_column_limits(tmp_path: Path) -> None:
    csv_file = tmp_path / "limits.csv"
    csv_file.write_text("a,b,c\n1,2,3\n4,5,6\n7,8,9\n", encoding="utf-8")

    too_many_rows = inspect_and_sample_csv(csv_file, max_rows=2)
    assert too_many_rows.is_valid is False
    assert any(e.code == "TOO_MANY_ROWS" for e in too_many_rows.errors)

    too_many_cols = inspect_and_sample_csv(csv_file, max_columns=2)
    assert too_many_cols.is_valid is False
    assert any(e.code == "TOO_MANY_COLUMNS" for e in too_many_cols.errors)
