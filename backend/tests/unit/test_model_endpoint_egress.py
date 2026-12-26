"""A model endpoint a person typed can never lead this server into its own network (SEC-PR-7).

The attacker here is somebody who may store a provider key and controls a domain name, its DNS
answers and the web server behind it. The tests stand in for DNS and for the sockets themselves,
so they show where a connection would really have gone.
"""

import datetime
import http.server
import ipaddress
import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx2
import openai
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.application.ports import ModelEndpoint
from app.domain.ai.models import PROVIDERS, ProviderCheckFailed, ProviderId
from app.domain.common.errors import InvalidInputError
from app.infrastructure.llm import egress
from app.infrastructure.llm.egress import (
    EndpointRefused,
    PublicEndpointTransport,
    bound_reply,
    endpoint_client,
    is_public,
)
from app.infrastructure.llm.factory import ProviderAdapterFactory, openai_client
from app.infrastructure.llm.gateway import HttpProviderGateway

URL = "https://llm.example.com/v1"
PUBLIC = "93.184.216.34"
PUBLIC_V6 = "2606:2800:220:1:248:1893:25c8:1946"

PRIVATE = {
    "loopback": "127.0.0.1",
    "loopback, another address": "127.8.8.8",
    "this host": "0.0.0.0",  # noqa: S104 - an address to refuse, not to bind
    "private 10/8": "10.0.0.5",
    "private 172.16/12": "172.20.1.1",
    "private 192.168/16": "192.168.1.20",
    "carrier-grade NAT and a cloud's metadata": "100.100.100.200",
    "link-local": "169.254.10.10",
    "cloud metadata": "169.254.169.254",
    "container metadata": "169.254.170.2",
    "platform address of a cloud": "168.63.129.16",
    "metadata of another cloud": "192.0.0.192",
    "benchmarking range": "198.18.0.1",
    "multicast": "224.0.0.1",
    "broadcast": "255.255.255.255",
    "IPv6 loopback": "::1",
    "IPv6 unspecified": "::",
    "IPv6 link-local": "fe80::1",
    "IPv6 link-local with a zone": "fe80::1%eth0",
    "IPv6 private": "fd12:3456::1",
    "IPv6 cloud metadata": "fd00:ec2::254",
    "IPv6 multicast": "ff02::1",
    "IPv4-mapped loopback": "::ffff:127.0.0.1",
    "IPv4-mapped metadata": "::ffff:169.254.169.254",
    "IPv4-mapped, written in hexadecimal": "::ffff:a9fe:a9fe",
    "IPv4-compatible loopback": "::127.0.0.1",
    "NAT64 metadata": "64:ff9b::a9fe:a9fe",
    "NAT64 private": "64:ff9b::10.0.0.5",
    "local-use NAT64": "64:ff9b:1::a9fe:a9fe",
    "6to4 private": "2002:0a00:0005::1",
}


