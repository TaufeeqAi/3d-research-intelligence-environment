"""The API refuses callers it cannot identify, before anything touches the database."""

import pytest
from fastapi.testclient import TestClient

PROTECTED = [
    ("get", "/api/v1/me"),
    ("get", "/api/v1/workspaces"),
    ("post", "/api/v1/workspaces"),
    ("get", "/api/v1/workspaces/019b0000-0000-7000-8000-000000000001/papers"),
    ("post", "/api/v1/workspaces/019b0000-0000-7000-8000-000000000001/claims"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_requests_without_credentials_are_rejected(
    client: TestClient, method: str, path: str
) -> None:
    response = client.request(method, path, json={})

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "about:blank",
        "title": "Not authenticated",
        "status": 401,
        "detail": "credentials are required",
        "code": "unauthenticated",
    }


def test_health_stays_public(client: TestClient) -> None:
    assert client.get("/api/v1/health").status_code == 200


def test_every_operation_has_a_stable_identifier(client: TestClient) -> None:
    """Generated clients are named after operation ids, so each route must set one."""
    document = client.get("/api/v1/openapi.json").json()
    operations = [
        operation for methods in document["paths"].values() for operation in methods.values()
    ]

    assert len(operations) >= 25
    for operation in operations:
        assert operation["operationId"].isidentifier()
        assert "_" not in operation["operationId"]
