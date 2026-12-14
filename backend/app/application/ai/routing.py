"""The adapters a workspace uses for each task (ADR-027).

A task uses, in this order: the workspace's own choice, the organization's choice, or the
deployment's configuration. A choice of a model is turned into an adapter when the work starts,
with the credential's key opened only then and only in memory; it is never put into a job, a
log or a stored record.

There is no quiet fallback: when the model chosen for a task cannot be set up, the work fails
with a provider error that names the credential, rather than running with other rules and
recording a different lineage.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from app.application.ports import (
    CommunityReporter,
    CounterEvidenceJudge,
    CredentialCipher,
    Extractor,
    ModelEndpoint,
    SupportVerifier,
    Synthesizer,
    TaskAdapterFactory,
    UnitOfWork,
    UnitOfWorkFactory,
)
from app.domain.ai.models import (
    ChoiceKind,
    ModelTask,
    ProviderCredential,
    ProviderId,
    TaskChoice,
    secret_context,
)
from app.domain.common.errors import DomainError
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass


@dataclass(frozen=True, slots=True)
class ServerChoice:
    """What the deployment's configuration uses for a task when nobody chose."""

    kind: ChoiceKind
    provider: ProviderId | None = None
    model: str | None = None

    @property
    def model_key(self) -> tuple[ProviderId, str] | None:
        if self.kind is ChoiceKind.MODEL and self.provider and self.model:
            return (self.provider, self.model)
        return None


@dataclass(frozen=True, slots=True)
class DefaultAdapters:
    """The adapters the deployment's configuration builds, used when nobody chose."""

    extractor: Extractor
    extraction_verifier: SupportVerifier | None
    synthesizer: Synthesizer
    answer_verifier: SupportVerifier | None
    judge: CounterEvidenceJudge | None
    reporter: CommunityReporter | None


@dataclass(frozen=True, slots=True)
class BuiltinAdapters:
    """The rules that need no provider, for tasks set to the built-in choice."""

    extractor: Extractor
    synthesizer: Synthesizer
    judge: CounterEvidenceJudge


class FixedTaskModels:
    """The same adapters for every workspace: the deployment's configuration only."""

    def __init__(self, defaults: DefaultAdapters, builtins: BuiltinAdapters) -> None:
        self._defaults = defaults
        self._builtins = builtins

    def extraction(
        self, tenant_id: UUID, workspace_id: UUID
    ) -> tuple[Extractor, SupportVerifier | None]:
        return self._defaults.extractor, self._defaults.extraction_verifier

    def answering(
        self, tenant_id: UUID, workspace_id: UUID
    ) -> tuple[Synthesizer, SupportVerifier | None]:
        return self._defaults.synthesizer, self._defaults.answer_verifier

    def counter_judge(self, tenant_id: UUID, workspace_id: UUID) -> CounterEvidenceJudge:
        return self._defaults.judge or self._builtins.judge

    def reporter(self, tenant_id: UUID, workspace_id: UUID) -> CommunityReporter | None:
        return self._defaults.reporter


@dataclass(frozen=True, slots=True)
class _Resolved:
    choices: Mapping[ModelTask, TaskChoice]
    endpoints: Mapping[UUID, ModelEndpoint]


def effective_choices(
    assignments: Mapping[tuple[ModelTask, bool], TaskChoice],
) -> dict[ModelTask, TaskChoice]:
    """The choice per task: a workspace's (key True) over the organization's (key False)."""
    chosen: dict[ModelTask, TaskChoice] = {}
    for task in ModelTask:
        choice = assignments.get((task, True)) or assignments.get((task, False))
        if choice is not None:
            chosen[task] = choice
    return chosen


