"""Model providers, the keys an organization stores for them, and the model each task uses.

An organization stores provider keys (one credential per key) and chooses, for each task, the
built-in rules or a model reached through one of its credentials. A workspace may override the
organization's choice; what neither sets falls back to the deployment's own configuration.

A key is never held by these records: the key itself is sealed by the credential cipher and
stored apart from the metadata here, and nothing but a short hint of it is ever shown again.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.domain.common.errors import InvalidInputError


class ProviderCheckFailed(InvalidInputError):  # noqa: N818 - named for what happened
    """A provider did not accept a key or endpoint when it was checked.

    ``rejected`` is true when the provider answered and refused the key; false when it could
    not be reached or answered with an error that says nothing about the key.
    """

    code = "provider_check_failed"

    def __init__(self, detail: str, *, rejected: bool) -> None:
        super().__init__(detail)
        self.rejected = rejected


class ModelTask(StrEnum):
    EXTRACTION = "extraction"
    SUPPORT_CHECK = "support_check"
    ANSWER_DRAFTING = "answer_drafting"
    COUNTER_EVIDENCE = "counter_evidence"
    THEME_REPORTS = "theme_reports"


# The tools a model may call in each task: none. A model that reads documents from outside and can
# also act is one hidden sentence away from acting for the author of the document, so whatever a
# reply asks for is done, or not done, by code (SEC-PR-4). A task without an entry cannot call a
# model at all.
ALLOWED_TOOLS: Mapping[ModelTask, frozenset[str]] = {
    ModelTask.EXTRACTION: frozenset(),
    ModelTask.SUPPORT_CHECK: frozenset(),
    ModelTask.ANSWER_DRAFTING: frozenset(),
    ModelTask.COUNTER_EVIDENCE: frozenset(),
    ModelTask.THEME_REPORTS: frozenset(),
}


class ChoiceKind(StrEnum):
    BUILTIN = "builtin"
    MODEL = "model"
    # Only the support check can be switched off: its items then wait for a person.
    NONE = "none"


class ProviderId(StrEnum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GEMINI = "gemini"
    GROQ = "groq"
    OPENROUTER = "openrouter"
    TOGETHER = "together"
    MISTRAL = "mistral"
    DEEPSEEK = "deepseek"
    CEREBRAS = "cerebras"
    HUGGINGFACE = "huggingface"
    OLLAMA = "ollama"
    OPENAI_COMPATIBLE = "openai_compatible"


class ApiStyle(StrEnum):
    """The wire protocol a provider speaks."""

    ANTHROPIC = "anthropic"
    # The chat completions API that OpenAI defined and most other providers copy.
    OPENAI_CHAT = "openai_chat"


class JsonMode(StrEnum):
    """How a structured reply is requested; the reply is validated by code either way."""

    SCHEMA = "json_schema"
    OBJECT = "json_object"


class CredentialStatus(StrEnum):
    ACTIVE = "active"
    # The provider refused the key at the last check.
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: ProviderId
    name: str
    style: ApiStyle
    # None means the SDK's own endpoint (Anthropic) or that the user supplies it.
    base_url: str | None
    needs_key: bool
    # The user may (Ollama) or must (custom endpoint) give the base URL.
    base_url_editable: bool
    json_mode: JsonMode
    # The provider offers free models or a free tier.
    free_tier: bool
    key_url: str | None
    description: str


def _spec(
    provider: ProviderId,
    name: str,
    description: str,
    *,
    base_url: str | None,
    key_url: str | None,
    style: ApiStyle = ApiStyle.OPENAI_CHAT,
    json_mode: JsonMode = JsonMode.OBJECT,
    free_tier: bool = False,
    needs_key: bool = True,
    base_url_editable: bool = False,
) -> ProviderSpec:
    return ProviderSpec(
        provider, name, style, base_url, needs_key, base_url_editable, json_mode, free_tier,
        key_url, description,
    )  # fmt: skip


PROVIDERS: Mapping[ProviderId, ProviderSpec] = {
    spec.id: spec
    for spec in (
        _spec(
            ProviderId.ANTHROPIC, "Anthropic", "Claude models.",
            style=ApiStyle.ANTHROPIC, base_url=None, json_mode=JsonMode.SCHEMA,
            key_url="https://console.anthropic.com/settings/keys",
        ),
        _spec(
            ProviderId.OPENAI, "OpenAI", "GPT and reasoning models.",
            base_url="https://api.openai.com/v1", json_mode=JsonMode.SCHEMA,
            key_url="https://platform.openai.com/api-keys",
        ),
        _spec(
            ProviderId.GEMINI, "Google Gemini", "Gemini models, with a free tier.",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            json_mode=JsonMode.SCHEMA, free_tier=True,
            key_url="https://aistudio.google.com/apikey",
        ),
        _spec(
            ProviderId.GROQ, "Groq", "Fast open models such as Llama, Qwen and GPT-OSS, with a "
            "free tier.",
            base_url="https://api.groq.com/openai/v1", free_tier=True,
            key_url="https://console.groq.com/keys",
        ),
        _spec(
            ProviderId.OPENROUTER, "OpenRouter", "Hundreds of models behind one key, including "
            "free open models (their names end in :free).",
            base_url="https://openrouter.ai/api/v1", json_mode=JsonMode.SCHEMA, free_tier=True,
            key_url="https://openrouter.ai/keys",
        ),
        _spec(
            ProviderId.TOGETHER, "Together AI", "Open models such as Llama, Qwen and DeepSeek.",
            base_url="https://api.together.xyz/v1",
            key_url="https://api.together.ai/settings/api-keys",
        ),
        _spec(
            ProviderId.MISTRAL, "Mistral", "Mistral's open and commercial models, with a free "
            "plan.",
            base_url="https://api.mistral.ai/v1", free_tier=True,
            key_url="https://console.mistral.ai/api-keys",
        ),
        _spec(
            ProviderId.DEEPSEEK, "DeepSeek", "DeepSeek's chat and reasoning models.",
            base_url="https://api.deepseek.com/v1",
            key_url="https://platform.deepseek.com/api_keys",
        ),
        _spec(
            ProviderId.CEREBRAS, "Cerebras", "Fast open models, with a free tier.",
            base_url="https://api.cerebras.ai/v1", free_tier=True,
            key_url="https://cloud.cerebras.ai",
        ),
        _spec(
            ProviderId.HUGGINGFACE, "Hugging Face", "Open models through Hugging Face inference "
            "providers, with free monthly credits.",
            base_url="https://router.huggingface.co/v1", free_tier=True,
            key_url="https://huggingface.co/settings/tokens",
        ),
        _spec(
            ProviderId.OLLAMA, "Ollama", "Open models running on your own machine. Free, and "
            "nothing leaves the machine.",
            base_url="http://127.0.0.1:11434/v1", json_mode=JsonMode.SCHEMA, free_tier=True,
            needs_key=False, base_url_editable=True, key_url="https://ollama.com/download",
        ),
        _spec(
            ProviderId.OPENAI_COMPATIBLE, "OpenAI-compatible endpoint", "Any other service that "
            "speaks the OpenAI chat completions API, such as vLLM, LM Studio or a company "
            "gateway.",
            base_url=None, needs_key=False, base_url_editable=True, key_url=None,
        ),
    )
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class TaskSpec:
    task: ModelTask
    name: str
    description: str
    kinds: tuple[ChoiceKind, ...]
    # What the choice that is not a model is called on screen.
    builtin_name: str


TASKS: Mapping[ModelTask, TaskSpec] = {
    spec.task: spec
    for spec in (
        TaskSpec(
            ModelTask.EXTRACTION, "Extraction",
            "Reads each paper and proposes its claims, results and entities.",
            (ChoiceKind.BUILTIN, ChoiceKind.MODEL), "Built-in rules",
        ),
        TaskSpec(
            ModelTask.SUPPORT_CHECK, "Support check",
            "Checks on its own that each quotation supports the claim or statement it is cited "
            "for. It must use a different model from extraction and answer drafting.",
            (ChoiceKind.NONE, ChoiceKind.MODEL), "Not checked: items wait for a person",
        ),
        TaskSpec(
            ModelTask.ANSWER_DRAFTING, "Answer drafting",
            "Writes cited answers to questions in the Ask tab.",
            (ChoiceKind.BUILTIN, ChoiceKind.MODEL), "Quotations only (built-in)",
        ),
        TaskSpec(
            ModelTask.COUNTER_EVIDENCE, "Counter-evidence",
            "Looks for passages that contradict or qualify answers and hypotheses.",
            (ChoiceKind.BUILTIN, ChoiceKind.MODEL), "Built-in cue search",
        ),
        TaskSpec(
            ModelTask.THEME_REPORTS, "Theme reports",
            "Writes the summaries of themes found in the knowledge graph.",
            (ChoiceKind.BUILTIN, ChoiceKind.MODEL), "Extractive reports (built-in)",
        ),
    )
}  # fmt: skip

# The support check must not grade the work of the model that produced it.
INDEPENDENT_OF_SUPPORT_CHECK = (ModelTask.EXTRACTION, ModelTask.ANSWER_DRAFTING)

MIN_OUTPUT_TOKENS = 256
MAX_OUTPUT_TOKENS = 200_000
_MODEL_NAME = re.compile(r"^[\x21-\x7e]{1,200}$")
_MAX_KEY_LENGTH = 4096


@dataclass(frozen=True, slots=True)
class TaskChoice:
    """What one task uses: the built-in rules, nothing, or a model through a credential."""

    kind: ChoiceKind
    credential_id: UUID | None = None
    model: str | None = None
    # None means the adapter's own default for the task.
    max_output_tokens: int | None = None

    def __post_init__(self) -> None:
        if self.kind is ChoiceKind.MODEL:
            if self.credential_id is None or not self.model:
                raise InvalidInputError("a model choice needs a credential and a model name")
            if not _MODEL_NAME.fullmatch(self.model):
                raise InvalidInputError("the model name must be 1 to 200 printable characters")
        elif self.credential_id is not None or self.model is not None:
            raise InvalidInputError(f"a '{self.kind.value}' choice names no credential or model")
        if self.max_output_tokens is not None and not (
            MIN_OUTPUT_TOKENS <= self.max_output_tokens <= MAX_OUTPUT_TOKENS
        ):
            raise InvalidInputError(
                f"max_output_tokens must be between {MIN_OUTPUT_TOKENS} and {MAX_OUTPUT_TOKENS}"
            )

    def allowed_for(self, task: ModelTask) -> None:
        if self.kind not in TASKS[task].kinds:
            raise InvalidInputError(f"'{self.kind.value}' is not a choice for {task.value}")


@dataclass(frozen=True, slots=True)
class TaskAssignment:
    """A task's choice for an organization (workspace_id None) or for one workspace."""

    tenant_id: UUID
    organization_id: UUID
    workspace_id: UUID | None
    task: ModelTask
    choice: TaskChoice
    updated_at: datetime
    updated_by: UUID | None


