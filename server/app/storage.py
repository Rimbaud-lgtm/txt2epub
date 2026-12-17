"""Provider-neutral storage contract used by the CloudBase API adapter."""
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class StoredObject:
    file_id: str
    filename: str
    size_bytes: int


class StorageError(Exception):
    """Storage error with optional sanitized upstream code and request ID."""

    def __init__(self, message="", *, provider_code=None, request_id=None):
        super().__init__(message)
        self.provider_code = provider_code
        self.request_id = request_id


class StorageObjectNotFound(StorageError):
    pass


class StorageOwnershipError(StorageObjectNotFound):
    """Treat wrong-owner objects as missing to avoid existence leaks."""


class StorageObjectTooLarge(StorageError):
    pass


class StorageUnavailable(StorageError):
    pass


class StorageAdapter(Protocol):
    def download_to_path(
        self,
        file_id: str,
        destination: Path,
        *,
        owner_id: str,
        max_bytes: int,
    ) -> StoredObject:
        ...

    def upload_from_path(
        self,
        source_path: Path,
        *,
        owner_id: str,
        object_path: str,
        content_type: str,
    ) -> str:
        ...

    def delete_object(self, file_id: str, *, owner_id: str) -> None:
        ...

    def close(self) -> None:
        ...