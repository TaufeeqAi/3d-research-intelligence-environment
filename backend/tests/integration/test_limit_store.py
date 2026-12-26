"""The request limits that several API processes share, in a real Redis (SEC-RQ-1, ADR-034).

Set RESEARCH_TEST_REDIS_URL to run them, for example redis://127.0.0.1:6379/9. Every test uses
key names of its own and removes them afterwards, so the Redis may hold other things.

The loss of Redis is played by a relay between the API and Redis that can refuse connections,
or accept them and never answer.
"""

import contextlib
import os
import random
import socket
import threading
import time
from collections.abc import Callable, Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis import Redis

from app.application.limits import (
    Bucket,
    LimitStore,
    NoPlaceError,
    Place,
    Quota,
    StoreUnavailableError,
)
from app.core.config import Settings
from app.infrastructure.limits import MemoryLimitStore
from app.infrastructure.limits.redis import RedisLimitStore, connect
from app.main import create_app
from tests.support.limits import Clock

A_MINUTE = 60


@pytest.fixture(scope="module")
def redis_url() -> str:
    url = os.environ.get("RESEARCH_TEST_REDIS_URL")
    if not url:
        pytest.skip("RESEARCH_TEST_REDIS_URL is not set")
    return url


@pytest.fixture
def prefix(redis_url: str) -> Iterator[str]:
    name = f"test-{uuid4().hex}:"
    yield name
    with Redis.from_url(redis_url) as client:
        for key in client.scan_iter(f"{name}*"):
            client.delete(key)


type Stores = Callable[..., RedisLimitStore]


@pytest.fixture
def stores(redis_url: str, prefix: str) -> Iterator[Stores]:
    """Each call is another API process: a client of its own, and the same names."""
    opened: list[RedisLimitStore] = []

    def open_store(
        clock: Clock | None = None, *, url: str = redis_url, place_seconds: float = 60
    ) -> RedisLimitStore:
        store = RedisLimitStore(
            connect(url), prefix=prefix, clock=clock, place_seconds=place_seconds
        )
        opened.append(store)
        return store

    yield open_store
    for store in opened:
        store.close()


# ------------------------------------------------------------------------------- counting
def test_redis_and_memory_come_to_the_same_decisions(stores: Stores) -> None:
    """One algorithm in two languages. What a developer sees locally is what runs in
    production, also for quotas that do not divide the window evenly."""
    clock, choose = Clock(), random.Random(7)  # noqa: S311 - not a secret
    shared, local = stores(clock), MemoryLimitStore(clock)
    buckets = [Bucket(f"b{n}", Quota(amount, 60)) for n, amount in enumerate((1, 7, 11, 1200))]
    refused = 0
    for _ in range(400):
        asked = choose.sample(buckets, choose.randint(1, 3))
        expected = local.take(asked)
        assert shared.take(asked) == expected
        refused += not expected.allowed
        clock.forward(choose.choice((0, 0, 0.000001, 0.37, 5, 61)))

    assert 50 < refused < 350


def test_processes_count_together(stores: Stores) -> None:
    first, second = stores(), stores()
    bucket = Bucket("one", Quota(10, 3600))
    allowed = [store.take([bucket]).allowed for _ in range(8) for store in (first, second)]

    assert allowed.count(True) == 10


