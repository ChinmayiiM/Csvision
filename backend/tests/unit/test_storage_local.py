"""Unit tests for streaming storage abstraction and local filesystem containment."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest
from app.core.config import Settings
from app.core.exceptions import (
    ConfigurationError,
    StorageObjectExistsError,
    StorageObjectNotFoundError,
    StoragePathError,
)
from app.storage.base import build_tenant_storage_key, validate_storage_key
from app.storage.factory import get_storage_backend
from app.storage.local import LocalFilesystemStorage


def test_save_and_open_stream_chunked_integrity(isolated_storage_dir: Path) -> None:
    storage = LocalFilesystemStorage(isolated_storage_dir, chunk_size=1024)
    payload = (b"col_a,col_b,col_c\n" * 400) + b"end,1,2\n"
    expected_sha = hashlib.sha256(payload).hexdigest()

    key = build_tenant_storage_key("ws-123", "proj-456", "raw", "upload.csv")
    meta = storage.save_stream(key, io.BytesIO(payload), content_type="text/csv")

    assert meta.key == "workspaces/ws-123/projects/proj-456/raw/upload.csv"
    assert meta.size_bytes == len(payload)
    assert meta.sha256 == expected_sha
    assert meta.content_type == "text/csv"
    assert storage.exists(key) is True

    chunks = list(storage.open_stream(key))
    assert len(chunks) > 1
    assert b"".join(chunks) == payload

    fetched_meta = storage.get_metadata(key)
    assert fetched_meta.size_bytes == len(payload)
    assert fetched_meta.sha256 == expected_sha


def test_overwrite_protection_preserves_original_objects(isolated_storage_dir: Path) -> None:
    storage = LocalFilesystemStorage(isolated_storage_dir)
    key = "workspaces/ws-1/projects/proj-1/raw/original.csv"

    storage.save_stream(key, io.BytesIO(b"a,b\n1,2\n"))

    with pytest.raises(StorageObjectExistsError):
        storage.save_stream(key, io.BytesIO(b"mutated\n"), overwrite=False)

    assert b"".join(storage.open_stream(key)) == b"a,b\n1,2\n"

    updated_meta = storage.save_stream(key, io.BytesIO(b"a,b\n3,4\n"), overwrite=True)
    assert updated_meta.size_bytes == len(b"a,b\n3,4\n")
    assert b"".join(storage.open_stream(key)) == b"a,b\n3,4\n"


def test_delete_and_missing_object_handling(isolated_storage_dir: Path) -> None:
    storage = LocalFilesystemStorage(isolated_storage_dir)
    key = "workspaces/ws-1/projects/proj-1/temp.txt"

    assert storage.exists(key) is False
    assert storage.delete(key) is False

    with pytest.raises(StorageObjectNotFoundError):
        storage.get_metadata(key)

    with pytest.raises(StorageObjectNotFoundError):
        list(storage.open_stream(key))

    storage.save_stream(key, io.BytesIO(b"hello"))
    assert storage.delete(key) is True
    assert storage.exists(key) is False


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        " leading-space.csv",
        "trailing-space.csv ",
        "/leading/slash.csv",
        "../escape.csv",
        "workspaces/../../secret.txt",
        "workspaces/./ws/file.csv",
        "workspaces\\ws\\file.csv",
        "C:file.csv",
        "C:/file.csv",
        "workspaces//file.csv",
        "workspaces/ws/bad\x00name.csv",
        "workspaces/ws/bad name.csv",
    ],
)
def test_validate_storage_key_rejects_traversal_and_unsafe_paths(bad_key: str) -> None:
    with pytest.raises(StoragePathError):
        validate_storage_key(bad_key)


def test_local_storage_rejects_traversal_on_all_operations(isolated_storage_dir: Path) -> None:
    storage = LocalFilesystemStorage(isolated_storage_dir)
    with pytest.raises(StoragePathError):
        storage.save_stream("../outside.csv", io.BytesIO(b"bad"))
    with pytest.raises(StoragePathError):
        storage.exists("../outside.csv")
    with pytest.raises(StoragePathError):
        storage.open_stream("../outside.csv")
    with pytest.raises(StoragePathError):
        storage.delete("../outside.csv")


def test_local_storage_rejects_symlinks(
    isolated_storage_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = LocalFilesystemStorage(isolated_storage_dir)
    key = "workspaces/ws-1/projects/proj-1/link_target.csv"
    storage.save_stream(key, io.BytesIO(b"a,b\n1,2\n"))

    # Try native symlink if host permits; otherwise simulate symlink detection deterministically.
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("sensitive", encoding="utf-8")
    link_path = isolated_storage_dir / "escape_link.txt"
    try:
        link_path.symlink_to(outside_file)
        with pytest.raises(StoragePathError, match="Symlinks are not permitted"):
            storage.open_stream("escape_link.txt")
        return
    except OSError:
        pass

    original_is_symlink = Path.is_symlink

    def fake_is_symlink(self: Path) -> bool:
        if self.name == "link_target.csv":
            return True
        return original_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    with pytest.raises(StoragePathError, match="Symlinks are not permitted"):
        storage.open_stream(key)


def test_storage_healthcheck_and_factory(isolated_storage_dir: Path) -> None:
    settings = Settings(
        _env_file=None,
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH=isolated_storage_dir,
    )
    backend = get_storage_backend(settings)
    assert isinstance(backend, LocalFilesystemStorage)
    health = backend.healthcheck()
    assert health.healthy is True
    assert health.backend == "local"

    object_settings = Settings(_env_file=None, STORAGE_BACKEND="object")
    with pytest.raises(ConfigurationError):
        get_storage_backend(object_settings)
