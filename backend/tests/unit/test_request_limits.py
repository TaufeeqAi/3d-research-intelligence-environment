"""How much one person, one tenant and one address may ask (SEC-RQ-1, ADR-034)."""

import threading
from collections.abc import Sequence
from dataclasses import replace
from uuid import uuid4

import pytest
from opentelemetry.sdk.trace import TracerProvider

from app.application.limits import (
    AtOnce,
    Bucket,
    Limits,
    LimitStore,
    NoPlaceError,
    PerCaller,
    Place,
    Quota,
    RateLimitedError,
    Release,
    RequestClass,
    RequestLimiter,
    ServerBusyError,
    StoreUnavailableError,
    Taken,
    TooManyAtOnceError,
)
from app.domain.identity.models import Principal, TokenGrant
from app.infrastructure.limits import MemoryLimitStore, StandbyLimitStore
from tests.support.limits import Clock
from tests.support.telemetry import captured

A_MINUTE = 60


def _principal(tenant: object = None) -> Principal:
    return Principal(
        tenant_id=tenant or uuid4(),  # type: ignore[arg-type]
        user_id=uuid4(),
        display_name="Somebody",
        roles={},
    )


def _limits(
    *,
    user: int = 3,
    tenant: int = 5,
    places: tuple[int, int, int] = (1, 2, 3),
    public: int = 2,
    failed: int = 2,
) -> Limits:
    each = PerCaller(Quota(user, A_MINUTE), Quota(tenant, A_MINUTE))
    kinds = [kind for kind in RequestClass if kind not in {"public", "exempt"}]
    return Limits(
        quotas=dict.fromkeys(kinds, each),
        places={RequestClass.MODEL: AtOnce(*places)},
        public=Quota(public, A_MINUTE),
        failed_sign_ins=Quota(failed, A_MINUTE),
    )


class RememberingStore(MemoryLimitStore):
    """Keeps the names it was asked about."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.keys: list[str] = []

    def take(self, buckets: Sequence[Bucket]) -> Taken:
        self.keys += [bucket.key for bucket in buckets]
        return super().take(buckets)


def _limiter(limits: Limits, clock: Clock, store: LimitStore | None = None) -> RequestLimiter:
    return RequestLimiter(
        limits,
        store or MemoryLimitStore(clock),
        process=MemoryLimitStore(clock),
        address_key=b"key",
    )


def _allowed(limiter: RequestLimiter, who: Principal, times: int) -> int:
    count = 0
    for _ in range(times):
        try:
            limiter.admit(who, RequestClass.READ)
        except RateLimitedError:
            continue
        count += 1
    return count


# ------------------------------------------------------------------------------- the rules
def test_a_person_can_use_the_whole_amount_at_once_and_then_has_to_wait() -> None:
    clock = Clock()
    limiter, person = _limiter(_limits(user=3), clock), _principal()

    assert _allowed(limiter, person, 10) == 3

    with pytest.raises(RateLimitedError) as refused:
        limiter.admit(person, RequestClass.READ)
    assert refused.value.retry_after == 20  # one of three requests per minute
    assert "3 requests per minute" in refused.value.detail
    assert "20 seconds" in refused.value.detail


def test_the_time_named_in_a_refusal_is_enough_and_one_second_less_is_not() -> None:
    clock = Clock()
    limiter, person = _limiter(_limits(user=3), clock), _principal()
    _allowed(limiter, person, 3)

    clock.forward(19)
    assert _allowed(limiter, person, 1) == 0
    clock.forward(1)
    assert _allowed(limiter, person, 2) == 1


def test_no_more_than_the_amount_gets_through_around_the_full_minute() -> None:
    """A counter per calendar minute would let twice the amount through here."""
    clock = Clock()
    limiter, person = _limiter(_limits(user=3, tenant=100), clock), _principal()
    clock.forward(59)
    before = _allowed(limiter, person, 10)
    clock.forward(2)

    assert before + _allowed(limiter, person, 10) == 3


def test_one_person_cannot_use_up_what_others_have() -> None:
    clock, tenant = Clock(), uuid4()
    limiter = _limiter(_limits(user=3, tenant=100), clock)
    greedy, colleague, stranger = _principal(tenant), _principal(tenant), _principal()
    _allowed(limiter, greedy, 50)

    assert _allowed(limiter, colleague, 3) == 3
    assert _allowed(limiter, stranger, 3) == 3


def test_a_stolen_token_cannot_keep_its_owner_from_revoking_it() -> None:
    """All programs of a person share one count, and it is not the person's."""
    clock = Clock()
    limiter, person = _limiter(_limits(user=3, tenant=100), clock), _principal()

    def program() -> Principal:
        return replace(person, token=TokenGrant(token_id=uuid4(), scopes=frozenset()))

    assert _allowed(limiter, program(), 50) == 3
    with pytest.raises(RateLimitedError, match="Your API tokens have reached the limit of 3"):
        limiter.admit(program(), RequestClass.READ)
    assert _allowed(limiter, person, 3) == 3


