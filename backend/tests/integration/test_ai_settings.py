"""Provider keys and the model each task uses (ADR-027), against the real database.

The provider is a stand-in, so no request leaves the machine. What is checked:

* a key is checked with the provider before it is stored, stored only sealed, and never returned
  by the API or written to the activity log;
* a key the provider refuses is not stored;
* only organization administrators store keys; a workspace's managers may override a task;
* a task follows the workspace's choice, then the organization's, then the server's;
* the support check may not use the model whose work it checks;
* a key that a task uses cannot be removed;
* the worker's adapters follow the workspace's choice, with the key opened only then;
* another tenant can neither see nor use the keys.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.application.ai.routing import BuiltinAdapters, DefaultAdapters, RoutedTaskModels
from app.application.ai.service import AiSettingsService
from app.application.ports import ModelEndpoint, ModelInfo
from app.composition import server_choices
from app.core.config import Settings
from app.domain.ai.models import PROVIDERS, ProviderCheckFailed, ProviderId
from app.domain.ingestion.models import IngestionFailure
from app.domain.research.counterevidence import CueJudge
from app.infrastructure.extraction.builtin import BuiltinExtractor
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.secrets.cipher import EnvelopeCipher
from app.infrastructure.synthesis.extractive import ExtractiveSynthesizer
from tests.integration.conftest import Lab

GROQ_KEY = "gsk_test_" + "x" * 30 + "Ab12"
OTHER_KEY = "gsk_test_" + "y" * 30 + "Cd34"
MODELS = ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "qwen/qwen3-32b"]


class FakeGateway:
    """Accepts any key that does not start with "bad"."""

    def __init__(self) -> None:
        self.calls: list[ModelEndpoint] = []

    def check_base_url(self, provider: ProviderId, base_url: str | None) -> str | None:
        spec = PROVIDERS[provider]
        return base_url if spec.base_url_editable else spec.base_url

    def list_models(self, endpoint: ModelEndpoint) -> list[ModelInfo]:
        self.calls.append(endpoint)
        if endpoint.api_key and endpoint.api_key.startswith("bad"):
            raise ProviderCheckFailed("Groq rejected the key (401)", rejected=True)
        return [ModelInfo(model, free=True) for model in MODELS]


@dataclass
class FakeAdapter:
    task: str
    endpoint: ModelEndpoint
    model: str
    max_output_tokens: int | None


@dataclass
class FakeFactory:
    built: list[FakeAdapter] = field(default_factory=list)

    def _made(self, task: str, endpoint: ModelEndpoint, model: str, tokens: int | None) -> Any:
        adapter = FakeAdapter(task, endpoint, model, tokens)
        self.built.append(adapter)
        return adapter

    def extractor(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: Any = None
    ) -> Any:
        return self._made("extraction", endpoint, model, max_output_tokens)

    def support_verifier(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: Any = None
    ) -> Any:
        return self._made("support_check", endpoint, model, max_output_tokens)

    def synthesizer(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: Any = None
    ) -> Any:
        return self._made("answer_drafting", endpoint, model, max_output_tokens)

    def counter_judge(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: Any = None
    ) -> Any:
        return self._made("counter_evidence", endpoint, model, max_output_tokens)

    def community_reporter(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: Any = None
    ) -> Any:
        return self._made("theme_reports", endpoint, model, max_output_tokens)


@pytest.fixture(scope="module")
def cipher() -> EnvelopeCipher:
    return EnvelopeCipher(os.urandom(32))


@pytest.fixture
def gateway(
    client: TestClient, app_engine: Engine, cipher: EnvelopeCipher
) -> Iterator[FakeGateway]:
    """The API's settings service, with a ready master key and the stand-in provider."""
    fake = FakeGateway()
    state = client.app.state  # type: ignore[attr-defined]
    original = state.ai_settings
    settings = Settings(_env_file=None, environment="test")
    state.ai_settings = AiSettingsService(
        PostgresUnitOfWorkFactory(app_engine), cipher, fake, server_choices(settings)
    )
    yield fake
    state.ai_settings = original


