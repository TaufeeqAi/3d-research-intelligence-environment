"""Rules for provider keys and task choices (ADR-027)."""

from uuid import uuid4

import pytest

from app.domain.ai.models import (
    PROVIDERS,
    TASKS,
    ChoiceKind,
    ModelTask,
    ProviderId,
    TaskChoice,
    check_independence,
    clean_key,
    clean_label,
    key_hint,
)
from app.domain.common.errors import InvalidInputError


def test_a_model_choice_names_a_credential_and_a_model() -> None:
    credential = uuid4()
    TaskChoice(ChoiceKind.MODEL, credential, "llama-3.3-70b-versatile")  # gitleaks:allow
    with pytest.raises(InvalidInputError):
        TaskChoice(ChoiceKind.MODEL, credential, None)
    with pytest.raises(InvalidInputError):
        TaskChoice(ChoiceKind.MODEL, None, "gpt-5")
    with pytest.raises(InvalidInputError):
        TaskChoice(ChoiceKind.BUILTIN, credential, None)
    with pytest.raises(InvalidInputError):
        TaskChoice(ChoiceKind.MODEL, credential, "two words")
    with pytest.raises(InvalidInputError):
        TaskChoice(ChoiceKind.BUILTIN, max_output_tokens=10)


def test_only_the_support_check_can_be_switched_off() -> None:
    TaskChoice(ChoiceKind.NONE).allowed_for(ModelTask.SUPPORT_CHECK)
    with pytest.raises(InvalidInputError):
        TaskChoice(ChoiceKind.NONE).allowed_for(ModelTask.EXTRACTION)
    with pytest.raises(InvalidInputError):
        TaskChoice(ChoiceKind.BUILTIN).allowed_for(ModelTask.SUPPORT_CHECK)
    assert all(ChoiceKind.MODEL in spec.kinds for spec in TASKS.values())


def test_the_support_check_uses_another_model_than_the_work_it_checks() -> None:
    groq = (ProviderId.GROQ, "llama-3.3-70b-versatile")
    other = (ProviderId.GROQ, "openai/gpt-oss-120b")
    check_independence({ModelTask.EXTRACTION: groq, ModelTask.SUPPORT_CHECK: other})
    check_independence({ModelTask.EXTRACTION: groq, ModelTask.SUPPORT_CHECK: None})
    # The same model name at another provider is a different model.
    check_independence(
        {ModelTask.EXTRACTION: groq, ModelTask.SUPPORT_CHECK: (ProviderId.OPENROUTER, groq[1])}
    )
    for task in (ModelTask.EXTRACTION, ModelTask.ANSWER_DRAFTING):
        with pytest.raises(InvalidInputError, match="different model"):
            check_independence({task: groq, ModelTask.SUPPORT_CHECK: groq})


def test_keys_and_names_are_cleaned_and_only_a_hint_is_kept() -> None:
    groq = PROVIDERS[ProviderId.GROQ]
    assert clean_key("  gsk_abc123  ", groq) == "gsk_abc123"
    with pytest.raises(InvalidInputError):
        clean_key("", groq)
    with pytest.raises(InvalidInputError):
        clean_key("two parts", groq)
    assert clean_key(None, PROVIDERS[ProviderId.OLLAMA]) is None
    assert clean_label("  Groq   (lab) ") == "Groq (lab)"
    with pytest.raises(InvalidInputError):
        clean_label(" ")
    assert key_hint("gsk_0123456789abcdefWXYZ") == "…WXYZ"
    # A short key gives nothing away.
    assert key_hint("short-key") == "…"
    assert key_hint(None) is None


def test_every_provider_speaks_a_known_protocol() -> None:
    for spec in PROVIDERS.values():
        assert spec.base_url or spec.base_url_editable or spec.id is ProviderId.ANTHROPIC
        if spec.base_url:
            assert spec.base_url.startswith(("https://", "http://127.0.0.1"))
    free = {p.id for p in PROVIDERS.values() if p.free_tier}
    assert {ProviderId.GROQ, ProviderId.OPENROUTER, ProviderId.OLLAMA} <= free