def test_all_persons_of_a_tenant_share_its_limit_and_other_tenants_do_not_notice() -> None:
    clock, tenant = Clock(), uuid4()
    limiter = _limiter(_limits(user=3, tenant=5), clock)

    assert sum(_allowed(limiter, _principal(tenant), 3) for _ in range(4)) == 5
    with pytest.raises(RateLimitedError, match="Your organization has reached the limit of 5"):
        limiter.admit(_principal(tenant), RequestClass.READ)
    assert _allowed(limiter, _principal(), 3) == 3


def test_a_refused_request_costs_nothing() -> None:
    """Otherwise a person over their own limit would go on using up the limit of the tenant."""
    clock, tenant = Clock(), uuid4()
    limiter = _limiter(_limits(user=3, tenant=5), clock)
    _allowed(limiter, _principal(tenant), 50)

    assert _allowed(limiter, _principal(tenant), 3) == 2


def test_each_class_has_limits_of_its_own() -> None:
    clock, person = Clock(), _principal()
    limiter = _limiter(_limits(user=1), clock)
    limiter.admit(person, RequestClass.SEARCH)

    limiter.admit(person, RequestClass.READ)
    with pytest.raises(RateLimitedError):
        limiter.admit(person, RequestClass.SEARCH)


def test_the_headers_describe_the_limit_that_is_nearer_to_its_end() -> None:
    clock, tenant = Clock(), uuid4()
    limiter = _limiter(_limits(user=3, tenant=5), clock)
    first = limiter.admit(_principal(tenant), RequestClass.READ)
    _allowed(limiter, _principal(tenant), 3)
    last = limiter.admit(_principal(tenant), RequestClass.READ)

    assert first == {"RateLimit-Policy": '"reads";q=3;w=60', "RateLimit": '"reads";r=2;t=20'}
    assert last == {
        "RateLimit-Policy": '"reads-tenant";q=5;w=60',
        "RateLimit": '"reads-tenant";r=0;t=60',
    }


# ------------------------------------------------------------------------------- addresses
def test_failed_sign_ins_are_limited_by_address() -> None:
    clock = Clock()
    limiter = _limiter(_limits(failed=2), clock)
    limiter.sign_in_failed("203.0.113.7")
    limiter.sign_in_failed("203.0.113.7")

    with pytest.raises(RateLimitedError, match="without a valid sign-in") as refused:
        limiter.sign_in_failed("203.0.113.7")
    assert refused.value.retry_after == 30
    limiter.sign_in_failed("203.0.113.8")
    clock.forward(30)
    limiter.sign_in_failed("203.0.113.7")


