"""The stored files: list them all, read them, write them back.

The application's own store adapter is not used, on purpose. It can neither list files nor touch
one outside a tenant, and it should not learn to.
"""

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import Settings
from research_backup.errors import BackupError, RefusedError

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

UNKNOWN_MEDIA_TYPE = "application/octet-stream"
_MISSING = {"404", "NoSuchKey", "NotFound"}


class ObjectStore(Protocol):
    name: str

    def keys(self) -> Iterator[str]: ...

    def read(self, key: str) -> tuple[bytes, str] | None:
        """The bytes and the media type, or None when there is no such object."""
        ...

    def write(self, key: str, data: bytes, media_type: str) -> None: ...

    def prepare(self) -> None:
        """Create the bucket or the folder when it does not exist."""
        ...


class S3Objects:
    def __init__(self, settings: Settings) -> None:
        access, secret = settings.s3_access_key, settings.s3_secret_key
        self._bucket = settings.s3_bucket
        self.name = f"bucket {self._bucket}"
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=access.get_secret_value() if access else None,
            aws_secret_access_key=secret.get_secret_value() if secret else None,
            region_name=settings.s3_region,
            config=Config(
                s3={"addressing_style": "path"},
                # A backup has time: ride out a store that is briefly away.
                retries={"max_attempts": 8, "mode": "standard"},
                connect_timeout=10,
                read_timeout=120,
            ),
        )

    def _failed(self, what: str, error: Exception) -> BackupError:
        return BackupError(f"the object store failed while {what} ({self.name}): {error}")

    def keys(self) -> Iterator[str]:
        try:
            pages = self._client.get_paginator("list_objects_v2").paginate(Bucket=self._bucket)
            for page in pages:
                for item in page.get("Contents", []):
                    if "Key" in item:
                        yield item["Key"]
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") == "NoSuchBucket":
                return
            raise self._failed("listing files", error) from error
        except BotoCoreError as error:
            raise self._failed("listing files", error) from error

    def read(self, key: str) -> tuple[bytes, str] | None:
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=key)
            return response["Body"].read(), response.get("ContentType") or UNKNOWN_MEDIA_TYPE
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in _MISSING:
                return None
            raise self._failed("reading a file", error) from error
        except BotoCoreError as error:
            raise self._failed("reading a file", error) from error

    def write(self, key: str, data: bytes, media_type: str) -> None:
        try:
            self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=media_type)
        except (ClientError, BotoCoreError) as error:
            raise self._failed("writing a file", error) from error

    def prepare(self) -> None:
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError:
            with contextlib.suppress(self._client.exceptions.BucketAlreadyOwnedByYou):
                try:
                    self._client.create_bucket(Bucket=self._bucket)
                except (ClientError, BotoCoreError) as error:
                    raise self._failed("creating the bucket", error) from error
        except BotoCoreError as error:
            raise self._failed("looking for the bucket", error) from error


class FolderObjects:
    """The filesystem store of a single-machine installation."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self.name = "the storage folder"

    def _path(self, key: str) -> Path:
        # Decided by the name alone. Asking the file system (resolve) gives answers that change
        # while another thread creates the same folders.
        path = Path(os.path.normpath(self._root / key))
        if not path.is_relative_to(self._root) or path == self._root:
            raise RefusedError("a stored file has a name that leads outside the storage folder")
        return path

    def keys(self) -> Iterator[str]:
        if not self._root.is_dir():
            return
        for path in sorted(self._root.rglob("*")):
            # ".partial" is a file the application is writing at this moment.
            if path.is_file() and not path.name.endswith(".partial"):
                yield path.relative_to(self._root).as_posix()

    def read(self, key: str) -> tuple[bytes, str] | None:
        try:
            return self._path(key).read_bytes(), UNKNOWN_MEDIA_TYPE
        except FileNotFoundError:
            return None
        except OSError as error:
            raise BackupError(f"a stored file cannot be read: {error.strerror}") from error

    def write(self, key: str, data: bytes, media_type: str) -> None:
        path = self._path(key)
        temporary = path.with_name(path.name + ".partial")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_bytes(data)
            temporary.replace(path)
        except OSError as error:
            raise BackupError(f"a stored file cannot be written: {error.strerror}") from error

    def prepare(self) -> None:
        self._root.mkdir(parents=True, exist_ok=True)


def object_store(settings: Settings) -> ObjectStore:
    if settings.storage_backend == "s3":
        return S3Objects(settings)
    return FolderObjects(Path(settings.storage_path))
