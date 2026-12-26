"""Which network address a request came from (SEC-RQ-2).

``X-Forwarded-For`` is written by proxies, and by anybody who sends a request. It is believed
only as far as it was written by a proxy that the deployment names: starting from the peer of
the connection, each trusted proxy vouches for the entry it added, which is the last one before
its own. The first address that is not a trusted proxy is the client, whatever stands before it.
"""

from collections.abc import Sequence
from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
    ip_network,
)

from starlette.types import Scope

type Address = IPv4Address | IPv6Address
type Network = IPv4Network | IPv6Network

UNKNOWN = "unknown"


def networks(values: Sequence[str]) -> tuple[Network, ...]:
    """``10.0.0.0/8`` or a single address, as the settings name them."""
    return tuple(ip_network(value.strip(), strict=False) for value in values)


def _parse(value: str) -> Address | None:
    text = value.strip()
    if text.startswith("["):  # [2001:db8::1]:443
        text = text[1:].partition("]")[0]
    elif text.count(":") == 1:  # 192.0.2.1:443
        text = text.partition(":")[0]
    try:
        address = ip_address(text)
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _is_trusted(address: Address, trusted: Sequence[Network]) -> bool:
    return any(address in network for network in trusted)


def _counted(address: Address) -> str:
    """What is counted as one client. A single line gets a whole /64 of IPv6 addresses, so
    counting each of them would limit nobody."""
    if isinstance(address, IPv6Address):
        return str(ip_network((address, 64), strict=False))
    return str(address)


def client_address(scope: Scope, trusted: Sequence[Network]) -> str:
    peer = scope.get("client")
    if not peer:
        return UNKNOWN  # a Unix socket: all its requests count together
    current = _parse(peer[0])
    if current is None:
        return str(peer[0])[:100]
    forwarded = [
        entry
        for name, value in scope["headers"]
        if name == b"x-forwarded-for"
        for entry in value.decode("latin-1").split(",")
    ]
    while forwarded and _is_trusted(current, trusted):
        found = _parse(forwarded.pop())
        if found is None:
            break  # not an address: the proxy that passed it on is the last one known
        current = found
    return _counted(current)
