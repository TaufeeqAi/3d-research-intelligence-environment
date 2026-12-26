"""Attacks on the keys of object storage (SEC-TI-6).

All tenants share one bucket. What keeps them apart is the start of the key, checked twice:
every store refuses a key that does not have the shape the backend derives, and the store a
request works with refuses the keys of any other tenant.
"""

import inspect
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import pytest

from app.application.ports import BlobStore
from app.domain.common.errors import NotFoundError, PermissionDeniedError
from app.domain.library.models import storage_key_for
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore, check_key
from app.infrastructure.storage.s3 import S3BlobStore

OURS = UUID("019b0000-0000-7000-8000-00000000000a")
# Differs from OURS in the last character only, so a comparison that stops early lets it in.
THEIRS = UUID("019b0000-0000-7000-8000-00000000000b")
WORKSPACE = UUID("019b0000-0000-7000-8000-0000000000aa")
ASSET = UUID("019b0000-0000-7000-8000-0000000000bb")
CONTENT = b"%PDF-1.7 theirs"

METHODS: dict[str, Callable[[BlobStore, str], object]] = {
    "get": lambda store, key: store.get(key),
    "exists": lambda store, key: store.exists(key),
    "put": lambda store, key: store.put(key, b"ours", "application/pdf"),
    "delete": lambda store, key: store.delete(key),
}


def key_of(tenant: UUID) -> str:
    return storage_key_for(tenant, WORKSPACE, ASSET, "0" * 64)


HOSTILE = {
    "climbs to another tenant": f"tenants/{OURS}/../{THEIRS}/x",
    "climbs out of the store": f"tenants/{OURS}/../../../etc/passwd",
    "climbs with backslashes": f"tenants/{OURS}/..\\{THEIRS}\\x",
    "climbs percent-encoded": f"tenants/{OURS}/%2e%2e/{THEIRS}/x",
    "climbs at the end": f"tenants/{OURS}/x/..",
    "an absolute path": "/etc/passwd",
    "a drive": "C:/Windows/win.ini",
    "a drive inside the tenant": f"tenants/{OURS}/C:/Windows/win.ini",
    "another data stream of the file": f"tenants/{OURS}/x:stream",
    "a leading slash": f"/{key_of(OURS)}",
    "an empty part": f"tenants/{OURS}//x",
    "no tenant": "tenants//x",
    "a tenant that is no identifier": "tenants/acme/x",
    "the tenant in capital letters": f"tenants/{str(OURS).upper()}/x",
    "nothing after the tenant": f"tenants/{OURS}/",
    "the whole tenant": f"tenants/{OURS}",
    "every tenant": "tenants/",
    "another root": f"backups/{OURS}/x",
    "a line break": f"{key_of(OURS)}\n",
    "a null byte": f"{key_of(OURS)}\x00.pdf",
    "a look-alike letter": f"tenants/{OURS}/\u0430",
    "a wildcard": f"tenants/{OURS}/*",
    "a query": f"tenants/{OURS}/x?versionId=1",
    "nothing": "",
}


@pytest.fixture
def files(tmp_path: Path) -> FilesystemBlobStore:
    store = FilesystemBlobStore(tmp_path / "objects")
    store.put(key_of(THEIRS), CONTENT, "application/pdf")
    return store


@pytest.fixture
def s3() -> S3BlobStore:
    """Nothing listens there: a key that is not refused first fails with a connection error."""
    return S3BlobStore(
        bucket="bucket",
        endpoint_url="http://127.0.0.1:9",
        access_key="test",
        secret_key="test",
    )


@pytest.fixture(params=["files", "s3"])
def store(request: pytest.FixtureRequest) -> BlobStore:
    named: BlobStore = request.getfixturevalue(request.param)
    return named


def test_every_method_of_a_store_is_attacked_here() -> None:
    """A new method, such as listing or signing an address, must be added above."""
    methods = {name for name, _ in inspect.getmembers(BlobStore) if not name.startswith("_")}
    assert methods == METHODS.keys()


@pytest.mark.parametrize("key", HOSTILE.values(), ids=HOSTILE.keys())
@pytest.mark.parametrize("method", METHODS)
def test_a_key_the_backend_did_not_derive_is_refused_by_every_store(
    store: BlobStore, method: str, key: str
) -> None:
    with pytest.raises(PermissionDeniedError):
        METHODS[method](store, key)
    with pytest.raises(PermissionDeniedError):
        METHODS[method](TenantScopedStore(store, OURS), key)


@pytest.mark.parametrize("method", METHODS)
def test_a_correct_key_of_another_tenant_is_refused(store: BlobStore, method: str) -> None:
    with pytest.raises(PermissionDeniedError, match="another tenant") as refused:
        METHODS[method](TenantScopedStore(store, OURS), key_of(THEIRS))
    assert str(THEIRS) not in str(refused.value)


def test_an_attack_leaves_the_object_as_it_was(files: FilesystemBlobStore) -> None:
    for attack in METHODS.values():
        with pytest.raises(PermissionDeniedError):
            attack(TenantScopedStore(files, OURS), key_of(THEIRS))
    assert TenantScopedStore(files, THEIRS).get(key_of(THEIRS)) == CONTENT
    with pytest.raises(NotFoundError):
        TenantScopedStore(files, OURS).get(key_of(OURS))


def test_a_tenant_whose_identifier_starts_like_another_is_someone_else(
    files: FilesystemBlobStore,
) -> None:
    """The check compares whole names: "tenants/1" must not open "tenants/10"."""
    longer = f"tenants/{OURS}0/x"
    with pytest.raises(PermissionDeniedError):
        check_key(longer)
    with pytest.raises(PermissionDeniedError):
        TenantScopedStore(files, OURS).get(longer)
