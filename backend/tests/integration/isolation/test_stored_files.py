"""What the API does with a stored file that is no longer the one that was uploaded."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from app.domain.vocabulary import Role
from tests.integration.isolation.world import World

FORGED = b"%PDF-1.7 a different paper under the same name"


@pytest.fixture
def stored(alpha_world: World, owner_engine: Engine, object_root: Path) -> Iterator[Path]:
    """The file of ``alpha``'s paper on disk, put back as it was afterwards."""
    with owner_engine.connect() as connection:
        key = connection.execute(
            text("SELECT storage_key FROM document_assets WHERE id = :id"),
            {"id": alpha_world.ids["asset"]},
        ).scalar_one()
    path = object_root / key
    original = path.read_bytes()
    yield path
    path.write_bytes(original)


def test_a_file_that_was_changed_in_storage_is_not_served(alpha_world: World, stored: Path) -> None:
    """Somebody who can write to the bucket must not be able to change what a citation shows."""
    viewer = alpha_world.person(Role.VIEWER)
    address = f"{alpha_world.base}/assets/{alpha_world.ids['asset']}/content"
    served = viewer.request("GET", address)
    assert (served.status_code, served.content) == (200, stored.read_bytes())

    stored.write_bytes(FORGED)

    refused = viewer.request("GET", address)
    assert refused.status_code == 422
    assert "checksum" in refused.json()["detail"]
    assert FORGED not in refused.content