def _org(lab: Lab) -> str:
    return f"/organizations/{lab.organization_id}/ai"


def _add(lab: Lab, key: str = GROQ_KEY, label: str = "Groq", expected: int = 201) -> Any:
    response = lab.admin.request(
        "POST",
        f"{_org(lab)}/credentials",
        {"provider": "groq", "label": label, "api_key": key},
    )
    assert response.status_code == expected, response.text
    return response.json()


def _choose(api: Any, path: str, body: dict[str, Any], expected: int) -> Any:
    response = api.request("PUT", path, body)
    assert response.status_code == expected, response.text
    return response.json() if response.content else None


def _task(settings: dict[str, Any], task: str) -> dict[str, Any]:
    return next(item for item in settings["tasks"] if item["task"] == task)


# --------------------------------------------------------------------------------- keys
def test_a_key_is_checked_stored_sealed_and_never_returned(
    alpha: Lab, gateway: FakeGateway, owner_engine: Engine
) -> None:
    response = alpha.admin.request(
        "POST",
        f"{_org(alpha)}/credentials",
        {"provider": "groq", "label": "Groq", "api_key": GROQ_KEY},
    )
    assert response.status_code == 201, response.text
    assert GROQ_KEY not in response.text
    created = response.json()
    assert created["credential"]["key_hint"] == "…Ab12"
    assert created["credential"]["status"] == "active"
    assert [m["id"] for m in created["models"]] == MODELS
    assert gateway.calls[-1].api_key == GROQ_KEY

    listing = alpha.viewer.request("GET", f"{alpha.base}/ai")
    assert listing.status_code == 200
    assert GROQ_KEY not in listing.text
    [credential] = listing.json()["credentials"]
    assert credential["provider"] == "groq"

    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT ciphertext, wrapped_key, master_key_id FROM provider_credentials "
                "WHERE id = :id"
            ),
            {"id": credential["id"]},
        ).one()
        logged = connection.execute(
            text(
                "SELECT before_summary::text, after_summary::text FROM audit_events "
                "WHERE object_id = :id"
            ),
            {"id": credential["id"]},
        ).all()
    assert GROQ_KEY.encode() not in bytes(row.ciphertext)
    assert row.master_key_id
    assert logged
    assert all(GROQ_KEY not in (before or "") + (after or "") for before, after in logged)


def test_a_key_the_provider_refuses_is_not_stored(alpha: Lab, gateway: FakeGateway) -> None:
    refused = _add(alpha, key="bad-key-0000000000000000", expected=422)
    assert refused["code"] == "provider_check_failed"
    assert "rejected" in refused["detail"]
    assert alpha.admin.get(f"{alpha.base}/ai")["credentials"] == []


def test_only_organization_administrators_store_keys(alpha: Lab, gateway: FakeGateway) -> None:
    response = alpha.researcher.request(
        "POST",
        f"{_org(alpha)}/credentials",
        {"provider": "groq", "label": "x", "api_key": GROQ_KEY},
    )
    assert response.status_code == 403
    viewed = alpha.viewer.get(f"{alpha.base}/ai")
    assert viewed["can_manage_organization"] is False
    assert viewed["can_manage_workspace"] is False
    assert alpha.admin.get(f"{alpha.base}/ai")["can_manage_organization"] is True


def test_a_replaced_key_gets_a_new_version_and_hint(alpha: Lab, gateway: FakeGateway) -> None:
    created = _add(alpha)["credential"]
    response = alpha.admin.request(
        "PATCH", f"{_org(alpha)}/credentials/{created['id']}", {"api_key": OTHER_KEY}
    )
    assert response.status_code == 200, response.text
    assert OTHER_KEY not in response.text
    replaced = response.json()["credential"]
    assert (replaced["version"], replaced["key_hint"]) == (2, "…Cd34")
    renamed = alpha.admin.request(
        "PATCH", f"{_org(alpha)}/credentials/{created['id']}", {"label": "Groq (lab)"}
    ).json()["credential"]
    assert (renamed["label"], renamed["version"]) == ("Groq (lab)", 2)


