"""S3-compatible object storage (RustFS locally, any S3 service in production)."""

import contextlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, cast

import boto3
from boto3.exceptions import Boto3Error
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.domain.common.errors import NotFoundError, UnavailableError
from app.infrastructure.storage import (
    LEDGER_PREFIX,
    check_deletable,
    check_key,
    log_outage,
    storage_outage,
)

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

_MISSING = {"404", "NoSuchKey", "NotFound"}
# What a stopped, refusing or broken store looks like to the client.
_FAILURES = (ClientError, BotoCoreError, Boto3Error)
# The most objects one S3 request lists or deletes.
_PAGE = 1000


def _is_missing(error: Exception) -> bool:
    return (
        isinstance(error, ClientError) and error.response.get("Error", {}).get("Code") in _MISSING
    )


class S3BlobStore:
    def __init__(
        self,
        *,
        bucket: str,
        endpoint_url: str | None,
        access_key: str | None,
        secret_key: str | None,
        region: str = "us-east-1",
        create_bucket: bool = False,
    ) -> None:
        self._bucket = bucket
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(
                s3={"addressing_style": "path"},
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=5,
                read_timeout=60,
            ),
        )
        # Created on first use, not here: the API and the worker must start while the store
        # is down.
        self._create_bucket = create_bucket

    def _ensure_bucket(self) -> None:
        if not self._create_bucket:
            return
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError:
            # Another process may create it between the check and the call.
            with contextlib.suppress(
                self._client.exceptions.BucketAlreadyOwnedByYou,
                self._client.exceptions.BucketAlreadyExists,
            ):
                self._client.create_bucket(Bucket=self._bucket)
        self._create_bucket = False

    @contextlib.contextmanager
    def _request(self, operation: str, key: str | None = None) -> Iterator[None]:
        """Around everything that is asked of the store: the bucket exists, a missing ``key`` is
        a NotFoundError, and any other failure an outage."""
        try:
            self._ensure_bucket()
            yield
        except _FAILURES as error:
            if key is not None and _is_missing(error):
                raise NotFoundError("stored object", key) from error
            raise storage_outage(operation, error) from error

    def put(self, key: str, data: bytes, media_type: str) -> None:
        check_key(key)
        with self._request("put"):
            self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=media_type)

    def get(self, key: str) -> bytes:
        check_key(key)
        with self._request("get", key):
            response = self._client.get_object(Bucket=self._bucket, Key=key)
            # The connection can also break while the body is being read.
            return response["Body"].read()

    def exists(self, key: str) -> bool:
        check_key(key)
        try:
            with self._request("exists", key):
                self._client.head_object(Bucket=self._bucket, Key=key)
        except NotFoundError:
            return False
        return True

    def reachable(self) -> bool:
        """Whether the store answers for the bucket. Does not raise."""
        try:
            self._ensure_bucket()
            self._client.head_bucket(Bucket=self._bucket)
        except _FAILURES as error:
            log_outage("reachable", error)
            return False
        return True

    def put_file(self, key: str, path: Path, media_type: str, progress: Callable[[], None]) -> None:
        """Upload from disk, in parts when the file is large."""
        check_key(key)
        with self._request("put"):
            self._client.upload_file(
                str(path),
                self._bucket,
                key,
                ExtraArgs={"ContentType": media_type},
                Callback=lambda _: progress(),
            )

    @contextlib.contextmanager
    def open(self, key: str) -> Iterator[BinaryIO]:
        check_key(key)
        with self._request("get", key):
            body = self._client.get_object(Bucket=self._bucket, Key=key)["Body"]
        try:
            yield cast(BinaryIO, body)
        finally:
            body.close()

    def delete(self, key: str) -> None:
        check_key(key)
        with self._request("delete"):
            self._client.delete_object(Bucket=self._bucket, Key=key)

    def _list(self, prefix: str, limit: int) -> list[str]:
        with self._request("list"):
            page = self._client.list_objects_v2(
                Bucket=self._bucket, Prefix=prefix, MaxKeys=min(limit, _PAGE)
            )
        return [item["Key"] for item in page.get("Contents", [])]

    def delete_prefix(self, prefix: str, limit: int) -> int:
        """In a bucket that keeps versions this hides the objects; a lifecycle rule has to
        remove the earlier versions (docs/architecture/data-lifecycle.md)."""
        keys = self._list(check_deletable(prefix), limit)
        if not keys:
            return 0
        with self._request("delete"):
            outcome = self._client.delete_objects(
                Bucket=self._bucket,
                Delete={"Objects": [{"Key": key} for key in keys], "Quiet": True},
            )
        if refused := outcome.get("Errors", []):
            raise UnavailableError(
                f"the object storage did not delete {len(refused)} of {len(keys)} objects"
            )
        return len(keys)

    def has_prefix(self, prefix: str) -> bool:
        return bool(self._list(check_deletable(prefix), 1))

    def ledger_keys(self) -> Iterator[str]:
        pages = self._client.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix=LEDGER_PREFIX
        )
        with self._request("list"):
            keys = [item["Key"] for page in pages for item in page.get("Contents", [])]
        yield from keys
