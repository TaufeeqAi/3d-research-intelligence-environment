"""Counts shared by every API process, in Redis.

Each decision is one Lua script. Redis runs a script without letting another command in between,
so two processes cannot both take the last request of a bucket, and either every bucket of a
request is counted or none. The time comes from Redis too: the clocks of the servers that run
the API may differ.

A place is an entry with an end time in a sorted set. A process renews its places while the work
goes on, so the places of a process that died become free by themselves.
"""

import threading
import uuid
from collections.abc import Callable, Sequence
from typing import Any, cast

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from app.application.limits import (
    MICROSECONDS,
    Bucket,
    Level,
    NoPlaceError,
    Place,
    Release,
    StoreUnavailableError,
    Taken,
)

# Numbers of 16 digits are written with string.format: tostring() would round them.
_NOW = """
local now = tonumber(ARGV[1])
if now == 0 then
  local time = redis.call('TIME')
  now = tonumber(time[1]) * 1000000 + tonumber(time[2])
end
"""

# KEYS: buckets. ARGV: now (0: the time of Redis), and per bucket its window and step in
# microseconds. Returns whether all had room, now, and when each is full.
_TAKE = (
    _NOW
    + """
local full_at, allowed = {}, true
for i, key in ipairs(KEYS) do
  local window, step = tonumber(ARGV[2 * i]), tonumber(ARGV[2 * i + 1])
  full_at[i] = math.max(tonumber(redis.call('GET', key) or '0'), now)
  if full_at[i] + step - window > now then allowed = false end
end
if allowed then
  for i, key in ipairs(KEYS) do
    full_at[i] = full_at[i] + tonumber(ARGV[2 * i + 1])
    local keep = math.ceil((full_at[i] - now) / 1000) + 1000
    redis.call('SET', key, string.format('%.0f', full_at[i]), 'PX', string.format('%.0f', keep))
  end
end
local answer = {allowed and 1 or 0, string.format('%.0f', now)}
for i = 1, #KEYS do answer[i + 2] = string.format('%.0f', full_at[i]) end
return answer
"""
)

# KEYS: places. ARGV: now, the time to live in microseconds, the holder, and the limit of each.
# Returns 0, or the number of the first place that is full.
_HOLD = (
    _NOW
    + """
for i, key in ipairs(KEYS) do
  redis.call('ZREMRANGEBYSCORE', key, '-inf', string.format('%.0f', now))
  if redis.call('ZCARD', key) >= tonumber(ARGV[i + 3]) then return i end
end
local ttl = tonumber(ARGV[2])
for _, key in ipairs(KEYS) do
  redis.call('ZADD', key, string.format('%.0f', now + ttl), ARGV[3])
  redis.call('PEXPIRE', key, string.format('%.0f', math.ceil(ttl / 1000)))
end
return 0
"""
)

# As above, for places this process already holds: no limit is checked, and a place that is
# missing because Redis was restarted is taken again.
_RENEW = (
    _NOW
    + """
local ttl = tonumber(ARGV[2])
for _, key in ipairs(KEYS) do
  redis.call('ZADD', key, string.format('%.0f', now + ttl), ARGV[3])
  redis.call('PEXPIRE', key, string.format('%.0f', math.ceil(ttl / 1000)))
end
return 0
"""
)


def connect(url: str) -> Redis:
    """A client that gives up quickly: a request must not wait long for its limits."""
    return Redis.from_url(
        url,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
        # Once more, at once: the server may have closed a connection that was idle.
        retry=Retry(NoBackoff(), 1),
        health_check_interval=30,
    )


class RedisLimitStore:
    # How long a place outlives a process that died. Renewed three times in that period.
    PLACE_SECONDS = 60.0

    def __init__(
        self,
        client: Redis,
        *,
        prefix: str = "limits:",
        clock: Callable[[], int] | None = None,
        place_seconds: float = PLACE_SECONDS,
    ) -> None:
        """``clock`` replaces the time of Redis in tests."""
        self._client = client
        self._prefix = prefix
        self._clock = clock
        self._place_ttl = int(place_seconds * MICROSECONDS)
        self._take = client.register_script(_TAKE)
        self._hold = client.register_script(_HOLD)
        self._renew = client.register_script(_RENEW)
        self._lock = threading.Lock()
        self._held: dict[str, list[str]] = {}
        self._renewer: threading.Thread | None = None
        self._closed = threading.Event()

    def _now(self) -> int:
        return self._clock() if self._clock is not None else 0

    def _run(self, script: Callable[..., Any], keys: list[str], args: list[Any]) -> Any:
        try:
            return script(keys=keys, args=[self._now(), *args])
        except RedisError as error:
            raise StoreUnavailableError from error

    def reachable(self) -> bool:
        """Whether Redis answers, for monitoring."""
        try:
            return bool(self._client.ping())
        except RedisError:
            return False

    # -------------------------------------------------------------------------- quotas
    def take(self, buckets: Sequence[Bucket]) -> Taken:
        args: list[Any] = []
        for bucket in buckets:
            args += [bucket.quota.window, bucket.quota.step]
        answer = self._run(self._take, [self._prefix + bucket.key for bucket in buckets], args)
        allowed, now, *full_at = (int(value) for value in cast(list[Any], answer))
        return Taken(
            bool(allowed),
            tuple(
                Level.of(at, now, bucket.quota) for at, bucket in zip(full_at, buckets, strict=True)
            ),
        )

    # -------------------------------------------------------------------------- places
    def hold(self, places: Sequence[Place]) -> Release:
        holder = uuid.uuid4().hex
        keys = [self._prefix + place.key for place in places]
        limits = [place.limit for place in places]
        full = int(self._run(self._hold, keys, [self._place_ttl, holder, *limits]))
        if full:
            raise NoPlaceError(full - 1)
        with self._lock:
            self._held[holder] = keys
            if self._renewer is None:
                self._renewer = threading.Thread(
                    target=self._keep_renewing, name="limit-places", daemon=True
                )
                self._renewer.start()

        def release() -> None:
            with self._lock:
                if self._held.pop(holder, None) is None:
                    return
            try:
                with self._client.pipeline(transaction=False) as pipeline:
                    for key in keys:
                        pipeline.zrem(key, holder)
                    pipeline.execute()
            except RedisError:
                # Not renewed any more, so it ends by itself within PLACE_SECONDS.
                return

        return release

    def renew(self) -> None:
        with self._lock:
            held = list(self._held.items())
        for holder, keys in held:
            try:
                self._run(self._renew, keys, [self._place_ttl, holder])
            except StoreUnavailableError:
                return  # tried again after a third of the time to live
            with self._lock:
                given_back = holder not in self._held
            if given_back:  # released while it was being renewed
                self._drop(holder, keys)

    def _drop(self, holder: str, keys: list[str]) -> None:
        try:
            for key in keys:
                self._client.zrem(key, holder)
        except RedisError:
            return  # ends by itself

    def _keep_renewing(self) -> None:
        while not self._closed.wait(self._place_ttl / MICROSECONDS / 3):
            self.renew()

    def close(self) -> None:
        self._closed.set()
        self._client.close()
