"""Unit and bounded-memory tests for CSV-to-Parquet analytical conversion."""

from __future__ import annotations

import tracemalloc
from pathlib import Path

import duckdb
from app.services.analytical_converter import convert_csv_to_parquet
from app.services.csv_detector import inspect_and_sample_csv
from app.services.type_inference import infer_dataset_schema


def test_duckdb_converts_csv_preserving_leading_zeros_and_malicious_headers(
    tmp_path: Path,
) -> None:
    csv_file = tmp_path / "weird_headers.csv"
    csv_file.write_text(
        'order_id,"; DROP TABLE users; --",amount,dt\n'
        "00123,alpha,19.5,2025-01-10\n"
        "00124,beta,null,2025-01-11\n",
        encoding="utf-8",
    )

    inspection = inspect_and_sample_csv(csv_file)
    schema = infer_dataset_schema(inspection.column_names, inspection.inference_columns)
    res = convert_csv_to_parquet(
        csv_file,
        temp_dir=tmp_path / "tmp",
        encoding=inspection.detected_encoding,
        delimiter=inspection.detected_delimiter,
        has_header=inspection.has_header,
        schema=schema,
    )
    try:
        assert res.engine_used == "duckdb"
        assert res.row_count == 2
        conn = duckdb.connect(":memory:")
        rows = conn.read_parquet(str(res.parquet_path)).fetchall()
        conn.close()
        assert rows[0][0] == "00123"
        assert rows[0][1] == "alpha"
        assert rows[1][2] is None
    finally:
        res.parquet_path.unlink(missing_ok=True)


def test_pyarrow_chunked_fallback_handles_late_row_mixed_types(tmp_path: Path) -> None:
    csv_file = tmp_path / "late_mixed.csv"
    lines = ["item_id,qty\n"]
    # First 60 rows look strictly integer, row 61 has text beyond inference_sample_rows=50
    for idx in range(60):
        lines.append(f"ID-{idx:03d},{idx + 1}\n")
    lines.append("ID-060,not-a-number\n")
    csv_file.write_text("".join(lines), encoding="utf-8")

    inspection = inspect_and_sample_csv(csv_file, inference_sample_rows=50)
    schema = infer_dataset_schema(inspection.column_names, inspection.inference_columns)
    assert schema[1].inferred_type.value == "INTEGER"

    res = convert_csv_to_parquet(
        csv_file,
        temp_dir=tmp_path / "tmp",
        encoding=inspection.detected_encoding,
        delimiter=inspection.detected_delimiter,
        has_header=inspection.has_header,
        schema=schema,
        chunk_rows=20,
    )
    try:
        assert res.engine_used == "pyarrow_chunked"
        assert res.row_count == 61
        assert res.final_schema[1].inferred_type.value == "TEXT"
    finally:
        res.parquet_path.unlink(missing_ok=True)


def test_bounded_memory_processing_on_larger_synthetic_csv(tmp_path: Path) -> None:
    csv_file = tmp_path / "large_synthetic.csv"
    row_target = 100_000
    with csv_file.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("record_id,category,metric_val,recorded_at\n")
        for idx in range(row_target):
            handle.write(
                f"{idx:07d},cat_{idx % 12},{(idx % 500) * 1.25},2025-01-{(idx % 28) + 1:02d}\n"
            )

    file_size = csv_file.stat().st_size
    assert file_size > 3_000_000

    tracemalloc.start()
    try:
        inspection = inspect_and_sample_csv(csv_file, inference_sample_rows=1000)
        schema = infer_dataset_schema(inspection.column_names, inspection.inference_columns)
        res = convert_csv_to_parquet(
            csv_file,
            temp_dir=tmp_path / "tmp",
            encoding=inspection.detected_encoding,
            delimiter=inspection.detected_delimiter,
            has_header=inspection.has_header,
            schema=schema,
            chunk_rows=10_000,
        )
        _current, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    try:
        assert res.row_count == row_target
        # Python heap usage remains small and bounded relative to streaming pipeline
        assert peak_bytes < 50 * 1024 * 1024
    finally:
        res.parquet_path.unlink(missing_ok=True)
