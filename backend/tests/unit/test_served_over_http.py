"""The API behind the server it is deployed with (SEC-RQ-3, SEC-RQ-6). Everything else is tested
without one; what is here depends on when the server reads a body and what it adds itself."""

import re
import shlex
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[3]
UPLOADS = "/api/v1/workspaces/11111111-1111-4111-8111-111111111111/uploads"


@pytest.fixture
def address(app: FastAPI) -> Iterator[tuple[str, int]]:
    listener = socket.create_server(("127.0.0.1", 0))
    config = uvicorn.Config(app, server_header=False, proxy_headers=False, log_level="critical")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    until = time.monotonic() + 10
    while not server.started and time.monotonic() < until:
        time.sleep(0.02)
    yield listener.getsockname()
    server.should_exit = True
    thread.join(10)


def _answer(address: tuple[str, int], request: bytes) -> str:
    with socket.create_connection(address, timeout=10) as connection:
        connection.sendall(request)
        return connection.recv(65536).decode()


def test_a_stranger_is_refused_before_the_file_has_been_sent(address: tuple[str, int]) -> None:
    head = (
        f"POST {UPLOADS} HTTP/1.1\r\nHost: testserver\r\n"
        "Content-Type: multipart/form-data; boundary=x\r\nContent-Length: 40000000\r\n\r\n--x\r\n"
    )

    assert _answer(address, head.encode()).startswith("HTTP/1.1 401 ")


def test_the_server_does_not_say_what_it_is(address: tuple[str, int]) -> None:
    answer = _answer(address, b"GET /api/v1/health HTTP/1.1\r\nHost: testserver\r\n\r\n")

    assert answer.startswith("HTTP/1.1 200 ")
    assert "uvicorn" not in answer.lower()
    assert not re.search(r"^server:", answer, re.MULTILINE | re.IGNORECASE)


def test_the_image_starts_the_server_as_tested_here() -> None:
    """By default uvicorn names itself, and believes X-Forwarded-For from the same machine."""
    dockerfile = (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    [command] = re.findall(r"^CMD \[(.+)\]$", dockerfile, re.MULTILINE)
    options = shlex.split(command.replace(",", " "))

    assert {"--no-server-header", "--no-proxy-headers"} <= set(options)