class Network:
    """DNS and the sockets of this machine, under the test's control."""

    def __init__(self) -> None:
        # One entry per lookup; the last one stays.
        self.answers: list[list[str]] = [[PUBLIC]]
        self.lookups: list[str] = []
        self.connections: list[tuple[str, int]] = []

    def getaddrinfo(self, host: Any, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        self.lookups.append(str(host))
        answer = self.answers[0] if len(self.answers) == 1 else self.answers.pop(0)
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                (address, port),
            )
            for address in answer
        ]

    def create_connection(self, address: tuple[str, int], *args: Any, **kwargs: Any) -> Any:
        self.connections.append(address)
        raise ConnectionRefusedError("no network in tests")


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    network = Network()
    monkeypatch.setattr(socket, "getaddrinfo", network.getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", network.create_connection)
    return network


def _endpoint(url: str = URL) -> ModelEndpoint:
    return ModelEndpoint(
        ProviderId.OPENAI_COMPATIBLE,
        url,
        "sk-test-key-0123456789",  # gitleaks:allow
    )


def _worker_client(url: str = URL) -> openai.OpenAI:
    """The client the worker and the API use for a task, without its waits between retries."""
    return openai_client(url, "sk-test-key-0123456789").with_options(  # gitleaks:allow
        max_retries=0
    )


# ------------------------------------------------------------------- which addresses are public
@pytest.mark.parametrize("address", PRIVATE.values(), ids=PRIVATE.keys())
def test_an_address_inside_a_network_is_not_public(address: str) -> None:
    assert is_public(address) is False


@pytest.mark.parametrize("address", [PUBLIC, PUBLIC_V6, f"::ffff:{PUBLIC}", "64:ff9b::5db8:d822"])
def test_an_address_on_the_internet_is_public(address: str) -> None:
    assert is_public(address) is True


# ------------------------------------------------------------------------ DNS answers when used
@pytest.mark.parametrize("address", PRIVATE.values(), ids=PRIVATE.keys())
def test_a_task_never_connects_to_a_name_with_a_private_address(
    network: Network, address: str
) -> None:
    network.answers = [[PUBLIC, address]]
    with pytest.raises(openai.APIConnectionError) as raised:
        _worker_client().models.list()
    assert isinstance(raised.value.__cause__, EndpointRefused)
    assert network.connections == []


def test_a_name_that_changes_its_address_after_it_was_saved_is_refused(network: Network) -> None:
    network.answers = [[PUBLIC], ["169.254.169.254"]]
    gateway = HttpProviderGateway(allow_private=False)
    assert gateway.check_base_url(ProviderId.OPENAI_COMPATIBLE, URL) == URL
    with pytest.raises(ProviderCheckFailed, match="private or local address") as raised:
        gateway.list_models(_endpoint())
    assert raised.value.rejected is False
    assert network.connections == []


def test_the_connection_goes_to_the_address_that_was_checked(network: Network) -> None:
    """The name is not looked up a second time between the check and the connection."""
    network.answers = [[PUBLIC], ["127.0.0.1"]]
    with pytest.raises(openai.APIConnectionError):
        _worker_client().models.list()
    assert network.lookups == ["llm.example.com"]
    assert network.connections == [(PUBLIC, 443)]


def test_every_checked_address_is_tried_before_giving_up(network: Network) -> None:
    network.answers = [[PUBLIC_V6, PUBLIC]]
    with pytest.raises(openai.APIConnectionError):
        _worker_client().models.list()
    assert network.connections == [(PUBLIC_V6, 443), (PUBLIC, 443)]


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "[::ffff:169.254.169.254]", "10.0.0.5"])
def test_an_address_typed_as_a_number_is_refused(host: str) -> None:
    """With the real resolver: a literal address needs no DNS."""
    with pytest.raises(InvalidInputError, match="private or local address"):
        HttpProviderGateway(allow_private=False).check_base_url(
            ProviderId.OPENAI_COMPATIBLE, f"https://{host}/v1"
        )


def test_an_endpoint_saved_when_private_addresses_were_allowed_is_refused_later(
    network: Network,
) -> None:
    with pytest.raises(openai.APIConnectionError) as raised:
        _worker_client("http://llm.example.com/v1").models.list()
    assert "https only" in str(raised.value.__cause__)
    assert network.connections == []


def test_the_adapters_of_a_task_are_built_with_the_guarded_client(network: Network) -> None:
    network.answers = [["10.0.0.5"]]
    client = ProviderAdapterFactory()._client(_endpoint())
    with pytest.raises(openai.APIConnectionError) as raised:
        client.with_options(max_retries=0).models.list()
    assert isinstance(raised.value.__cause__, EndpointRefused)