def test_two_processes_cannot_both_take_the_last_one(stores: Stores) -> None:
    bucket, allowed = Bucket("one", Quota(40, 3600)), list[bool]()
    start = threading.Barrier(8)

    def take(store: LimitStore) -> None:
        start.wait()
        for _ in range(15):
            allowed.append(store.take([bucket]).allowed)

    threads = [threading.Thread(target=take, args=(stores(),)) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert allowed.count(True) == 40


def test_the_counts_of_somebody_who_went_away_are_forgotten(
    stores: Stores, redis_url: str, prefix: str
) -> None:
    """Redis holds the identifiers of tenants and users only as long as they are of use."""
    store = stores()
    for name in ("a", "b"):
        store.take([Bucket(name, Quota(100, A_MINUTE))])
    store.hold([Place("place", 1)])

    with Redis.from_url(redis_url) as client:
        kept = {key: client.pttl(key) for key in client.scan_iter(f"{prefix}*")}
    assert len(kept) == 3
    assert all(0 < milliseconds <= 61_000 for milliseconds in kept.values())


# --------------------------------------------------------------------------------- places
def test_places_are_shared_and_given_back(stores: Stores) -> None:
    first, second = stores(), stores()
    release = first.hold([Place("user", 1), Place("tenant", 2)])

    with pytest.raises(NoPlaceError) as full:
        second.hold([Place("user", 1), Place("tenant", 2)])
    assert full.value.index == 0
    second.hold([Place("other", 1), Place("tenant", 2)])
    with pytest.raises(NoPlaceError) as full:
        second.hold([Place("third", 1), Place("tenant", 2)])
    assert full.value.index == 1
    release()
    release()
    second.hold([Place("user", 1), Place("tenant", 2)])
    with pytest.raises(NoPlaceError):
        first.hold([Place("third", 1), Place("tenant", 2)])


def test_the_places_of_a_process_that_died_become_free(stores: Stores) -> None:
    clock = Clock()
    died, other = stores(clock), stores(clock)
    died.hold([Place("place", 1)])
    clock.forward(59)
    with pytest.raises(NoPlaceError):
        other.hold([Place("place", 1)])
    clock.forward(2)

    other.hold([Place("place", 1)])


def test_work_that_takes_longer_than_a_lease_keeps_its_place(stores: Stores) -> None:
    working, other = stores(place_seconds=0.6), stores(place_seconds=0.6)
    release = working.hold([Place("place", 1)])
    until = time.monotonic() + 1.5
    while time.monotonic() < until:
        with pytest.raises(NoPlaceError):
            other.hold([Place("place", 1)])
        time.sleep(0.1)
    release()

    other.hold([Place("place", 1)])


# ----------------------------------------------------------------------------- the loss
class Relay:
    """Passes connections on to Redis until it is told to stop."""

    def __init__(self, url: str) -> None:
        with Redis.from_url(url) as client:
            options = client.connection_pool.connection_kwargs
        self._target = (str(options["host"]), int(options["port"]))
        self._database = options.get("db", 0)
        self._listener = socket.create_server(("127.0.0.1", 0))
        self._open: list[socket.socket] = []
        self.hangs = False
        self.refuses = False
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def url(self) -> str:
        return f"redis://127.0.0.1:{self._listener.getsockname()[1]}/{self._database}"

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            self._open.append(client)
            if self.refuses:
                client.close()
                continue
            server = socket.create_connection(self._target)
            self._open.append(server)
            for source, target in ((client, server), (server, client)):
                threading.Thread(target=self._copy, args=(source, target), daemon=True).start()

    def _copy(self, source: socket.socket, target: socket.socket) -> None:
        with contextlib.suppress(OSError):
            while data := source.recv(65536):
                if not self.hangs:
                    target.sendall(data)

    def cut(self) -> None:
        self.refuses = True
        for connection in self._open:
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        self.cut()
        self._listener.close()


@pytest.fixture
def relay(redis_url: str) -> Iterator[Relay]:
    between = Relay(redis_url)
    yield between
    between.close()


def test_a_store_that_does_not_answer_is_given_up_quickly(stores: Stores, relay: Relay) -> None:
    store = stores(url=relay.url)
    bucket = Bucket("one", Quota(100, A_MINUTE))
    store.take([bucket])
    assert store.reachable()
    relay.hangs = True
    started = time.monotonic()

    with pytest.raises(StoreUnavailableError):
        store.take([bucket])
    assert time.monotonic() - started < 2
    assert not store.reachable()


def test_the_api_goes_on_without_redis_and_limits_more_strictly(relay: Relay) -> None:
    """Refusing everything would make an outage of it, allowing everything a way around the
    limits."""
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="CRITICAL",
        vector_backend="memory",
        rate_limit_store="redis",
        redis_url=SecretStr(relay.url),
        rate_limit_secret=SecretStr(uuid4().hex),
        rate_limit_fallback_share=0.5,
        limit_public=20,
    )
    with TestClient(create_app(settings)) as client:

        def allowed() -> int:
            answers = [client.get("/api/v1/meta") for _ in range(25)]
            assert {answer.status_code for answer in answers} <= {200, 429}
            return sum(answer.status_code == 200 for answer in answers)

        assert allowed() == 20
        relay.cut()
        started = time.monotonic()
        assert allowed() == 10
        assert time.monotonic() - started < 10
        assert client.get("/api/v1/health").status_code == 200
