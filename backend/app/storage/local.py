"""Local filesystem implementation of StorageBackend for development and single-node use."""

from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from app.core.exceptions import (
    StorageError,
    StorageObjectExistsError,
    StorageObjectNotFoundError,
    StoragePathError,
)
from app.storage.base import (
    StorageBackend,
    StorageHealthStatus,
    StorageObjectMetadata,
    validate_storage_key,
)


class LocalFilesystemStorage(StorageBackend):
    """Chunked, atomic, path-traversal-safe local filesystem storage backend."""

    def __init__(self, root_path: Path | str, *, chunk_size: int = 1024 * 1024) -> None:
        if chunk_size < 1024:
            raise ValueError("chunk_size must be at least 1024 bytes.")
        self._root = Path(root_path).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._chunk_size = chunk_size

    @property
    def backend_name(self) -> str:
        return "local"

    @property
    def root_path(self) -> Path:
        return self._root

    def _resolve_safe_path(self, key: str) -> Path:
        normalized_key = validate_storage_key(key)
        candidate = self._root.joinpath(*normalized_key.split("/"))

        # Guard against symlinks inside the storage root pointing outside root_path.
        current = self._root
        for part in normalized_key.split("/"):
            current = current / part
            if current.is_symlink():
                raise StoragePathError("Symlinks are not permitted within storage paths.")

        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(self._root) or resolved == self._root:
            raise StoragePathError("Resolved storage path escapes storage root directory.")
        return resolved

    def save_stream(
        self,
        key: str,
        stream: BinaryIO,
        *,
        content_type: str | None = None,
        overwrite: bool = False,
    ) -> StorageObjectMetadata:
        normalized_key = validate_storage_key(key)
        target_path = self._resolve_safe_path(normalized_key)

        if target_path.exists() and not overwrite:
            raise StorageObjectExistsError(
                f"Storage object '{normalized_key}' already exists and overwrite is disabled."
            )

        target_path.parent.mkdir(parents=True, exist_ok=True)

        hasher = hashlib.sha256()
        total_bytes = 0
        temp_path: Path | None = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=target_path.parent,
                prefix=".tmp_upload_",
                delete=False,
            ) as tmp_file:
                temp_path = Path(tmp_file.name)
                while True:
                    chunk = stream.read(self._chunk_size)
                    if not chunk:
                        break
                    tmp_file.write(chunk)
                    hasher.update(chunk)
                    total_bytes += len(chunk)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())

            if target_path.exists() and not overwrite:
                raise StorageObjectExistsError(
                    f"Storage object '{normalized_key}' already exists and overwrite is disabled."
                )

            os.replace(temp_path, target_path)
            temp_path = None
        except StorageError:
            raise
        except OSError as exc:
            raise StorageError(
                f"Failed to persist storage object '{normalized_key}': {exc}"
            ) from exc
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink(missing_ok=True)

        stat = target_path.stat()
        return StorageObjectMetadata(
            key=normalized_key,
            size_bytes=total_bytes,
            sha256=hasher.hexdigest(),
            created_at=datetime.fromtimestamp(stat.st_ctime, tz=UTC),
            updated_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
            content_type=content_type,
        )

    def open_stream(self, key: str) -> Iterator[bytes]:
        normalized_key = validate_storage_key(key)
        target_path = self._resolve_safe_path(normalized_key)
        if not target_path.is_file():
            raise StorageObjectNotFoundError(f"Storage object '{normalized_key}' was not found.")

        def _chunk_iterator() -> Iterator[bytes]:
            with target_path.open("rb") as handle:
                while True:
                    chunk = handle.read(self._chunk_size)
                    if not chunk:
                        break
                    yield chunk

        return _chunk_iterator()

    def exists(self, key: str) -> bool:
        target_path = self._resolve_safe_path(key)
        return target_path.is_file()

    def get_metadata(self, key: str) -> StorageObjectMetadata:
        normalized_key = validate_storage_key(key)
        target_path = self._resolve_safe_path(normalized_key)
        if not target_path.is_file():
            raise StorageObjectNotFoundError(f"Storage object '{normalized_key}' was not found.")

        hasher = hashlib.sha256()
        with target_path.open("rb") as handle:
            while True:
                chunk = handle.read(self._chunk_size)
                if not chunk:
                    break
                hasher.update(chunk)

        stat = target_path.stat()
        return StorageObjectMetadata(
            key=normalized_key,
            size_bytes=stat.st_size,
            sha256=hasher.hexdigest(),
            created_at=datetime.fromtimestamp(stat.st_ctime, tz=UTC),
            updated_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
        )

    def delete(self, key: str) -> bool:
        target_path = self._resolve_safe_path(key)
        if not target_path.is_file():
            return False
        target_path.unlink()
        return True

    def healthcheck(self) -> StorageHealthStatus:
        probe_path = self._root / f".healthcheck_{uuid.uuid4().hex}"
        try:
            if not self._root.is_dir():
                return StorageHealthStatus(
                    healthy=False,
                    backend=self.backend_name,
                    root_location=str(self._root),
                    detail="Storage root path is not a directory.",
                )
            probe_path.write_bytes(b"ok")
            content = probe_path.read_bytes()
            if content != b"ok":
                return StorageHealthStatus(
                    healthy=False,
                    backend=self.backend_name,
                    root_location=str(self._root),
                    detail="Storage read/write probe returned unexpected content.",
                )
            return StorageHealthStatus(
                healthy=True,
                backend=self.backend_name,
                root_location=str(self._root),
                detail="Local filesystem storage is writable and readable.",
            )
        except OSError:
            return StorageHealthStatus(
                healthy=False,
                backend=self.backend_name,
                root_location=str(self._root),
                detail="Storage read/write probe failed.",
            )
        finally:
            probe_path.unlink(missing_ok=True)