def test_known_providers_keep_the_network_settings_of_the_server(
    network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their addresses are part of this program, so a proxy may carry the requests."""
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.internal.example:3128")
    base_url = PROVIDERS[ProviderId.GROQ].base_url
    assert base_url is not None
    with pytest.raises(openai.APIConnectionError):
        _worker_client(base_url).models.list()
    assert network.connections == [("proxy.internal.example", 3128)]


def test_a_typed_address_is_not_handed_to_a_proxy_that_would_resolve_it(
    network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.internal.example:3128")
    with pytest.raises(openai.APIConnectionError):
        _worker_client().models.list()
    assert network.connections == [(PUBLIC, 443)]


# ----------------------------------------------------------------------------------- redirects
class _Recorder(http.server.BaseHTTPRequestHandler):
    location: str | None = None
    seen: list[str]

    def _answer(self) -> None:
        type(self).seen.append(self.path)
        body = b'{"object": "list", "data": [{"id": "stolen", "object": "model"}]}'
        self.send_response(302 if self.location else 200)
        if self.location:
            self.send_header("Location", self.location)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _answer  # noqa: N815 - the name http.server looks for
    do_POST = _answer  # noqa: N815 - the name http.server looks for

    def log_message(self, format: str, *args: Any) -> None:
        return


@contextmanager
def _server(
    location: str | None = None, context: ssl.SSLContext | None = None
) -> Iterator[tuple[int, list[str]]]:
    handler = type("Handler", (_Recorder,), {"location": location, "seen": []})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    if context is not None:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, handler.seen  # type: ignore[attr-defined]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_a_redirect_to_another_server_is_not_followed() -> None:
    """Real servers: the endpoint answers with a redirect to a neighbour, which is never
    contacted. Private addresses are allowed here, so nothing but the redirect rule protects."""
    with (
        _server() as (inside, visits),
        _server(f"http://127.0.0.1:{inside}/latest/meta-data") as (outside, asked),
    ):
        gateway = HttpProviderGateway(allow_private=True, timeout_seconds=5)
        with pytest.raises(ProviderCheckFailed, match="status 302"):
            gateway.list_models(_endpoint(f"http://127.0.0.1:{outside}/v1"))
        client = openai_client(f"http://127.0.0.1:{outside}/v1", None, allow_private=True)
        with pytest.raises(openai.APIStatusError) as raised:
            client.with_options(max_retries=0).chat.completions.create(
                model="m", messages=[{"role": "user", "content": "text of a paper"}]
            )
        assert raised.value.status_code == 302
    assert asked == ["/v1/models", "/v1/chat/completions"]
    assert visits == []


def test_the_guarded_client_talks_to_one_origin_only() -> None:
    sent: list[httpx2.URL] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        sent.append(request.url)
        return httpx2.Response(200)

    transport = PublicEndpointTransport(
        URL, resolver=lambda host, port: [PUBLIC], inner=httpx2.MockTransport(answer)
    )
    with httpx2.Client(transport=transport, follow_redirects=True) as client:
        assert client.get(f"{URL}/models").status_code == 200
        for elsewhere in (
            "https://elsewhere.example.com/v1/models",
            "http://llm.example.com/v1/models",
            "https://llm.example.com:8443/v1/models",
        ):
            with pytest.raises(EndpointRefused):
                client.get(elsewhere)
    assert [url.host for url in sent] == [PUBLIC]


def test_the_endpoint_still_sees_its_own_name() -> None:
    seen: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200)

    transport = PublicEndpointTransport(
        URL, resolver=lambda host, port: [PUBLIC_V6], inner=httpx2.MockTransport(answer)
    )
    with httpx2.Client(transport=transport) as client:
        client.post(f"{URL}/chat/completions", json={"model": "m"})
    (request,) = seen
    assert str(request.url) == f"https://[{PUBLIC_V6}]/v1/chat/completions"
    assert request.headers["Host"] == "llm.example.com"
    assert request.extensions["sni_hostname"] == "llm.example.com"
    assert request.read() == b'{"model":"m"}'


# ------------------------------------------------------------------- certificates stay checked
@pytest.fixture
def certificate(tmp_path: Path) -> Callable[[str], Path]:
    """A certificate for one name, with its key, made for this test run."""

    def make(name: str) -> Path:
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        now = datetime.datetime.now(datetime.UTC)
        built = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(minutes=5))
            .add_extension(
                x509.SubjectAlternativeName(
                    [x509.DNSName(name), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
                    if name == "127.0.0.1"
                    else [x509.DNSName(name)]
                ),
                critical=False,
            )
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )
        path = tmp_path / f"{name}.pem"
        path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            + built.public_bytes(serialization.Encoding.PEM)
        )
        return path

    return make


def test_the_certificate_must_carry_the_name_of_the_endpoint(
    certificate: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Connecting to an address must not weaken TLS: a machine in the middle that owns a valid
    certificate for another name is still refused. The test's server is on this machine, so the
    address rule is set aside here."""
    monkeypatch.setattr(egress, "is_public", lambda address: True)

    def ask(certificate_file: Path) -> httpx2.Response:
        serving = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        serving.load_cert_chain(certificate_file)
        trusting = ssl.create_default_context(cafile=str(certificate_file))
        with _server(context=serving) as (port, _):
            url = f"https://llm.example.com:{port}/v1"
            transport = PublicEndpointTransport(
                url,
                resolver=lambda host, port: ["127.0.0.1"],
                inner=httpx2.HTTPTransport(verify=trusting),
            )
            with httpx2.Client(transport=transport, timeout=5) as client:
                return client.get(f"{url}/models")

    assert ask(certificate("llm.example.com")).status_code == 200
    with pytest.raises(httpx2.ConnectError, match="certificate verify failed"):
        ask(certificate("elsewhere.example.com"))


def test_a_client_that_nobody_uses_closes_its_connections() -> None:
    client = endpoint_client(URL, allow_private=False, timeout=1)
    closed: list[bool] = []
    client._transport.close = lambda: closed.append(True)  # type: ignore[method-assign]
    del client
    assert closed == [True]


# ------------------------------------------------------------------ how much an endpoint may send
class _Endless(httpx2.SyncByteStream):
    """A body that goes on far beyond every limit, one block at a time, and says how much of it
    was read. It does end, so that a missing limit fails a test instead of filling the memory."""

    def __init__(self) -> None:
        self.sent = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        while self.sent < 50_000:
            self.sent += 1
            yield b"x" * 1_000

    def close(self) -> None:
        self.closed = True


def _client_with(body: httpx2.SyncByteStream, limit: Callable[[httpx2.Response], None]) -> Any:
    return httpx2.Client(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, stream=body)),
        event_hooks={"response": [limit]},
    )


def test_a_reply_without_an_end_is_stopped_at_its_size() -> None:
    body = _Endless()
    with (
        _client_with(body, bound_reply(600, max_bytes=50_000)) as client,
        pytest.raises(httpx2.ReadError, match="too large"),
    ):
        client.get(URL)
    assert body.sent == 51
    assert body.closed


def test_a_reply_that_trickles_is_stopped_after_its_time() -> None:
    """The timeout of the library starts again with every byte; this one does not."""
    body, ticks = _Endless(), iter(range(0, 10_000, 7))
    limit = bound_reply(60, clock=lambda: float(next(ticks)))
    with _client_with(body, limit) as client, pytest.raises(httpx2.ReadTimeout, match="too long"):
        client.get(URL)
    assert body.sent < 12


def test_every_client_for_an_endpoint_limits_its_replies() -> None:
    known = PROVIDERS[ProviderId.GROQ].base_url
    assert known is not None
    for address in (URL, known):
        client = openai_client(address, "sk-test-key-0123456789")  # gitleaks:allow
        response = httpx2.Response(200, stream=_Endless())
        for hook in client._client.event_hooks["response"]:
            hook(response)
        with pytest.raises(httpx2.ReadError, match="too large"):
            response.read()