def test_public_requests_are_limited_by_address() -> None:
    limiter = _limiter(_limits(public=2), Clock())
    limiter.admit_public("203.0.113.7")
    limiter.admit_public("203.0.113.7")

    with pytest.raises(RateLimitedError):
        limiter.admit_public("203.0.113.7")
    limiter.admit_public("203.0.113.8")


def test_no_address_and_no_name_is_stored() -> None:
    clock = Clock()
    store, person = RememberingStore(clock), _principal()
    limiter = _limiter(_limits(), clock, store)
    limiter.admit_public("203.0.113.7")
    limiter.sign_in_failed("203.0.113.7")
    limiter.admit(person, RequestClass.READ)

    text = " ".join(store.keys)
    assert "203.0.113" not in text
    assert person.display_name not in text
    assert str(person.tenant_id) in text
    assert str(person.user_id) in text


def test_the_hash_of_an_address_needs_the_secret() -> None:
    clock = Clock()
    names = []
    for secret in (b"one", b"other"):
        store = RememberingStore(clock)
        limiter = RequestLimiter(_limits(), store, process=store, address_key=secret)
        limiter.admit_public("203.0.113.7")
        names += store.keys

    assert len(set(names)) == 2


# ---------------------------------------------------------------------------------- places
def test_work_that_runs_long_is_limited_by_how_much_of_it_runs() -> None:
    clock, tenant = Clock(), uuid4()
    limiter = _limiter(_limits(places=(1, 2, 3)), clock)
    first, second, third = (_principal(tenant) for _ in range(3))
    release = limiter.hold(first, RequestClass.MODEL)

    with pytest.raises(TooManyAtOnceError, match="You already have 1 "):
        limiter.hold(first, RequestClass.MODEL)
    limiter.hold(second, RequestClass.MODEL)
    with pytest.raises(TooManyAtOnceError, match="Your organization already has 2 "):
        limiter.hold(third, RequestClass.MODEL)
    release()
    limiter.hold(third, RequestClass.MODEL)


def test_one_process_takes_only_what_it_can_carry_whoever_asks() -> None:
    limiter = _limiter(_limits(places=(1, 2, 3)), Clock())
    releases = [limiter.hold(_principal(), RequestClass.MODEL) for _ in range(3)]

    with pytest.raises(ServerBusyError):
        limiter.hold(_principal(), RequestClass.MODEL)
    releases[0]()
    limiter.hold(_principal(), RequestClass.MODEL)


def test_a_refused_place_leaves_nothing_behind() -> None:
    limiter, person = _limiter(_limits(places=(1, 2, 3)), Clock()), _principal()
    release = limiter.hold(person, RequestClass.MODEL)
    for _ in range(20):
        with pytest.raises(TooManyAtOnceError):
            limiter.hold(person, RequestClass.MODEL)
    release()

    for _ in range(3):
        limiter.hold(_principal(), RequestClass.MODEL)


def test_giving_a_place_back_twice_does_not_make_room_for_two() -> None:
    limiter = _limiter(_limits(places=(3, 3, 3)), Clock())
    person = _principal()
    releases = [limiter.hold(person, RequestClass.MODEL) for _ in range(3)]
    releases[0]()
    releases[0]()
    limiter.hold(person, RequestClass.MODEL)

    with pytest.raises((ServerBusyError, TooManyAtOnceError)):
        limiter.hold(person, RequestClass.MODEL)


def test_a_class_without_places_is_not_limited_by_how_much_runs() -> None:
    limiter, person = _limiter(_limits(), Clock()), _principal()

    for _ in range(100):
        limiter.hold(person, RequestClass.READ)


