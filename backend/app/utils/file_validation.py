"""Secure upload filename sanitization, magic-byte inspection, and streaming temp persistence."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from app.core.exceptions import PayloadTooLargeError, ValidationError

_ALLOWED_EXTENSIONS = frozenset({".csv"})
_CONTROL_CHARS_PATTERN = re.compile(r"[\x00-\x1f\x7f]")

_DISALLOWED_MAGIC_PREFIXES: tuple[tuple[bytes, str], ...] = (
    (b"PK\x03\x04", "ZIP/Office Open XML archive"),
    (b"PK\x05\x06", "ZIP archive"),
    (b"%PDF-", "PDF document"),
    (b"\x89PNG\r\n\x1a\n", "PNG image"),
    (b"\xff\xd8\xff", "JPEG image"),
    (b"GIF87a", "GIF image"),
    (b"GIF89a", "GIF image"),
    (b"MZ", "Windows executable"),
    (b"\x7fELF", "ELF executable"),
    (b"PAR1", "Parquet binary file"),
    (b"\x1f\x8b\x08", "GZIP archive"),
)


@dataclass(frozen=True, slots=True)
class StreamedUploadResult:
    """Metadata produced after streaming a multipart upload to an isolated temp file."""

    temp_path: Path
    original_filename: str
    size_bytes: int
    checksum_sha256: str


def sanitize_filename(raw_filename: str | None) -> str:
    """Strip directory components and unsafe characters for safe metadata display only."""
    if not raw_filename:
        raise ValidationError(
            "Uploaded file must include a filename.",
            details={"code": "MISSING_FILENAME"},
        )
    # Strip both POSIX and Windows separators regardless of server OS.
    basename = raw_filename.replace("\\", "/").split("/")[-1]
    cleaned = _CONTROL_CHARS_PATTERN.sub("", basename).strip()
    cleaned = cleaned.lstrip(".")
    if not cleaned:
        raise ValidationError(
            "Uploaded filename is invalid.",
            details={"code": "INVALID_FILENAME"},
        )
    if len(cleaned) > 255:
        stem, dot, ext = cleaned.rpartition(".")
        if dot:
            cleaned = f"{stem[: 255 - len(ext) - 1]}.{ext}"
        else:
            cleaned = cleaned[:255]
    return cleaned


def validate_csv_filename(raw_filename: str | None) -> str:
    """Validate and sanitize a CSV upload filename."""
    cleaned = sanitize_filename(raw_filename)
    _, ext = os.path.splitext(cleaned.lower())
    if ext not in _ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"Unsupported file extension '{ext or 'none'}'. Only .csv files are accepted.",
            details={"code": "UNSUPPORTED_FILE_TYPE", "filename": cleaned},
        )
    return cleaned


def validate_csv_prefix_bytes(prefix: bytes) -> None:
    """Reject binary or spoofed non-text payloads based on file content inspection."""
    if not prefix:
        raise ValidationError(
            "Uploaded CSV file is empty.",
            details={"code": "EMPTY_CSV"},
        )

    for magic, label in _DISALLOWED_MAGIC_PREFIXES:
        if prefix.startswith(magic):
            raise ValidationError(
                f"File content appears to be a {label}, not a plain-text CSV.",
                details={"code": "INVALID_FILE_CONTENT"},
            )

    if b"\x00" in prefix:
        raise ValidationError(
            "File contains binary NUL bytes and cannot be processed as CSV.",
            details={"code": "INVALID_FILE_CONTENT"},
        )


async def stream_upload_to_tempfile(
    upload_file: UploadFile,
    *,
    temp_dir: Path,
    max_bytes: int,
    chunk_size: int = 65536,
) -> StreamedUploadResult:
    """Stream an UploadFile to a secure temp file in bounded chunks, enforcing max_bytes."""
    safe_filename = validate_csv_filename(upload_file.filename)
    temp_dir.mkdir(parents=True, exist_ok=True)

    hasher = hashlib.sha256()
    total_bytes = 0
    first_chunk_checked = False
    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=temp_dir,
            prefix="csv_upload_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            while True:
                chunk = await upload_file.read(chunk_size)
                if not chunk:
                    break

                if not first_chunk_checked:
                    validate_csv_prefix_bytes(chunk[:4096])
                    first_chunk_checked = True

                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise PayloadTooLargeError(
                        f"Uploaded file exceeds maximum allowed size of {max_bytes} bytes.",
                        details={"max_bytes": max_bytes, "code": "FILE_TOO_LARGE"},
                    )

                handle.write(chunk)
                hasher.update(chunk)

        if total_bytes == 0:
            raise ValidationError(
                "Uploaded CSV file is empty.",
                details={"code": "EMPTY_CSV"},
            )

        return StreamedUploadResult(
            temp_path=temp_path,
            original_filename=safe_filename,
            size_bytes=total_bytes,
            checksum_sha256=hasher.hexdigest(),
        )
    except Exception:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink(missing_ok=True)
        raise
