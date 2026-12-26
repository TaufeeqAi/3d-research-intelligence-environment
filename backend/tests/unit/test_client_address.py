"""Whom a request is counted against (SEC-RQ-2): what a client writes about itself is not
believed, and what the deployment's own proxies write is."""

import pytest

from app.api.client_address import UNKNOWN, client_address, networks
from tests.support.asgi import STRANGER, scope_of

PROXY = "10.0.0.2"
TRUSTED = networks(["10.0.0.0/8", "2001:db8:ffff::/48"])


def _address(*forwarded: str, peer: str | None = PROXY) -> str:
    async def app(*_: object) -> None: ...

    headers = [("x-forwarded-for", value) for value in forwarded]
    return client_address(scope_of(app, "GET", "/", headers, client=peer), TRUSTED)


def test_a_client_that_names_another_address_is_counted_under_its_own() -> None:
    assert _address("198.51.100.1", peer=STRANGER) == STRANGER
    assert _address("10.0.0.2", peer=STRANGER) == STRANGER


def test_no_proxy_is_trusted_unless_it_is_configured() -> None:
    async def app(*_: object) -> None: ...

    for peer in ("127.0.0.1", "10.0.0.2", STRANGER):
        scope = scope_of(app, "GET", "/", {"x-forwarded-for": "198.51.100.1"}, client=peer)
        assert client_address(scope, ()) == peer


def test_the_address_a_trusted_proxy_saw_is_the_client() -> None:
    assert _address(STRANGER) == STRANGER


def test_what_a_client_put_before_the_entry_of_the_proxy_is_ignored() -> None:
    """A proxy appends. Whoever reads the first entry reads what the client wrote."""
    assert _address(f"198.51.100.1, {STRANGER}") == STRANGER
    assert _address("198.51.100.1", STRANGER) == STRANGER
    assert _address(f"10.9.9.9, 198.51.100.1, {STRANGER}") == STRANGER


def test_a_chain_of_trusted_proxies_is_followed_to_its_beginning() -> None:
    assert _address(f"198.51.100.1, {STRANGER}, 10.0.0.9") == STRANGER


@pytest.mark.parametrize("entry", ["", "unknown", "_hidden", "203.0.113.999", "<script>"])
def test_an_entry_that_is_no_address_ends_the_chain(entry: str) -> None:
    assert _address(f"198.51.100.1, {entry}") == PROXY


def test_the_port_of_an_address_does_not_make_it_another_client() -> None:
    assert _address(f"{STRANGER}:51234") == STRANGER
    assert _address("[2001:db8::1]:443") == _address("2001:db8::1")


def test_all_addresses_of_one_line_count_as_one_client() -> None:
    """An IPv6 line has 2^64 addresses. Counted one by one, they would never reach a limit."""
    assert _address(peer="2001:db8:1:2::1") == _address(peer="2001:db8:1:2:ffff::9")
    assert _address(peer="2001:db8:1:2::1") != _address(peer="2001:db8:1:3::1")


def test_an_ipv4_address_written_as_ipv6_is_the_same_client() -> None:
    assert _address(peer="::ffff:203.0.113.7") == STRANGER
    assert _address(STRANGER, peer="::ffff:10.0.0.2") == STRANGER


def test_a_connection_without_an_address_is_still_counted() -> None:
    assert _address(peer=None) == UNKNOWN