def test_a_stored_key_is_not_sent_to_an_address_the_caller_chooses(
    alpha: Lab, gateway: FakeGateway
) -> None:
    """A key is never shown again. An administrator who moved the endpoint to a server of their
    own would read it there, so the key must be typed again for another server."""
    created = alpha.admin.request(
        "POST",
        f"{_org(alpha)}/credentials",
        {
            "provider": "openai_compatible",
            "label": "Lab server",
            "api_key": GROQ_KEY,
            "base_url": "https://llm.example.com/v1",
        },
    ).json()["credential"]
    path = f"{_org(alpha)}/credentials/{created['id']}"
    calls = len(gateway.calls)
    for elsewhere in (
        "https://attacker.example.net/v1",
        "https://llm.example.com:8443/v1",
        "http://llm.example.com/v1",
    ):
        refused = alpha.admin.request("PATCH", path, {"base_url": elsewhere})
        assert refused.status_code == 422, refused.text
        assert "enter the key again" in refused.json()["detail"]
    assert len(gateway.calls) == calls

    # Another path of the same server, or a new key for the new server, is an ordinary change.
    same = alpha.admin.request("PATCH", path, {"base_url": "https://llm.example.com/v2"})
    assert same.status_code == 200, same.text
    moved = alpha.admin.request(
        "PATCH", path, {"base_url": "https://attacker.example.net/v1", "api_key": OTHER_KEY}
    )
    assert moved.status_code == 200, moved.text
    assert gateway.calls[-1].api_key == OTHER_KEY


def test_a_check_that_the_provider_refuses_marks_the_key_rejected(
    alpha: Lab, gateway: FakeGateway, cipher: EnvelopeCipher, app_engine: Engine
) -> None:
    created = _add(alpha)["credential"]
    # The key was revoked at the provider since it was stored.
    gateway.list_models = lambda endpoint: (_ for _ in ()).throw(  # type: ignore[method-assign]
        ProviderCheckFailed("Groq rejected the key (401)", rejected=True)
    )
    checked = alpha.admin.post(f"{_org(alpha)}/credentials/{created['id']}/check", {}, 200)
    assert checked["credential"]["status"] == "rejected"
    assert checked["credential"]["check_error"] == "Groq rejected the key (401)"


# ------------------------------------------------------------------------------- choices
def test_a_task_follows_the_workspace_then_the_organization_then_the_server(
    alpha: Lab, gateway: FakeGateway
) -> None:
    credential = _add(alpha)["credential"]
    server = _task(alpha.viewer.get(f"{alpha.base}/ai"), "extraction")
    assert (server["source"], server["effective"]["kind"]) == ("server", "builtin")

    model = {"kind": "model", "credential_id": credential["id"], "model": MODELS[0]}
    _choose(alpha.admin, f"{_org(alpha)}/tasks/extraction", model, 204)
    chosen = _task(alpha.viewer.get(f"{alpha.base}/ai"), "extraction")
    assert chosen["source"] == "organization"
    assert chosen["effective"] == {
        "kind": "model",
        "credential_id": credential["id"],
        "provider": "groq",
        "model": MODELS[0],
        "max_output_tokens": None,
    }

    local = _choose(alpha.admin, f"{alpha.base}/ai/tasks/extraction", {"kind": "builtin"}, 200)
    assert _task(local, "extraction")["source"] == "workspace"
    assert _task(local, "extraction")["effective"]["kind"] == "builtin"

    back = _choose(alpha.admin, f"{alpha.base}/ai/tasks/extraction", {"kind": "inherit"}, 200)
    assert _task(back, "extraction")["source"] == "organization"


