"""What happens to a request between the router and its handler (SEC-RQ-1 to SEC-RQ-4, ADR-034).

FastAPI reads the whole body of a request before it runs the dependencies that find out who is
asking. A stranger could therefore make the server store files of any size only to be refused.
:class:`GuardedRoute` turns the order around. Before the handler is called, and before a byte of
the body is read, the guard

1. finds out who is asking, and counts the attempts that fail by network address;
2. counts the request against the quotas of its class;
3. takes a place for work that runs long;
4. compares the announced size of the body with the limit.

While the request runs it limits the size and the duration of the body as it arrives, whatever
was announced, and the time until the answer starts. An answer that has started is not cut,
however long it takes, as long as the client reads it: streamed answers and downloads do.
"""

import asyncio
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any, cast

import anyio.to_thread
from anyio import CapacityLimiter
from fastapi import Request
from fastapi.dependencies.utils import get_dependant, solve_dependencies
from fastapi.routing import APIRoute
from starlette.responses import Response
from starlette.types import Message, Receive, Scope, Send

from app.api.classes import UPLOADS_A_FILE, class_of
from app.api.client_address import Network, client_address
from app.api.dependencies import PrincipalDep
from app.api.errors import SlowAnswerError, SlowRequestError
from app.api.json_limits import unusable_json
from app.application.limits import (
    RateLimitedError,
    Release,
    RequestClass,
    RequestLimiter,
    ServerBusyError,
    TooManyAtOnceError,
)
from app.core.logging import get_logger
from app.core.metrics import count_refused
from app.domain.common.errors import (
    DomainError,
    InvalidInputError,
    PayloadTooLargeError,
    UnauthenticatedError,
)
from app.domain.identity.models import Principal

logger = get_logger(__name__)

# What a multipart body holds besides the file: boundaries, headers and the form fields.
FORM_ALLOWANCE = 64 * 1024
# A client that takes nothing of its answer for this long is gone or wants to hold on to it.
STALLED_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class RequestBounds:
    """Sizes in bytes, times in seconds."""

    json_bytes: int
    upload_bytes: int
    # The longest pause between two parts of a body, and the longest time for a JSON body.
    pause_seconds: float
    upload_seconds: float
    # Until the answer starts, without the time the client took to send its request.
    answer_seconds: float
    model_answer_seconds: float


class _StalledClientError(Exception):
    """The client stopped reading its answer."""


# --------------------------------------------------------------------------------- the place
class RunningWork:
    """The place a request holds. The guard gives it back when the answer has been sent, unless
    the handler takes it over for work that goes on after that."""

    def __init__(self, release: Release) -> None:
        self._release = release
        self.taken_over = False

    def take_over(self) -> Release:
        """The caller now has to give the place back, whatever happens to its work."""
        self.taken_over = True
        return self._release


def running_work(request: Request) -> RunningWork:
    """The place of this request, for handlers that start work of their own (a dependency)."""
    return cast(RunningWork, request.state.running_work)


# -------------------------------------------------------------------------------- the caller
def _signed_in(principal: PrincipalDep) -> None:
    """Exists for its parameter: resolving it signs the caller in as every route would."""


_SIGNED_IN = get_dependant(path="/", call=_signed_in)


async def _resolve_principal(request: Request) -> Principal:
    async with AsyncExitStack() as stack:
        request.scope["fastapi_inner_astack"] = stack
        request.scope["fastapi_function_astack"] = stack
        solved = await solve_dependencies(
            request=request,
            dependant=_SIGNED_IN,
            dependency_overrides_provider=request.app,
            async_exit_stack=stack,
            embed_body_fields=False,
        )
    return cast(Principal, solved.values["principal"])