@dataclass(frozen=True, slots=True)
class ProviderCredential:
    """A stored provider key, without the key."""

    id: UUID
    tenant_id: UUID
    organization_id: UUID
    provider: ProviderId
    label: str
    base_url: str | None
    # The last characters of the key, for people to tell keys apart.
    key_hint: str | None
    status: CredentialStatus
    # Raised whenever the key or the endpoint changes, so cached clients are rebuilt.
    version: int
    checked_at: datetime | None
    check_error: str | None
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime

    @property
    def spec(self) -> ProviderSpec:
        return PROVIDERS[self.provider]


@dataclass(frozen=True, slots=True)
class SealedSecret:
    """A key encrypted under a data key, and the data key encrypted under a master key."""

    ciphertext: bytes
    nonce: bytes
    wrapped_key: bytes
    # Which master key wrapped the data key, so master keys can be rotated.
    key_id: str


def secret_context(tenant_id: UUID, organization_id: UUID, credential_id: UUID) -> bytes:
    """Authenticated data bound into the encryption: a sealed key copied to another row,
    organization or tenant does not open."""
    return f"provider-credential:{tenant_id}:{organization_id}:{credential_id}".encode()


def clean_key(api_key: str | None, spec: ProviderSpec) -> str | None:
    key = (api_key or "").strip()
    if not key:
        if spec.needs_key:
            raise InvalidInputError(f"{spec.name} needs an API key")
        return None
    if len(key) > _MAX_KEY_LENGTH or any(ch.isspace() for ch in key) or not key.isprintable():
        raise InvalidInputError("the API key must be one line of printable characters")
    return key


def clean_label(label: str) -> str:
    text = " ".join(label.split())
    if not 1 <= len(text) <= 80:
        raise InvalidInputError("the name must be 1 to 80 characters")
    return text


def key_hint(api_key: str | None) -> str | None:
    """The last four characters, only for a key long enough that they give nothing away."""
    if not api_key:
        return None
    return f"…{api_key[-4:]}" if len(api_key) >= 16 else "…"


def check_independence(models: Mapping[ModelTask, tuple[ProviderId, str] | None]) -> None:
    """The support check may not use the model of a task whose output it checks.

    ``models`` holds the effective (provider, model) of each task, or None when the task uses
    no model.
    """
    checker = models.get(ModelTask.SUPPORT_CHECK)
    if checker is None:
        return
    for task in INDEPENDENT_OF_SUPPORT_CHECK:
        if models.get(task) == checker:
            raise InvalidInputError(
                f"the support check must use a different model from {TASKS[task].name.lower()}"
                f" ({checker[1]})"
            )
