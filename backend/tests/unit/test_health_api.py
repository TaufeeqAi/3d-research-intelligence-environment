from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__
from app.application.system.readiness import ReadinessService
from tests.conftest import StubProbe


def test_health_reports_service_identity(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "research-api",
        "version": __version__,
        "environment": "test",
    }


def test_readiness_is_ok_when_all_dependencies_answer(client: TestClient) -> None:
    response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}


def test_readiness_is_503_when_a_dependency_is_unavailable(app: FastAPI) -> None:
    app.state.readiness = ReadinessService(
        [StubProbe("database", healthy=False), StubProbe("vector_index", healthy=True)]
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "vector_index": "ok"},
    }


def test_openapi_document_is_served_under_the_versioned_prefix(client: TestClient) -> None:
    document = client.get("/api/v1/openapi.json").json()

    assert document["info"]["version"] == __version__
    assert {"getHealth", "getReadiness"} <= {
        operation["operationId"]
        for path in document["paths"].values()
        for operation in path.values()
    }