def test_choices_are_checked(alpha: Lab, gateway: FakeGateway) -> None:
    credential = _add(alpha)["credential"]
    path = f"{_org(alpha)}/tasks"
    # The support check cannot be the built-in rules, and extraction cannot be switched off.
    _choose(alpha.admin, f"{path}/support_check", {"kind": "builtin"}, 422)
    _choose(alpha.admin, f"{path}/extraction", {"kind": "none"}, 422)
    _choose(alpha.admin, f"{path}/extraction", {"kind": "model", "model": MODELS[0]}, 422)
    # A researcher may not set the organization's choice nor override a workspace's.
    model = {"kind": "model", "credential_id": credential["id"], "model": MODELS[0]}
    _choose(alpha.researcher, f"{path}/extraction", model, 403)
    _choose(alpha.researcher, f"{alpha.base}/ai/tasks/extraction", model, 403)


def test_the_support_check_may_not_grade_its_own_model(alpha: Lab, gateway: FakeGateway) -> None:
    credential = _add(alpha)["credential"]
    path = f"{_org(alpha)}/tasks"
    same = {"kind": "model", "credential_id": credential["id"], "model": MODELS[0]}
    _choose(alpha.admin, f"{path}/extraction", same, 204)
    refused = _choose(alpha.admin, f"{path}/support_check", same, 422)
    assert "different model" in refused["detail"]
    other = {**same, "model": MODELS[1]}
    _choose(alpha.admin, f"{path}/support_check", other, 204)
    # The same rule holds for a workspace's override.
    _choose(alpha.admin, f"{alpha.base}/ai/tasks/answer_drafting", other, 422)


def test_a_key_in_use_cannot_be_removed(alpha: Lab, gateway: FakeGateway) -> None:
    credential = _add(alpha)["credential"]
    path = f"{_org(alpha)}/credentials/{credential['id']}"
    model = {"kind": "model", "credential_id": credential["id"], "model": MODELS[0]}
    _choose(alpha.admin, f"{_org(alpha)}/tasks/theme_reports", model, 204)
    response = alpha.admin.request("DELETE", path)
    assert response.status_code == 409
    assert "Theme reports" in response.json()["detail"]
    _choose(alpha.admin, f"{_org(alpha)}/tasks/theme_reports", {"kind": "inherit"}, 204)
    assert alpha.admin.request("DELETE", path).status_code == 204
    assert alpha.admin.get(f"{alpha.base}/ai")["credentials"] == []


def test_the_models_of_a_stored_key_are_listed_with_it(alpha: Lab, gateway: FakeGateway) -> None:
    credential = _add(alpha)["credential"]
    listed = alpha.admin.get(f"{_org(alpha)}/credentials/{credential['id']}/models")
    assert [m["id"] for m in listed["items"]] == MODELS
    assert gateway.calls[-1].api_key == GROQ_KEY
    assert (
        alpha.viewer.request(
            "GET", f"{_org(alpha)}/credentials/{credential['id']}/models"
        ).status_code
        == 403
    )


def test_another_tenant_can_neither_see_nor_use_the_keys(
    alpha: Lab, beta: Lab, gateway: FakeGateway
) -> None:
    credential = _add(alpha)["credential"]
    assert (
        beta.admin.request(
            "GET", f"{_org(alpha)}/credentials/{credential['id']}/models"
        ).status_code
        == 403
    )
    # Beta's own organization cannot name alpha's credential either.
    model = {"kind": "model", "credential_id": credential["id"], "model": MODELS[0]}
    _choose(beta.admin, f"{_org(beta)}/tasks/extraction", model, 404)
    assert beta.admin.get(f"{beta.base}/ai")["credentials"] == []


