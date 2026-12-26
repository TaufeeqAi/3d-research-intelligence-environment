"""Where this server may connect when a person has typed the address (SEC-PR-7).

The base URL of a model endpoint is typed by an organization administrator and called by the
server, with the organization's key and paper text. On a hosted deployment the address must be a
public one, or the settings page could be used to reach machines inside the network, such as a
cloud metadata service (server-side request forgery).

Checking the address when it is saved is not enough: the name can resolve to something else a
minute later, and the endpoint can answer with a redirect. So the rule is applied where the
connection is made. The name is resolved once per request, every answer must be public, and the
connection goes to an address that was checked, never to the name again. Redirects are not
followed, and a client only ever talks to the origin it was built for.

What such an endpoint sends back is limited too. The timeouts of the HTTP library start again
with every byte, so an endpoint that sends one now and then would hold a worker for ever, and
one that never stops would fill its memory.
"""

import contextlib
import ipaddress
import socket
import time
from collections.abc import Callable, Iterable, Iterator
from typing import Any

import httpx2

from app.domain.ai.models import PROVIDERS

type Resolver = Callable[[str, int], Iterable[str]]

# Addresses of the well-known NAT64 prefix carry an IPv4 address in their last 32 bits, and a
# translating network delivers the connection there.
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
# Azure answers platform requests of a virtual machine at this address, which is not in any
# private range.
_CLOUD_PLATFORM = frozenset({ipaddress.IPv4Address("168.63.129.16")})
_HTTPS_PORT = 443
_MAX_ADDRESSES = 4
# The SDK's own limits: many requests may wait, few connections stay open.
_LIMITS = httpx2.Limits(max_connections=1000, max_keepalive_connections=100)

# The longest answers have some hundred kilobytes; lists of models can have a few megabytes.
MAX_REPLY_BYTES = 32 * 1024 * 1024

_FIXED_BASE_URLS = frozenset(
    spec.base_url for spec in PROVIDERS.values() if spec.base_url and not spec.base_url_editable
)


class EndpointRefused(httpx2.ConnectError):
    """The endpoint leads to an address this server may not call."""


def resolve(host: str, port: int) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def is_public(address: str) -> bool:
    """Whether an address is reachable on the public internet and nowhere else."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip in _CLOUD_PLATFORM:
        return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def _origin(url: httpx2.URL) -> tuple[str, bytes, int]:
    default = _HTTPS_PORT if url.scheme == "https" else 80
    return url.scheme, url.raw_host.lower(), url.port or default


class PublicEndpointTransport(httpx2.BaseTransport):
    """Requests to one https origin, over connections to addresses that were checked."""

    def __init__(
        self,
        base_url: str,
        *,
        resolver: Resolver = resolve,
        inner: httpx2.BaseTransport | None = None,
    ) -> None:
        self._origin = _origin(httpx2.URL(base_url))
        self._resolver = resolver
        self._inner = inner or httpx2.HTTPTransport(limits=_LIMITS)

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        origin = _origin(request.url)
        if origin != self._origin:
            raise EndpointRefused("the request leaves the endpoint it was made for")
        scheme, raw_host, port = origin
        if scheme != "https":
            raise EndpointRefused("this server calls model endpoints over https only")
        host = raw_host.decode("ascii")
        failure: httpx2.TransportError | None = None
        for address in self._addresses(host, port):
            try:
                return self._inner.handle_request(_addressed(request, host, address))
            except (httpx2.ConnectError, httpx2.ConnectTimeout) as error:
                # Nothing was sent yet, so the next address may be tried.
                failure = error
        raise failure or httpx2.ConnectError(f"the host {host} could not be found")

    def _addresses(self, host: str, port: int) -> list[str]:
        try:
            addresses = list(dict.fromkeys(self._resolver(host, port)))
        except (OSError, UnicodeError) as error:
            raise httpx2.ConnectError(f"the host {host} could not be found") from error
        # One private answer refuses the name: a name that mixes the two is not an endpoint
        # anyone needs, and it is how a rebinding attack looks.
        if not all(is_public(address) for address in addresses):
            raise EndpointRefused(f"{host} is a private or local address")
        return addresses[:_MAX_ADDRESSES]

    def close(self) -> None:
        self._inner.close()


def _addressed(request: httpx2.Request, host: str, address: str) -> httpx2.Request:
    """The same request sent to an address. The Host header, the name in the TLS handshake and
    the name the certificate must carry stay those of the endpoint."""
    return httpx2.Request(
        request.method,
        request.url.copy_with(host=address),
        headers=request.headers,
        stream=request.stream,
        extensions={**request.extensions, "sni_hostname": host},
    )


class _BoundedStream(httpx2.SyncByteStream):
    """The body of a reply, up to a size and a time."""

    def __init__(
        self,
        stream: httpx2.SyncByteStream,
        *,
        seconds: float,
        max_bytes: int,
        clock: Callable[[], float],
    ) -> None:
        self._stream = stream
        self._max_bytes = max_bytes
        self._seconds = seconds
        self._clock = clock

    def __iter__(self) -> Iterator[bytes]:
        received = 0
        end = self._clock() + self._seconds
        for chunk in self._stream:
            received += len(chunk)
            if received > self._max_bytes:
                raise httpx2.ReadError("the reply is too large")
            if self._clock() > end:
                raise httpx2.ReadTimeout("the reply takes too long")
            yield chunk

    def close(self) -> None:
        self._stream.close()


def bound_reply(
    seconds: float, *, max_bytes: int = MAX_REPLY_BYTES, clock: Callable[[], float] = time.monotonic
) -> Callable[[httpx2.Response], None]:
    """A response hook that limits how much and for how long an endpoint may send."""

    def limit(response: httpx2.Response) -> None:
        stream = response.stream
        if isinstance(stream, httpx2.SyncByteStream):
            response.stream = _BoundedStream(
                stream, seconds=seconds, max_bytes=max_bytes, clock=clock
            )

    return limit


class EndpointClient(httpx2.Client):
    """Closes its connections once nothing uses it, as the SDK's own client does: clients are
    dropped when a key is replaced, while requests may still be running with them."""

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            if not self.is_closed:
                self.close()


def endpoint_client(
    base_url: str,
    *,
    allow_private: bool,
    timeout: float,
    resolver: Resolver = resolve,
    on_request: Callable[[httpx2.Request], None] | None = None,
) -> httpx2.Client:
    """The HTTP client for a model endpoint. Never follows a redirect.

    The addresses of the known providers are part of this program, so those requests use the
    network settings of the server, a proxy included. A typed address is called directly and
    only at a public address, unless this deployment allows private ones. ``on_request`` sees
    every request before it is sent, for measurements. ``timeout`` also limits a whole reply.
    """
    hooks: dict[str, list[Callable[..., Any]]] = {
        "request": [on_request] if on_request else [],
        "response": [bound_reply(timeout)],
    }
    if allow_private or base_url in _FIXED_BASE_URLS:
        return EndpointClient(
            follow_redirects=False, timeout=timeout, limits=_LIMITS, event_hooks=hooks
        )
    return EndpointClient(
        transport=PublicEndpointTransport(base_url, resolver=resolver),
        follow_redirects=False,
        timeout=timeout,
        event_hooks=hooks,
    )
