"""Bounded-memory CSV-to-Parquet analytical converter using DuckDB and PyArrow."""

from __future__ import annotations

import codecs
import logging
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from app.core.exceptions import ValidationError
from app.services.type_inference import InferredColumnSchema, InferredColumnType
from app.utils.duckdb_helpers import quote_ident, quote_literal

logger = logging.getLogger(__name__)

_TYPED_NULL_TOKENS = (
    "null",
    "NULL",
    "None",
    "none",
    "NA",
    "na",
    "N/A",
    "n/a",
    "NaN",
    "nan",
)

_DUCKDB_TYPE_MAP: dict[InferredColumnType, str] = {
    InferredColumnType.INTEGER: "BIGINT",
    InferredColumnType.DECIMAL: "DOUBLE",
    InferredColumnType.BOOLEAN: "BOOLEAN",
    InferredColumnType.DATE: "DATE",
    InferredColumnType.DATETIME: "TIMESTAMP",
    InferredColumnType.TEXT: "VARCHAR",
    InferredColumnType.UNKNOWN: "VARCHAR",
}


@dataclass(frozen=True, slots=True)
class ParquetConversionResult:
    """Metadata produced after converting a validated CSV to columnar Parquet."""

    parquet_path: Path
    row_count: int
    engine_used: str
    final_schema: list[InferredColumnSchema]


def _transcode_to_utf8_stream(
    source_path: Path,
    source_encoding: str,
    temp_dir: Path,
    chunk_bytes: int = 65536,
) -> Path:
    """Stream-transcode non-UTF-8 CSV input into a temporary UTF-8 file in bounded memory."""
    decoder = codecs.getincrementaldecoder(source_encoding)(errors="strict")
    temp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="",
        dir=temp_dir,
        prefix="utf8_norm_",
        suffix=".csv",
        delete=False,
    ) as out_handle:
        utf8_path = Path(out_handle.name)
        try:
            with source_path.open("rb") as in_handle:
                while True:
                    chunk = in_handle.read(chunk_bytes)
                    if not chunk:
                        tail = decoder.decode(b"", final=True)
                        if tail:
                            out_handle.write(tail)
                        break
                    out_handle.write(decoder.decode(chunk, final=False))
        except Exception:
            utf8_path.unlink(missing_ok=True)
            raise
    return utf8_path


def _can_use_single_duckdb_date_format(
    schema: list[InferredColumnSchema],
) -> tuple[bool, str | None]:
    """Check if all inferred DATE columns share one compatible date format for DuckDB."""
    formats = {
        col.date_format
        for col in schema
        if col.inferred_type == InferredColumnType.DATE and col.date_format
    }
    if not formats:
        return True, None
    if len(formats) == 1:
        return True, next(iter(formats))
    return False, None


def _convert_via_duckdb(
    utf8_csv_path: Path,
    parquet_path: Path,
    *,
    delimiter: str,
    has_header: bool,
    schema: list[InferredColumnSchema],
    duckdb_temp_dir: Path,
) -> int:
    """Convert CSV to ZSTD Parquet using DuckDB's out-of-core Relational API."""
    can_single_fmt, date_fmt = _can_use_single_duckdb_date_format(schema)
    if not can_single_fmt:
        raise ValueError("Multiple distinct date formats require chunked PyArrow fallback.")

    col_names = [col.name for col in schema]

    conn = duckdb.connect(":memory:")
    try:
        conn.execute("SET memory_limit='256MB'")
        conn.execute("SET threads=2")
        conn.execute("SET temp_directory=?", [str(duckdb_temp_dir)])

        # Read as raw VARCHAR with only unquoted empty fields mapped to SQL NULL.
        # Quoted empty strings ("") remain '', and literal tokens like "NULL" or
        # "N/A" remain intact in TEXT columns until explicit user cleaning.
        read_kwargs: dict[str, object] = {
            "header": has_header,
            "delimiter": delimiter,
            "quotechar": '"',
            "escapechar": '"',
            "all_varchar": True,
            "na_values": [""],
            "allow_quoted_nulls": False,
        }
        if not has_header:
            read_kwargs["names"] = col_names

        relation = conn.read_csv(str(utf8_csv_path), **read_kwargs)

        null_tok_sql = ", ".join(quote_literal(tok) for tok in _TYPED_NULL_TOKENS)
        projections: list[str] = []
        for idx, col in enumerate(schema):
            src_name = relation.columns[idx] if idx < len(relation.columns) else col.name
            src_q = quote_ident(src_name)
            out_q = quote_ident(col.name)
            target_duck = _DUCKDB_TYPE_MAP[col.inferred_type]

            if target_duck == "VARCHAR":
                projections.append(src_q if src_q == out_q else f"{src_q} AS {out_q}")
                continue

            is_null_expr = f"{src_q} IS NULL OR TRIM({src_q}) IN ({null_tok_sql})"
            trimmed = f"TRIM({src_q})"
            if target_duck == "DATE" and date_fmt and date_fmt not in ("%Y-%m-%d", "%Y/%m/%d"):
                cast_expr = f"CAST(strptime({trimmed}, {quote_literal(date_fmt)}) AS DATE)"
            else:
                cast_expr = f"CAST({trimmed} AS {target_duck})"

            projections.append(
                f"CASE WHEN {is_null_expr} THEN NULL ELSE {cast_expr} END AS {out_q}"
            )

        typed_relation = relation.project(", ".join(projections))
        typed_relation.to_parquet(str(parquet_path), compression="zstd")
        count_rows = conn.read_parquet(str(parquet_path)).count("*").limit(1).fetchall()
        return int(count_rows[0][0]) if count_rows else 0
    finally:
        conn.close()