# ------------------------------------------------------------------------------ one request
class _Exchange:
    """The messages of one request on their way in and out."""

    def __init__(
        self,
        receive: Receive,
        send: Send,
        clock: asyncio.Timeout,
        *,
        answer_seconds: float,
        body_limit: int,
        body_seconds: float,
        pause_seconds: float,
    ) -> None:
        self._receive = receive
        self._send = send
        self._clock = clock
        self._answer_seconds = answer_seconds
        self._body_limit = body_limit
        self._body_seconds = body_seconds
        self._pause_seconds = pause_seconds
        self._body_started: float | None = None
        self._body_size = 0
        self._body_ended = False
        # Set when the request was refused while it ran. The handler may answer with an error
        # of its own then (FastAPI does, for a body that cannot be read); it is not sent.
        self.refusal: DomainError | None = None
        self.abandoned = False
        self.headers: Mapping[str, str] = {}

    def _allow(self, seconds: float | None) -> None:
        """Restart the clock of the handler, or stop it with None."""
        if not self._clock.expired():
            when = None if seconds is None else asyncio.get_running_loop().time() + seconds
            self._clock.reschedule(when)

    def refuse(self, error: DomainError, reason: str | None) -> DomainError:
        if self.refusal is None:
            self.refusal = error
            if reason is not None:
                count_refused(reason)
        return error

    # --------------------------------------------------------------------------- in
    def check_announced(self, scope: Scope) -> None:
        """Refuse a body that says it is too large before any of it is read."""
        for name, value in scope["headers"]:
            if name == b"content-length" and value.isdigit() and int(value) > self._body_limit:
                raise self.refuse(self._too_large(), "body_too_large")

    def _too_large(self) -> PayloadTooLargeError:
        return PayloadTooLargeError(
            f"the request is larger than the limit of {self._body_limit} bytes"
        )

    async def receive(self) -> Message:
        if self._body_ended or self.abandoned:
            return await self._receive()  # waits until the client goes away
        loop = asyncio.get_running_loop()
        if self._body_started is None:
            self._body_started = loop.time()
        left = self._body_started + self._body_seconds - loop.time()
        self._allow(None)  # the client's time, not the handler's
        try:
            async with asyncio.timeout(max(0.0, min(left, self._pause_seconds))):
                message = await self._receive()
        except TimeoutError:
            raise self.refuse(
                SlowRequestError("The request took too long to arrive. Try again."), "timeout"
            ) from None
        self._allow(self._answer_seconds)
        if message["type"] == "http.request":
            self._body_size += len(message.get("body", b""))
            if self._body_size > self._body_limit:
                raise self.refuse(self._too_large(), "body_too_large")
            self._body_ended = not message.get("more_body", False)
        return message

    # -------------------------------------------------------------------------- out
    async def send(self, message: Message) -> None:
        if self.abandoned or self.refusal is not None or self._clock.expired():
            return
        if message["type"] == "http.response.start":
            self._allow(None)
            message["headers"] = [
                *message.get("headers", []),
                *((name.lower().encode(), value.encode()) for name, value in self.headers.items()),
            ]
        try:
            async with asyncio.timeout(STALLED_SECONDS) as stalled:
                await self._send(message)
        except TimeoutError:
            if stalled.expired():
                raise _StalledClientError from None
            raise