# ------------------------------------------------------------------------- the memory store
def test_two_requests_at_the_same_moment_cannot_both_take_the_last_one() -> None:
    store, quota = MemoryLimitStore(Clock()), Quota(50, A_MINUTE)
    allowed: list[bool] = []
    start = threading.Barrier(8)

    def take() -> None:
        start.wait()
        for _ in range(25):
            allowed.append(store.take([Bucket("one", quota)]).allowed)

    threads = [threading.Thread(target=take) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert allowed.count(True) == 50


def test_ever_new_addresses_do_not_fill_the_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MemoryLimitStore, "MAX_BUCKETS", 100)
    store, quota = MemoryLimitStore(Clock()), Quota(2, A_MINUTE)
    for _ in range(2):
        store.take([Bucket("busy", quota)])
    for number in range(1_000):
        store.take([Bucket(f"address:{number}", quota)])

    assert len(store._full_at) <= 100
    assert not store.take([Bucket("busy", quota)]).allowed  # the one that is used up is kept


# ------------------------------------------------------------------------ without the server
class UnsteadyStore(MemoryLimitStore):
    """A shared store that can be lost."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.lost = False
        self.asked = 0

    def _answer(self) -> None:
        self.asked += 1
        if self.lost:
            raise StoreUnavailableError

    def take(self, buckets: Sequence[Bucket]) -> Taken:
        self._answer()
        return super().take(buckets)

    def hold(self, places: Sequence[Place]) -> Release:
        self._answer()
        return super().hold(places)


def _standby(clock: Clock) -> tuple[StandbyLimitStore, UnsteadyStore]:
    shared = UnsteadyStore(clock)
    store = StandbyLimitStore(shared, MemoryLimitStore(clock), share=0.5, clock=clock.seconds)
    return store, shared


def test_without_the_shared_store_each_process_goes_on_with_stricter_limits() -> None:
    clock = Clock()
    store, shared = _standby(clock)
    bucket = Bucket("one", Quota(10, A_MINUTE))
    shared.lost = True

    assert [store.take([bucket]).allowed for _ in range(10)].count(True) == 5
    releases = [store.hold([Place("place", 4)]) for _ in range(2)]
    with pytest.raises(NoPlaceError):
        store.hold([Place("place", 4)])
    for release in releases:
        release()


def test_a_limit_never_shrinks_to_nothing_without_the_shared_store() -> None:
    store, shared = _standby(Clock())
    shared.lost = True

    assert store.take([Bucket("one", Quota(1, A_MINUTE))]).allowed
    store.hold([Place("place", 1)])


def test_the_loss_and_the_return_of_the_shared_store_are_logged_once() -> None:
    clock = Clock()
    store, shared = _standby(clock)
    bucket = Bucket("one", Quota(1000, A_MINUTE))
    with captured(TracerProvider()) as telemetry:
        shared.lost = True
        for _ in range(20):
            store.take([bucket])
            clock.forward(1)
        shared.lost = False
        for _ in range(20):
            store.take([bucket])
            clock.forward(1)

    events = [entry["event"] for entry in telemetry.log_records]
    assert events.count("limits.shared_store_lost") == 1
    assert events.count("limits.shared_store_back") == 1


def test_a_lost_store_is_asked_now_and_then_and_not_by_every_request() -> None:
    clock = Clock()
    store, shared = _standby(clock)
    shared.lost = True
    for _ in range(100):
        store.take([Bucket("one", Quota(1000, A_MINUTE))])
    assert shared.asked == 1

    clock.forward(5)
    for _ in range(100):
        store.take([Bucket("one", Quota(1000, A_MINUTE))])
    assert shared.asked == 2


def test_a_full_place_is_not_mistaken_for_a_lost_store() -> None:
    store, shared = _standby(Clock())
    store.hold([Place("place", 1)])

    for _ in range(3):
        with pytest.raises(NoPlaceError):
            store.hold([Place("place", 1)])
    assert shared.asked == 4


def test_a_place_goes_back_to_the_store_it_came_from() -> None:
    clock = Clock()
    store, shared = _standby(clock)
    release = store.hold([Place("place", 1)])
    shared.lost = True
    release()
    shared.lost = False

    store.hold([Place("place", 1)])