def test_the_providers_are_listed_with_their_free_tiers(alpha: Lab) -> None:
    providers = {p["id"]: p for p in alpha.viewer.get("/ai/providers")["items"]}
    assert {"anthropic", "openai", "gemini", "groq", "openrouter", "ollama"} <= set(providers)
    assert providers["groq"]["free_tier"] is True
    assert providers["ollama"]["needs_key"] is False
    assert providers["openai_compatible"]["base_url_editable"] is True


# ------------------------------------------------------------------------------- routing
def _routed(app_engine: Engine, cipher: EnvelopeCipher, factory: FakeFactory) -> RoutedTaskModels:
    extractor, synthesizer, judge = BuiltinExtractor(), ExtractiveSynthesizer(), CueJudge()
    defaults = DefaultAdapters(extractor, None, synthesizer, None, judge, None)
    return RoutedTaskModels(
        PostgresUnitOfWorkFactory(app_engine),
        cipher,
        factory,
        defaults,
        BuiltinAdapters(extractor, synthesizer, judge),
    )


def test_the_worker_uses_the_workspace_model_with_the_key_opened_only_then(
    alpha: Lab, gateway: FakeGateway, cipher: EnvelopeCipher, app_engine: Engine
) -> None:
    factory = FakeFactory()
    models = _routed(app_engine, cipher, factory)
    tenant, workspace = alpha.tenant_id, alpha.workspace_id

    extractor, verifier = models.extraction(tenant, workspace)
    assert isinstance(extractor, BuiltinExtractor)
    assert verifier is None
    assert factory.built == []

    credential = _add(alpha)["credential"]
    path = f"{_org(alpha)}/tasks"
    _choose(
        alpha.admin,
        f"{path}/extraction",
        {
            "kind": "model",
            "credential_id": credential["id"],
            "model": MODELS[0],
            "max_output_tokens": 8192,
        },
        204,
    )
    _choose(
        alpha.admin,
        f"{path}/support_check",
        {"kind": "model", "credential_id": credential["id"], "model": MODELS[1]},
        204,
    )
    extractor, verifier = models.extraction(tenant, workspace)
    assert isinstance(extractor, FakeAdapter)
    assert isinstance(verifier, FakeAdapter)
    assert (extractor.model, extractor.max_output_tokens) == (MODELS[0], 8192)
    assert extractor.endpoint.api_key == GROQ_KEY
    assert extractor.endpoint.provider is ProviderId.GROQ
    assert extractor.endpoint.credential_id == UUID(credential["id"])
    assert GROQ_KEY not in repr(extractor.endpoint)
    assert verifier.model == MODELS[1]

    # The workspace overrides extraction with the built-in rules; the check stays.
    _choose(alpha.admin, f"{alpha.base}/ai/tasks/extraction", {"kind": "builtin"}, 200)
    extractor, verifier = models.extraction(tenant, workspace)
    assert isinstance(extractor, BuiltinExtractor)
    assert isinstance(verifier, FakeAdapter)
    # Tasks nobody chose keep the server's adapters.
    assert isinstance(models.counter_judge(tenant, workspace), CueJudge)
    assert models.reporter(tenant, workspace) is None


def test_a_key_that_cannot_be_opened_fails_the_work_instead_of_switching_rules(
    alpha: Lab, gateway: FakeGateway, app_engine: Engine
) -> None:
    credential = _add(alpha)["credential"]
    _choose(
        alpha.admin,
        f"{_org(alpha)}/tasks/answer_drafting",
        {"kind": "model", "credential_id": credential["id"], "model": MODELS[0]},
        204,
    )
    # A server whose master key is not the one that sealed the key.
    models = _routed(app_engine, EnvelopeCipher(os.urandom(32)), FakeFactory())
    with pytest.raises(IngestionFailure) as raised:
        models.answering(alpha.tenant_id, alpha.workspace_id)
    assert "'Groq' cannot be used" in raised.value.detail