# --------------------------------------------------------------------------------- the guard
class RequestGuard:
    def __init__(
        self,
        limiter: RequestLimiter,
        bounds: RequestBounds,
        *,
        trusted_proxies: tuple[Network, ...] = (),
        asks_a_server: bool = False,
    ) -> None:
        """``asks_a_server``: the limiter waits for a network, so it is called in a thread. It
        gets threads of its own: when every other thread is busy, refusing has to go on."""
        self._limiter = limiter
        self._bounds = bounds
        self._trusted = trusted_proxies
        self._threads = CapacityLimiter(16) if asks_a_server else None
        # Requests that were answered with a timeout while their handler still runs.
        self._abandoned: set[asyncio.Task[None]] = set()

    async def _ask[T](self, question: Callable[..., T], *args: Any) -> T:
        if self._threads is None:
            return question(*args)
        return await anyio.to_thread.run_sync(question, *args, limiter=self._threads)

    def close(self) -> None:
        self._limiter.close()

    # ------------------------------------------------------------------------ admission
    async def _sign_in(self, request: Request, address: str) -> Principal:
        try:
            principal = await _resolve_principal(request)
        except UnauthenticatedError:
            await self._ask(self._limiter.sign_in_failed, address)
            raise
        # Read by ``get_principal``, so that nobody is signed in twice for one request.
        request.state.principal = principal
        return principal

    async def _admit(
        self, request: Request, kind: RequestClass, exchange: _Exchange
    ) -> RunningWork:
        address = client_address(request.scope, self._trusted)
        try:
            if kind is RequestClass.PUBLIC:
                exchange.headers = await self._ask(self._limiter.admit_public, address)
                return RunningWork(_nothing)
            principal = await self._sign_in(request, address)
            exchange.headers = await self._ask(self._limiter.admit, principal, kind)
            return RunningWork(await self._ask(self._limiter.hold, principal, kind))
        except RateLimitedError:
            count_refused("rate_limit")
            raise
        except TooManyAtOnceError, ServerBusyError:
            count_refused("concurrency_limit")
            raise

    async def _work(
        self,
        kind: RequestClass,
        exchange: _Exchange,
        scope: Scope,
        serve: Callable[[Scope, Receive, Send], Any],
    ) -> None:
        request = Request(scope)
        work = await self._admit(request, kind, exchange)
        request.state.running_work = work
        request.state.refuse = exchange.refuse
        try:
            if exchange.abandoned:  # answered while it was still waiting to be let in
                return
            exchange.check_announced(scope)
            if b"%00" in scope["query_string"]:
                raise InvalidInputError("the address contains a character that cannot be stored")
            await serve(scope, exchange.receive, exchange.send)
        finally:
            # Also after a timeout: this is reached when the handler has really ended.
            if not work.taken_over:
                await self._ask(work.take_over())

    # ---------------------------------------------------------------------- supervision
    def _exchange(
        self, operation: str | None, receive: Receive, send: Send, clock: asyncio.Timeout,
        seconds: float,
    ) -> _Exchange:  # fmt: skip
        bounds = self._bounds
        is_file = operation in UPLOADS_A_FILE
        return _Exchange(
            receive,
            send,
            clock,
            answer_seconds=seconds,
            body_limit=bounds.upload_bytes + FORM_ALLOWANCE if is_file else bounds.json_bytes,
            body_seconds=bounds.upload_seconds if is_file else bounds.pause_seconds,
            pause_seconds=bounds.pause_seconds,
        )

    async def run(
        self,
        operation: str | None,
        scope: Scope,
        receive: Receive,
        send: Send,
        serve: Callable[[Scope, Receive, Send], Any],
    ) -> None:
        kind = class_of(operation)
        if kind is RequestClass.EXEMPT:
            await serve(scope, receive, send)
            return
        bounds = self._bounds
        seconds = (
            bounds.model_answer_seconds if kind is RequestClass.MODEL else bounds.answer_seconds
        )
        clock = asyncio.timeout(seconds)
        exchange = self._exchange(operation, receive, send, clock, seconds)
        # A task of its own: a handler that runs in a thread cannot be stopped, so on a timeout
        # the answer must not wait for it. It goes on, and what it holds is given back when it
        # ends. If it were cancelled, its place would be free while its thread still works.
        work = asyncio.create_task(self._work(kind, exchange, scope, serve))
        try:
            async with clock:
                await asyncio.shield(work)
        except TimeoutError:
            if not clock.expired():
                raise  # one that the handler ran into
            exchange.abandoned = True
            self._abandon(work)
            count_refused("timeout")
            raise SlowAnswerError(
                "The server took too long to answer. Try again, or ask for less at once."
            ) from None
        except asyncio.CancelledError:
            exchange.abandoned = True
            self._abandon(work)
            raise
        except _StalledClientError:
            logger.info("http.client_stalled")
            return  # the server closes a connection whose answer is not complete
        except Exception:
            if exchange.refusal is None:
                raise
        if exchange.refusal is not None:
            raise exchange.refusal

    def _abandon(self, work: asyncio.Task[None]) -> None:
        self._abandoned.add(work)

        def ended(task: asyncio.Task[None]) -> None:
            self._abandoned.discard(task)
            if not task.cancelled():
                task.exception()  # looked at, so that the event loop does not report it

        work.add_done_callback(ended)


def _nothing() -> None:
    """The release of a request that holds no place."""


# --------------------------------------------------------------------------------- the route
class _CheckedRequest(Request):
    """A request whose JSON is refused when no part of the application could use it."""

    async def json(self) -> Any:
        value = await super().json()
        problem = unusable_json(value)
        if problem is not None:
            # FastAPI answers "400: error parsing the body" to whatever is raised here. The
            # guard sends this refusal instead.
            raise self.state.refuse(InvalidInputError(problem), None)
        return value


class GuardedRoute(APIRoute):
    """The route class of every router of the API."""

    def get_route_handler(self) -> Callable[[Request], Any]:
        handler = super().get_route_handler()

        async def checked(request: Request) -> Response:
            return await handler(_CheckedRequest(request.scope, request.receive))

        return checked

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["method"] not in (self.methods or ()):
            await super().handle(scope, receive, send)  # 405, and nothing else happens
            return
        guard: RequestGuard = scope["app"].state.request_guard
        await guard.run(self.operation_id, scope, receive, send, super().handle)
