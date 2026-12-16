"""Shared sanitization, formula-injection defense, filename & sheet helpers for exports."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

_SPREADSHEET_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")
_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_UNSAFE_SHEET_CHARS = re.compile(r"[:\\/?*\[\]]+")


def sanitize_spreadsheet_text(value: str) -> str:
    """Neutralize spreadsheet formula triggers safely without altering normal strings."""
    if not value:
        return value
    stripped = value.lstrip(" \t\r\n")
    if value[0] in _SPREADSHEET_TRIGGERS or (stripped and stripped[0] in ("=", "+", "-", "@")):
        return f"'{value}"
    return value


def format_csv_cell(value: Any) -> str:
    """Format a Python/DuckDB scalar for safe RFC-4180 CSV emission."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        return str(value)
    if isinstance(value, Decimal):
        if value.is_nan() or value.is_infinite():
            return ""
        return format(value, "f") if abs(value) < Decimal("1e18") else str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict | list):
        return sanitize_spreadsheet_text(json.dumps(value, default=str))
    return sanitize_spreadsheet_text(str(value))


def normalize_xlsx_cell_value(value: Any) -> tuple[Any, str | None, bool]:
    """Return `(value_for_openpyxl, number_format, force_string)` preserving types & safety."""
    if value is None:
        return None, None, False
    if isinstance(value, bool):
        return value, None, False
    if isinstance(value, int):
        return value, "#,##0", False
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None, None, False
        return value, "#,##0.00", False
    if isinstance(value, Decimal):
        if value.is_nan() or value.is_infinite():
            return None, None, False
        fval = float(value)
        if math.isnan(fval) or math.isinf(fval):
            return sanitize_spreadsheet_text(str(value)), "@", True
        return fval, "#,##0.00", False
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value, "yyyy-mm-dd hh:mm:ss", False
    if isinstance(value, date):
        return value, "yyyy-mm-dd", False
    if isinstance(value, dict | list):
        return sanitize_spreadsheet_text(json.dumps(value, default=str)), "@", True
    text_val = sanitize_spreadsheet_text(str(value))
    return text_val, "@", True


def safe_download_filename(title: str | None, fallback: str, ext: str) -> str:
    """Build a safe Content-Disposition filename stripped of path/header characters."""
    raw = (title or fallback).replace("\\", "/").rsplit("/", 1)[-1].strip()
    lower = raw.lower()
    for known in (".csv", ".xlsx", ".pdf"):
        if lower.endswith(known):
            raw = raw[: -len(known)]
            break
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", raw).strip("._-")
    if not cleaned:
        cleaned = fallback
    cleaned = cleaned[:100]
    ext_clean = ext.lstrip(".").lower()
    return f"{cleaned}.{ext_clean}"


def unique_sheet_name(title: str, seen_lower: set[str]) -> str:
    """Sanitize and deduplicate an Excel worksheet title within Excel's 31-char cap."""
    cleaned = _UNSAFE_SHEET_CHARS.sub(" ", (title or "Sheet").strip())
    cleaned = " ".join(cleaned.split()) or "Sheet"
    base = cleaned[:31]
    candidate = base
    idx = 2
    while candidate.lower() in seen_lower:
        suffix = f" ({idx})"
        candidate = f"{cleaned[: 31 - len(suffix)]}{suffix}"
        idx += 1
    seen_lower.add(candidate.lower())
    return candidate


def canonical_config_hash(payload: dict[str, Any]) -> str:
    """Compute stable SHA-256 hex digest of a canonicalized configuration dict."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def compute_file_sha256_and_size(path: Path) -> tuple[str, int]:
    """Compute SHA-256 checksum and byte size without loading the file into RAM."""
    hasher = hashlib.sha256()
    total = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
            total += len(chunk)
    return hasher.hexdigest(), total