def _convert_via_chunked_pyarrow(
    utf8_csv_path: Path,
    parquet_path: Path,
    *,
    delimiter: str,
    has_header: bool,
    schema: list[InferredColumnSchema],
    chunk_rows: int,
) -> tuple[int, list[InferredColumnSchema]]:
    """Fallback bounded-memory conversion via chunked Pandas + PyArrow ParquetWriter."""
    col_names = [col.name for col in schema]
    fallback_schema = [
        InferredColumnSchema(
            name=col.name,
            inferred_type=InferredColumnType.TEXT
            if col.inferred_type not in (InferredColumnType.TEXT, InferredColumnType.UNKNOWN)
            else col.inferred_type,
            confidence=col.confidence
            if col.inferred_type in (InferredColumnType.TEXT, InferredColumnType.UNKNOWN)
            else 0.8,
            nullable=col.nullable,
            is_identifier_like=col.is_identifier_like,
            notes=[
                *col.notes,
                *(
                    ["Preserved as TEXT in Parquet due to mixed/late-row format variance."]
                    if col.inferred_type
                    not in (InferredColumnType.TEXT, InferredColumnType.UNKNOWN)
                    else []
                ),
            ],
        )
        for col in schema
    ]
    arrow_schema = pa.schema([pa.field(name, pa.string()) for name in col_names])

    total_rows = 0
    writer: pq.ParquetWriter | None = None
    try:
        writer = pq.ParquetWriter(str(parquet_path), arrow_schema, compression="zstd")
        reader = pd.read_csv(
            utf8_csv_path,
            sep=delimiter,
            header=0 if has_header else None,
            names=None if has_header else col_names,
            dtype=str,
            keep_default_na=False,
            chunksize=chunk_rows,
            encoding="utf-8",
            quotechar='"',
            doublequote=True,
        )
        for chunk_df in reader:
            chunk_df.columns = col_names
            arrays = [pa.array(chunk_df[name].tolist(), type=pa.string()) for name in col_names]
            table = pa.Table.from_arrays(arrays, schema=arrow_schema)
            writer.write_table(table)
            total_rows += len(chunk_df)
    finally:
        if writer is not None:
            writer.close()

    return total_rows, fallback_schema


def convert_csv_to_parquet(
    csv_path: Path,
    *,
    temp_dir: Path,
    encoding: str,
    delimiter: str,
    has_header: bool,
    schema: list[InferredColumnSchema],
    chunk_rows: int = 10_000,
) -> ParquetConversionResult:
    """Convert a validated CSV into a columnar Parquet file in bounded memory."""
    temp_dir.mkdir(parents=True, exist_ok=True)
    transcoded_path: Path | None = None
    parquet_path = temp_dir / f"analytical_{uuid.uuid4().hex}.parquet"
    duckdb_spill_dir = Path(tempfile.mkdtemp(dir=temp_dir, prefix="duckdb_spill_"))

    try:
        if encoding != "utf-8":
            transcoded_path = _transcode_to_utf8_stream(csv_path, encoding, temp_dir)
            effective_csv = transcoded_path
        else:
            effective_csv = csv_path

        try:
            row_count = _convert_via_duckdb(
                effective_csv,
                parquet_path,
                delimiter=delimiter,
                has_header=has_header,
                schema=schema,
                duckdb_temp_dir=duckdb_spill_dir,
            )
            return ParquetConversionResult(
                parquet_path=parquet_path,
                row_count=row_count,
                engine_used="duckdb",
                final_schema=schema,
            )
        except (duckdb.Error, ValueError) as exc:
            logger.info(
                "DuckDB strict conversion fell back to chunked PyArrow writer: %s",
                exc,
            )
            parquet_path.unlink(missing_ok=True)
            row_count, adjusted_schema = _convert_via_chunked_pyarrow(
                effective_csv,
                parquet_path,
                delimiter=delimiter,
                has_header=has_header,
                schema=schema,
                chunk_rows=chunk_rows,
            )
            return ParquetConversionResult(
                parquet_path=parquet_path,
                row_count=row_count,
                engine_used="pyarrow_chunked",
                final_schema=adjusted_schema,
            )
    except Exception as exc:
        parquet_path.unlink(missing_ok=True)
        raise ValidationError(
            "Unable to convert CSV into analytical Parquet representation.",
            details={"code": "PARQUET_CONVERSION_FAILED", "reason": str(exc)},
        ) from exc
    finally:
        if transcoded_path is not None and transcoded_path.exists():
            transcoded_path.unlink(missing_ok=True)
        shutil.rmtree(duckdb_spill_dir, ignore_errors=True)
