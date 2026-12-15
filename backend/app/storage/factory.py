"""Storage backend factory resolved from application settings."""

from __future__ import annotations

from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigurationError
from app.storage.base import StorageBackend
from app.storage.local import LocalFilesystemStorage


def get_storage_backend(settings: Settings | None = None) -> StorageBackend:
    """Instantiate the configured storage backend."""
    active_settings = settings or get_settings()

    if active_settings.STORAGE_BACKEND == "local":
        return LocalFilesystemStorage(
            root_path=active_settings.LOCAL_STORAGE_PATH,
            chunk_size=active_settings.STORAGE_CHUNK_SIZE_BYTES,
        )

    raise ConfigurationError(
        "Object storage backend is not yet configured in Phase 1; use STORAGE_BACKEND=local.",
        details={"configured_backend": active_settings.STORAGE_BACKEND},
    )
