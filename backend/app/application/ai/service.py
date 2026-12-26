"""Provider keys and the model each task uses: the settings use cases (ADR-027).

Organization administrators store, check, replace and remove provider keys and choose the
organization's models; a workspace's managers may override a choice for their workspace. Keys
are checked with the provider before they are stored, sealed by the credential cipher, and never
returned: a caller sees the provider, a name, the last characters of the key and its status.
Every change is written to the activity log, without the key.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from app.application.access import Clock, open_workspace, utc_now
from app.application.ai.routing import ServerChoice, effective_choices
from app.application.ports import (
    CredentialCipher,
    ModelEndpoint,
    ModelInfo,
    ProviderGateway,
    UnitOfWork,
    UnitOfWorkFactory,
)
from app.domain.ai.models import (
    PROVIDERS,
    TASKS,
    ChoiceKind,
    CredentialStatus,
    ModelTask,
    ProviderCheckFailed,
    ProviderCredential,
    ProviderId,
    ProviderSpec,
    TaskAssignment,
    TaskChoice,
    check_independence,
    clean_key,
    clean_label,
    key_hint,
    secret_context,
)
from app.domain.common.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    UnavailableError,
)
from app.domain.common.ids import new_id
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission, authorize, is_allowed

Source = Literal["workspace", "organization", "server"]


@dataclass(frozen=True, slots=True)
class TaskSetting:
    task: ModelTask
    organization: TaskChoice | None
    workspace: TaskChoice | None
    server: ServerChoice

    @property
    def source(self) -> Source:
        if self.workspace is not None:
            return "workspace"
        return "organization" if self.organization is not None else "server"


@dataclass(frozen=True, slots=True)
class WorkspaceAiSettings:
    organization_id: UUID
    organization_name: str
    workspace_id: UUID
    can_manage_organization: bool
    can_manage_workspace: bool
    # False when the deployment has no master key, so keys cannot be stored.
    key_storage_ready: bool
    credentials: list[ProviderCredential]
    tasks: list[TaskSetting]


@dataclass(frozen=True, slots=True)
class CheckedCredential:
    credential: ProviderCredential
    models: list[ModelInfo]


class AiSettingsService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        cipher: CredentialCipher,
        gateway: ProviderGateway,
        server: Mapping[ModelTask, ServerChoice],
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._cipher = cipher
        self._gateway = gateway
        self._server = server
        self._clock = clock

    @staticmethod
    def providers() -> list[ProviderSpec]:
        return list(PROVIDERS.values())

    # ------------------------------------------------------------------------- reading
    def workspace_settings(self, principal: Principal, workspace_id: UUID) -> WorkspaceAiSettings:
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.READ)
            organization_id = workspace.organization_id
            names = uow.identity.organization_names([organization_id])
            credentials = uow.ai.list_credentials(organization_id)
            assignments = uow.ai.list_assignments(organization_id, workspace_id)
        own = {a.task: a.choice for a in assignments if a.workspace_id is None}
        local = {a.task: a.choice for a in assignments if a.workspace_id is not None}
        return WorkspaceAiSettings(
            organization_id=organization_id,
            organization_name=names.get(organization_id, ""),
            workspace_id=workspace_id,
            can_manage_organization=is_allowed(
                principal, organization_id, Permission.MANAGE_AI_PROVIDERS
            ),
            can_manage_workspace=is_allowed(
                principal, organization_id, Permission.MANAGE_WORKSPACES
            ),
            key_storage_ready=self._cipher.ready,
            credentials=credentials,
            tasks=[
                TaskSetting(task, own.get(task), local.get(task), self._server_choice(task))
                for task in ModelTask
            ],
        )

    def list_models(
        self, principal: Principal, organization_id: UUID, credential_id: UUID
    ) -> list[ModelInfo]:
        """The models a stored key can use, for choosing one. Needs the right to choose."""
        authorize(principal, organization_id, Permission.MANAGE_WORKSPACES)
        with self._uow.begin(principal.tenant_id) as uow:
            credential = self._credential(uow, organization_id, credential_id)
            endpoint = self._endpoint(uow, credential)
        return self._gateway.list_models(endpoint)

    # ----------------------------------------------------------------------- credentials
    def add_credential(
        self,
        principal: Principal,
        organization_id: UUID,
        *,
        provider: ProviderId,
        label: str,
        api_key: str | None,
        base_url: str | None,
    ) -> CheckedCredential:
        """Check the key with the provider, then store it sealed. Nothing is stored when the
        provider refuses it or cannot be reached."""
        authorize(principal, organization_id, Permission.MANAGE_AI_PROVIDERS)
        spec = PROVIDERS[provider]
        name = clean_label(label)
        key = clean_key(api_key, spec)
        url = self._gateway.check_base_url(provider, base_url)
        with self._uow.begin(principal.tenant_id) as uow:
            self._require_organization(uow, organization_id)
            self._require_unique_label(uow, organization_id, name)
        self._require_storage(key)
        credential_id = new_id()
        models = self._gateway.list_models(ModelEndpoint(provider, url, key, credential_id, 1))
        now = self._clock()
        credential = ProviderCredential(
            id=credential_id,
            tenant_id=principal.tenant_id,
            organization_id=organization_id,
            provider=provider,
            label=name,
            base_url=url,
            key_hint=key_hint(key),
            status=CredentialStatus.ACTIVE,
            version=1,
            checked_at=now,
            check_error=None,
            created_at=now,
            created_by=principal.user_id,
            updated_at=now,
        )
        context = secret_context(principal.tenant_id, organization_id, credential_id)
        sealed = self._cipher.seal(key, context) if key is not None else None
        with self._uow.begin(principal.tenant_id) as uow:
            uow.ai.add_credential(credential, sealed)
            uow.activity.record(
                actor=principal,
                action="provider_credential.created",
                object_type="provider_credential",
                object_id=credential_id,
                after=_described(credential),
            )
        return CheckedCredential(credential, models)

    def update_credential(
        self,
        principal: Principal,
        organization_id: UUID,
        credential_id: UUID,
        *,
        label: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> CheckedCredential:
        """Rename a credential, or replace its key or endpoint after checking them."""
        authorize(principal, organization_id, Permission.MANAGE_AI_PROVIDERS)
        with self._uow.begin(principal.tenant_id) as uow:
            before = self._credential(uow, organization_id, credential_id)
            name = clean_label(label) if label is not None else before.label
            if name != before.label:
                self._require_unique_label(uow, organization_id, name)
        new_key = clean_key(api_key, before.spec) if api_key else None
        url = (
            self._gateway.check_base_url(before.provider, base_url)
            if base_url is not None and before.spec.base_url_editable
            else before.base_url
        )
        models: list[ModelInfo] = []
        after = replace(before, label=name)
        sealed = None
        if new_key is not None or url != before.base_url:
            self._require_storage(new_key)
            key = new_key
            if key is None:
                with self._uow.begin(principal.tenant_id) as uow:
                    key = self._endpoint(uow, before).api_key
                if key is not None and not _same_origin(url, before.base_url):
                    # A stored key is never shown again. Sending it to an address the caller
                    # chose would show it to them, so another server needs the key typed again.
                    raise InvalidInputError(
                        "enter the key again to use it at another address; a stored key is only "
                        "sent to the address it was stored for"
                    )
            version = before.version + 1
            models = self._gateway.list_models(
                ModelEndpoint(before.provider, url, key, before.id, version)
            )
            after = replace(
                after,
                base_url=url,
                key_hint=key_hint(key),
                version=version,
                status=CredentialStatus.ACTIVE,
                checked_at=self._clock(),
                check_error=None,
            )
            if new_key is not None:
                sealed = self._cipher.seal(
                    new_key, secret_context(principal.tenant_id, organization_id, before.id)
                )
        with self._uow.begin(principal.tenant_id) as uow:
            uow.ai.update_credential(after, sealed=sealed, replace_secret=new_key is not None)
            uow.activity.record(
                actor=principal,
                action="provider_credential.key_replaced"
                if new_key is not None
                else "provider_credential.updated",
                object_type="provider_credential",
                object_id=before.id,
                before=_described(before),
                after=_described(after),
            )
        return CheckedCredential(after, models)

    def test_credential(
        self, principal: Principal, organization_id: UUID, credential_id: UUID
    ) -> CheckedCredential:
        """Ask the provider again whether it accepts the key, and record the answer."""
        authorize(principal, organization_id, Permission.MANAGE_AI_PROVIDERS)
        with self._uow.begin(principal.tenant_id) as uow:
            before = self._credential(uow, organization_id, credential_id)
            endpoint = self._endpoint(uow, before)
        models: list[ModelInfo] = []
        try:
            # Without the credential's id the gateway asks the provider instead of its cache.
            models = self._gateway.list_models(replace(endpoint, credential_id=None))
            after = replace(
                before, status=CredentialStatus.ACTIVE, checked_at=self._clock(), check_error=None
            )
        except ProviderCheckFailed as failure:
            after = replace(
                before,
                status=CredentialStatus.REJECTED if failure.rejected else before.status,
                checked_at=self._clock(),
                check_error=failure.detail,
            )
        with self._uow.begin(principal.tenant_id) as uow:
            uow.ai.update_credential(after)
            if after.status is not before.status:
                uow.activity.record(
                    actor=principal,
                    action="provider_credential.checked",
                    object_type="provider_credential",
                    object_id=before.id,
                    before={"status": before.status.value},
                    after={"status": after.status.value, "error": after.check_error},
                )
        return CheckedCredential(after, models)

    def delete_credential(
        self, principal: Principal, organization_id: UUID, credential_id: UUID
    ) -> None:
        """Remove a key no task uses. A key in use is refused, never removed under a task."""
        authorize(principal, organization_id, Permission.MANAGE_AI_PROVIDERS)
        with self._uow.begin(principal.tenant_id) as uow:
            credential = self._credential(uow, organization_id, credential_id)
            using = uow.ai.assignments_using(credential_id)
            if using:
                tasks = sorted({TASKS[a.task].name for a in using})
                raise ConflictError(
                    f"'{credential.label}' is chosen for {', '.join(tasks)}. Choose another "
                    "model for them first."
                )
            uow.ai.delete_credential(credential_id)
            uow.activity.record(
                actor=principal,
                action="provider_credential.deleted",
                object_type="provider_credential",
                object_id=credential_id,
                before=_described(credential),
            )

    # ----------------------------------------------------------------------- task choices
    def set_organization_task(
        self,
        principal: Principal,
        organization_id: UUID,
        task: ModelTask,
        choice: TaskChoice | None,
    ) -> None:
        """Set the organization's choice for a task; None returns it to the server's."""
        authorize(principal, organization_id, Permission.MANAGE_AI_PROVIDERS)
        with self._uow.begin(principal.tenant_id) as uow:
            self._require_organization(uow, organization_id)
            self._write_choice(uow, principal, organization_id, None, task, choice)

    def set_workspace_task(
        self,
        principal: Principal,
        workspace_id: UUID,
        task: ModelTask,
        choice: TaskChoice | None,
    ) -> None:
        """Override a task for one workspace; None returns it to the organization's choice."""
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.MANAGE_WORKSPACES)
            self._write_choice(
                uow, principal, workspace.organization_id, workspace_id, task, choice
            )

    # ------------------------------------------------------------------------- internals
    def _write_choice(
        self,
        uow: UnitOfWork,
        principal: Principal,
        organization_id: UUID,
        workspace_id: UUID | None,
        task: ModelTask,
        choice: TaskChoice | None,
    ) -> None:
        if choice is not None:
            choice.allowed_for(task)
            if choice.credential_id is not None:
                self._credential(uow, organization_id, choice.credential_id)
        assignments = uow.ai.list_assignments(organization_id, workspace_id)
        chosen = {(a.task, a.workspace_id is not None): a.choice for a in assignments}
        key = (task, workspace_id is not None)
        previous = chosen.get(key)
        if choice is None:
            chosen.pop(key, None)
        else:
            chosen[key] = choice
        if workspace_id is None:
            # The organization's own view: workspace overrides do not apply.
            chosen = {k: v for k, v in chosen.items() if not k[1]}
        self._check_independence(uow, effective_choices(chosen))
        if choice is None:
            uow.ai.clear_assignment(organization_id, workspace_id, task)
        else:
            uow.ai.set_assignment(
                TaskAssignment(
                    tenant_id=principal.tenant_id,
                    organization_id=organization_id,
                    workspace_id=workspace_id,
                    task=task,
                    choice=choice,
                    updated_at=self._clock(),
                    updated_by=principal.user_id,
                )
            )
        uow.activity.record(
            actor=principal,
            action="task_model.set" if choice is not None else "task_model.cleared",
            object_type="workspace" if workspace_id is not None else "organization",
            object_id=workspace_id or organization_id,
            workspace_id=workspace_id,
            before=_choice_record(task, previous),
            after=_choice_record(task, choice),
        )

    def _check_independence(self, uow: UnitOfWork, chosen: Mapping[ModelTask, TaskChoice]) -> None:
        providers: dict[UUID, ProviderId] = {}
        models: dict[ModelTask, tuple[ProviderId, str] | None] = {}
        for task in ModelTask:
            choice = chosen.get(task)
            if choice is None:
                models[task] = self._server_choice(task).model_key
            elif choice.kind is ChoiceKind.MODEL and choice.credential_id and choice.model:
                if choice.credential_id not in providers:
                    credential = uow.ai.get_credential(choice.credential_id)
                    if credential is None:
                        raise NotFoundError("provider credential", choice.credential_id)
                    providers[choice.credential_id] = credential.provider
                models[task] = (providers[choice.credential_id], choice.model)
            else:
                models[task] = None
        check_independence(models)

    def _server_choice(self, task: ModelTask) -> ServerChoice:
        return self._server.get(task) or ServerChoice(TASKS[task].kinds[0])

    def _require_storage(self, key: str | None) -> None:
        if key is not None and not self._cipher.ready:
            raise UnavailableError(
                "provider keys cannot be stored: this server has no master key "
                "(RESEARCH_CREDENTIALS_KEY)"
            )

    @staticmethod
    def _require_organization(uow: UnitOfWork, organization_id: UUID) -> None:
        if not uow.identity.organization_exists(organization_id):
            raise NotFoundError("organization", organization_id)

    @staticmethod
    def _require_unique_label(uow: UnitOfWork, organization_id: UUID, label: str) -> None:
        if any(c.label == label for c in uow.ai.list_credentials(organization_id)):
            raise ConflictError(f"a provider key named '{label}' already exists")

    @staticmethod
    def _credential(
        uow: UnitOfWork, organization_id: UUID, credential_id: UUID
    ) -> ProviderCredential:
        credential = uow.ai.get_credential(credential_id)
        if credential is None or credential.organization_id != organization_id:
            raise NotFoundError("provider credential", credential_id)
        return credential

    def _endpoint(self, uow: UnitOfWork, credential: ProviderCredential) -> ModelEndpoint:
        sealed = uow.ai.sealed_secret(credential.id)
        key = (
            self._cipher.open(
                sealed,
                secret_context(credential.tenant_id, credential.organization_id, credential.id),
            )
            if sealed is not None
            else None
        )
        return ModelEndpoint(
            credential.provider, credential.base_url, key, credential.id, credential.version
        )


def _same_origin(first: str | None, second: str | None) -> bool:
    """Whether two base URLs lead to the same server: scheme, host and port."""

    def origin(url: str | None) -> tuple[str, str | None, int | None]:
        parts = urlsplit(url or "")
        default = {"https": 443, "http": 80}.get(parts.scheme)
        return parts.scheme, parts.hostname, parts.port or default

    return origin(first) == origin(second)


def _described(credential: ProviderCredential) -> dict[str, object]:
    """What the activity log keeps of a credential: never the key."""
    return {
        "provider": credential.provider.value,
        "label": credential.label,
        "base_url": credential.base_url,
        "key_hint": credential.key_hint,
        "status": credential.status.value,
        "version": credential.version,
    }


def _choice_record(task: ModelTask, choice: TaskChoice | None) -> dict[str, object]:
    if choice is None:
        return {"task": task.value, "kind": None}
    return {
        "task": task.value,
        "kind": choice.kind.value,
        "credential_id": str(choice.credential_id) if choice.credential_id else None,
        "model": choice.model,
        "max_output_tokens": choice.max_output_tokens,
    }