class RoutedTaskModels:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        cipher: CredentialCipher,
        factory: TaskAdapterFactory,
        defaults: DefaultAdapters,
        builtins: BuiltinAdapters,
    ) -> None:
        self._uow = uow
        self._cipher = cipher
        self._factory = factory
        self._defaults = defaults
        self._builtins = builtins

    def extraction(
        self, tenant_id: UUID, workspace_id: UUID
    ) -> tuple[Extractor, SupportVerifier | None]:
        resolved = self._resolve(tenant_id, workspace_id)
        extract = resolved.choices.get(ModelTask.EXTRACTION)
        check = resolved.choices.get(ModelTask.SUPPORT_CHECK)
        extractor = self._defaults.extractor
        if extract is not None:
            extractor = (
                self._factory.extractor(
                    *self._model(resolved, extract), max_output_tokens=extract.max_output_tokens
                )
                if extract.kind is ChoiceKind.MODEL
                else self._builtins.extractor
            )
        return extractor, self._verifier(resolved, check, self._defaults.extraction_verifier)

    def answering(
        self, tenant_id: UUID, workspace_id: UUID
    ) -> tuple[Synthesizer, SupportVerifier | None]:
        resolved = self._resolve(tenant_id, workspace_id)
        draft = resolved.choices.get(ModelTask.ANSWER_DRAFTING)
        check = resolved.choices.get(ModelTask.SUPPORT_CHECK)
        synthesizer = self._defaults.synthesizer
        if draft is not None:
            synthesizer = (
                self._factory.synthesizer(
                    *self._model(resolved, draft), max_output_tokens=draft.max_output_tokens
                )
                if draft.kind is ChoiceKind.MODEL
                else self._builtins.synthesizer
            )
        return synthesizer, self._verifier(resolved, check, self._defaults.answer_verifier)

    def counter_judge(self, tenant_id: UUID, workspace_id: UUID) -> CounterEvidenceJudge:
        resolved = self._resolve(tenant_id, workspace_id)
        choice = resolved.choices.get(ModelTask.COUNTER_EVIDENCE)
        if choice is None:
            return self._defaults.judge or self._builtins.judge
        if choice.kind is ChoiceKind.MODEL:
            return self._factory.counter_judge(
                *self._model(resolved, choice), max_output_tokens=choice.max_output_tokens
            )
        return self._builtins.judge

    def reporter(self, tenant_id: UUID, workspace_id: UUID) -> CommunityReporter | None:
        resolved = self._resolve(tenant_id, workspace_id)
        choice = resolved.choices.get(ModelTask.THEME_REPORTS)
        if choice is None:
            return self._defaults.reporter
        if choice.kind is ChoiceKind.MODEL:
            return self._factory.community_reporter(
                *self._model(resolved, choice), max_output_tokens=choice.max_output_tokens
            )
        return None

    # ------------------------------------------------------------------------- internals
    def _verifier(
        self,
        resolved: _Resolved,
        choice: TaskChoice | None,
        default: SupportVerifier | None,
    ) -> SupportVerifier | None:
        if choice is None:
            return default
        if choice.kind is ChoiceKind.MODEL:
            return self._factory.support_verifier(
                *self._model(resolved, choice), max_output_tokens=choice.max_output_tokens
            )
        return None

    @staticmethod
    def _model(resolved: _Resolved, choice: TaskChoice) -> tuple[ModelEndpoint, str]:
        assert choice.credential_id is not None  # noqa: S101 - TaskChoice guarantees it
        assert choice.model is not None  # noqa: S101
        return resolved.endpoints[choice.credential_id], choice.model

    def _resolve(self, tenant_id: UUID, workspace_id: UUID) -> _Resolved:
        with self._uow.begin(tenant_id) as uow:
            workspace = uow.identity.get_workspace(workspace_id)
            if workspace is None:
                return _Resolved({}, {})
            assignments = uow.ai.list_assignments(workspace.organization_id, workspace_id)
            choices = effective_choices(
                {(a.task, a.workspace_id is not None): a.choice for a in assignments}
            )
            endpoints = {
                choice.credential_id: self._endpoint(uow, choice.credential_id)
                for choice in choices.values()
                if choice.credential_id is not None
            }
        return _Resolved(choices, endpoints)

    def _endpoint(self, uow: UnitOfWork, credential_id: UUID) -> ModelEndpoint:
        credential = uow.ai.get_credential(credential_id)
        if credential is None:
            raise IngestionFailure(
                FailureClass.PROVIDER_ERROR, "the provider key chosen for this task was removed"
            )
        return ModelEndpoint(
            provider=credential.provider,
            base_url=credential.base_url,
            api_key=self._open(uow, credential),
            credential_id=credential.id,
            version=credential.version,
        )

    def _open(self, uow: UnitOfWork, credential: ProviderCredential) -> str | None:
        sealed = uow.ai.sealed_secret(credential.id)
        if sealed is None:
            return None
        context = secret_context(credential.tenant_id, credential.organization_id, credential.id)
        try:
            return self._cipher.open(sealed, context)
        except DomainError as error:
            raise IngestionFailure(
                FailureClass.PROVIDER_ERROR,
                f"the provider key '{credential.label}' cannot be used: {error.detail}",
            ) from error
