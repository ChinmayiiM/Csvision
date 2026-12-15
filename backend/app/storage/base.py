"""Abstract storage backend contract and tenant-safe key validation."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO

from app.core.exceptions import StoragePathError

_WINDOWS_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_VALID_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


@dataclass(frozen=True, slots=True)
class StorageObjectMetadata:
    """Metadata describing a persisted object."""

    key: str
    size_bytes: int
    sha256: str
    created_at: datetime
    updated_at: datetime
    content_type: str | None = None


@dataclass(frozen=True, slots=True)
class StorageHealthStatus:
    """Health check result for a storage backend."""

    healthy: bool
    backend: str
    root_location: str
    detail: str | None = None


def validate_storage_key(key: str) -> str:
    """Validate and normalize a relative POSIX-style object storage key.

    Rejects empty keys, control characters, backslashes, Windows drive prefixes,
    leading slashes, and '.' / '..' traversal segments.
    """
    if not isinstance(key, str) or not key:
        raise StoragePathError("Storage key must be a non-empty string.")
    if key != key.strip():
        raise StoragePathError("Storage key must not contain leading or trailing whitespace.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
        raise StoragePathError("Storage key contains invalid control characters.")
    if "\\" in key:
        raise StoragePathError("Storage key must use forward slashes ('/').")
    if _WINDOWS_DRIVE_PREFIX.match(key):
        raise StoragePathError("Storage key must not include a drive letter.")
    if key.startswith("/"):
        raise StoragePathError("Storage key must be relative (no leading '/').")

    segments = key.split("/")
    for segment in segments:
        if not segment or segment in (".", ".."):
            raise StoragePathError("Storage key contains empty or relative traversal segments.")
        if not _VALID_SEGMENT.match(segment):
            raise StoragePathError(
                f"Storage key segment '{segment}' contains unsupported characters."
            )

    return "/".join(segments)


def build_tenant_storage_key(workspace_id: str, project_id: str, *parts: str) -> str:
    """Construct a tenant- and project-partitioned relative storage key."""
    if not parts:
        raise StoragePathError("At least one object path segment is required after project scope.")
    raw_key = "/".join(["workspaces", workspace_id, "projects", project_id, *parts])
    return validate_storage_key(raw_key)


class StorageBackend(ABC):
    """Abstract streaming interface for durable dataset and artifact storage."""

    @property
    @abstractmethod
    def backend_name(self) -> str:
        """Identifier of the storage backend implementation."""

    @abstractmethod
    def save_stream(
        self,
        key: str,
        stream: BinaryIO,
        *,
        content_type: str | None = None,
        overwrite: bool = False,
    ) -> StorageObjectMetadata:
        """Persist a binary stream in bounded memory chunks and return metadata with SHA-256."""

    @abstractmethod
    def open_stream(self, key: str) -> Iterator[bytes]:
        """Yield binary chunks from a stored object without buffering the full object in memory."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Return True when an object exists at the specified key."""

    @abstractmethod
    def get_metadata(self, key: str) -> StorageObjectMetadata:
        """Return object metadata including byte size and SHA-256 checksum."""

    @abstractmethod
    def delete(self, key: str) -> bool:
        """Delete an object if present, returning True if deleted and False if absent."""

    @abstractmethod
    def healthcheck(self) -> StorageHealthStatus:
        """Verify storage backend readiness and return health status."""
