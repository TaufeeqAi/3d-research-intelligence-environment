from fastapi.testclient import TestClient


def test_generates_a_request_id_when_none_is_sent(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32


def test_echoes_a_safe_caller_request_id(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"x-request-id": "trace-abc_123"})

    assert response.headers["x-request-id"] == "trace-abc_123"


def test_replaces_an_unsafe_caller_request_id(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"x-request-id": "bad id\nwith newline"})

    assert response.headers["x-request-id"] != "bad id\nwith newline"
    assert len(response.headers["x-request-id"]) == 32


def test_cors_allows_the_web_dev_server_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={"origin": "http://localhost:5173", "access-control-request-method": "GET"},
    )

    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_cors_rejects_unknown_origins(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"origin": "https://evil.example"})

    assert "access-control-allow-origin" not in response.headers
