"""Storage abstraction layer supporting local filesystem and future object storage."""

from app.storage.base import (
    StorageBackend,
    StorageHealthStatus,
    StorageObjectMetadata,
    build_tenant_storage_key,
    validate_storage_key,
)
from app.storage.factory import get_storage_backend
from app.storage.local import LocalFilesystemStorage

__all__ = [
    "LocalFilesystemStorage",
    "StorageBackend",
    "StorageHealthStatus",
    "StorageObjectMetadata",
    "build_tenant_storage_key",
    "get_storage_backend",
    "validate_storage_key",
]
