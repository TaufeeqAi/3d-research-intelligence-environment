"""Provider keys and the model each task uses (ADR-027).

A key goes in once, in a request body over HTTPS, and never comes back out: responses carry
only its last characters. Keys belong to an organization; a workspace may override which model a
task uses.
"""

from uuid import UUID

from fastapi import APIRouter, Response, status

from app.api import schemas
from app.api.dependencies import AiSettingsDep, PrincipalDep
from app.api.errors import ERROR_RESPONSES, SEARCH_ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.application.ai.routing import ServerChoice
from app.application.ai.service import CheckedCredential, TaskSetting, WorkspaceAiSettings
from app.application.ports import ModelInfo
from app.domain.ai.models import (
    PROVIDERS,
    TASKS,
    ChoiceKind,
    ModelTask,
    ProviderCredential,
    ProviderId,
    TaskChoice,
)

router = APIRouter(route_class=GuardedRoute, tags=["model providers"], responses=ERROR_RESPONSES)


def _credential(credential: ProviderCredential) -> schemas.ProviderCredential:
    return schemas.ProviderCredential.model_validate(credential)


def _models(models: list[ModelInfo]) -> list[schemas.ModelOption]:
    return [
        schemas.ModelOption(id=m.id, name=m.name, free=m.free, context_window=m.context_window)
        for m in models
    ]


def _checked(checked: CheckedCredential) -> schemas.CheckedCredential:
    return schemas.CheckedCredential(
        credential=_credential(checked.credential), models=_models(checked.models)
    )


def _choice(
    choice: TaskChoice | None, providers: dict[UUID, ProviderId]
) -> schemas.TaskChoice | None:
    if choice is None:
        return None
    return schemas.TaskChoice(
        kind=choice.kind,
        credential_id=choice.credential_id,
        provider=providers.get(choice.credential_id) if choice.credential_id else None,
        model=choice.model,
        max_output_tokens=choice.max_output_tokens,
    )


def _server(choice: ServerChoice) -> schemas.TaskChoice:
    return schemas.TaskChoice(
        kind=choice.kind,
        credential_id=None,
        provider=choice.provider,
        model=choice.model,
        max_output_tokens=None,
    )


def _task(setting: TaskSetting, providers: dict[UUID, ProviderId]) -> schemas.TaskSetting:
    spec = TASKS[setting.task]
    server = _server(setting.server)
    effective = _choice(setting.workspace or setting.organization, providers) or server
    return schemas.TaskSetting(
        task=setting.task,
        name=spec.name,
        description=spec.description,
        kinds=list(spec.kinds),
        builtin_name=spec.builtin_name,
        organization=_choice(setting.organization, providers),
        workspace=_choice(setting.workspace, providers),
        server=server,
        effective=effective,
        source=setting.source,
    )


def _settings(settings: WorkspaceAiSettings) -> schemas.WorkspaceAiSettings:
    providers = {c.id: c.provider for c in settings.credentials}
    return schemas.WorkspaceAiSettings(
        organization_id=settings.organization_id,
        organization_name=settings.organization_name,
        workspace_id=settings.workspace_id,
        can_manage_organization=settings.can_manage_organization,
        can_manage_workspace=settings.can_manage_workspace,
        key_storage_ready=settings.key_storage_ready,
        credentials=[_credential(c) for c in settings.credentials],
        tasks=[_task(task, providers) for task in settings.tasks],
    )


def _task_choice(body: schemas.TaskChoiceIn) -> TaskChoice | None:
    if body.kind == "inherit":
        return None
    return TaskChoice(
        kind=ChoiceKind(body.kind),
        credential_id=body.credential_id,
        model=body.model or None,
        max_output_tokens=body.max_output_tokens,
    )


def _secret(value: object) -> str | None:
    getter = getattr(value, "get_secret_value", None)
    return getter() if getter is not None else None


@router.get("/ai/providers", operation_id="listModelProviders")
def list_model_providers(principal: PrincipalDep) -> schemas.ModelProviderList:
    """The providers whose keys an organization can store."""
    return schemas.ModelProviderList(
        items=[
            schemas.ModelProvider(
                id=spec.id,
                name=spec.name,
                description=spec.description,
                style=spec.style,
                base_url=spec.base_url,
                base_url_editable=spec.base_url_editable,
                needs_key=spec.needs_key,
                free_tier=spec.free_tier,
                key_url=spec.key_url,
            )
            for spec in PROVIDERS.values()
        ]
    )


@router.get("/workspaces/{workspace_id}/ai", operation_id="getWorkspaceAiSettings")
def get_workspace_ai_settings(
    workspace_id: UUID, principal: PrincipalDep, ai: AiSettingsDep
) -> schemas.WorkspaceAiSettings:
    """The organization's stored keys and, for each task, the choice of the workspace, of the
    organization and of the server, and which one applies."""
    return _settings(ai.workspace_settings(principal, workspace_id))


@router.put("/workspaces/{workspace_id}/ai/tasks/{task}", operation_id="setWorkspaceTaskModel")
def set_workspace_task_model(
    workspace_id: UUID,
    task: ModelTask,
    body: schemas.TaskChoiceIn,
    principal: PrincipalDep,
    ai: AiSettingsDep,
) -> schemas.WorkspaceAiSettings:
    """Override what a task uses in this workspace; ``inherit`` removes the override."""
    ai.set_workspace_task(principal, workspace_id, task, _task_choice(body))
    return _settings(ai.workspace_settings(principal, workspace_id))


@router.put(
    "/organizations/{organization_id}/ai/tasks/{task}",
    operation_id="setOrganizationTaskModel",
    status_code=status.HTTP_204_NO_CONTENT,
)
def set_organization_task_model(
    organization_id: UUID,
    task: ModelTask,
    body: schemas.TaskChoiceIn,
    principal: PrincipalDep,
    ai: AiSettingsDep,
) -> Response:
    """Set what a task uses across the organization; ``inherit`` returns it to the server's
    configuration."""
    ai.set_organization_task(principal, organization_id, task, _task_choice(body))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/organizations/{organization_id}/ai/credentials",
    operation_id="createProviderCredential",
    status_code=status.HTTP_201_CREATED,
    responses=SEARCH_ERROR_RESPONSES,
)
def create_provider_credential(
    organization_id: UUID,
    body: schemas.CredentialCreate,
    principal: PrincipalDep,
    ai: AiSettingsDep,
) -> schemas.CheckedCredential:
    """Check a key with its provider and store it encrypted. Nothing is stored when the
    provider refuses the key or cannot be reached (422, code provider_check_failed)."""
    checked = ai.add_credential(
        principal,
        organization_id,
        provider=body.provider,
        label=body.label,
        api_key=_secret(body.api_key),
        base_url=body.base_url,
    )
    return _checked(checked)


@router.patch(
    "/organizations/{organization_id}/ai/credentials/{credential_id}",
    operation_id="updateProviderCredential",
    responses=SEARCH_ERROR_RESPONSES,
)
def update_provider_credential(
    organization_id: UUID,
    credential_id: UUID,
    body: schemas.CredentialUpdate,
    principal: PrincipalDep,
    ai: AiSettingsDep,
) -> schemas.CheckedCredential:
    """Rename a credential, or replace its key or endpoint after checking them."""
    checked = ai.update_credential(
        principal,
        organization_id,
        credential_id,
        label=body.label,
        api_key=_secret(body.api_key),
        base_url=body.base_url,
    )
    return _checked(checked)


@router.delete(
    "/organizations/{organization_id}/ai/credentials/{credential_id}",
    operation_id="deleteProviderCredential",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_provider_credential(
    organization_id: UUID, credential_id: UUID, principal: PrincipalDep, ai: AiSettingsDep
) -> Response:
    """Remove a key that no task uses (409 while a task uses it)."""
    ai.delete_credential(principal, organization_id, credential_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/organizations/{organization_id}/ai/credentials/{credential_id}/check",
    operation_id="checkProviderCredential",
    responses=SEARCH_ERROR_RESPONSES,
)
def check_provider_credential(
    organization_id: UUID, credential_id: UUID, principal: PrincipalDep, ai: AiSettingsDep
) -> schemas.CheckedCredential:
    """Ask the provider again whether it accepts the key, and record the answer."""
    return _checked(ai.test_credential(principal, organization_id, credential_id))


@router.get(
    "/organizations/{organization_id}/ai/credentials/{credential_id}/models",
    operation_id="listCredentialModels",
    responses=SEARCH_ERROR_RESPONSES,
)
def list_credential_models(
    organization_id: UUID, credential_id: UUID, principal: PrincipalDep, ai: AiSettingsDep
) -> schemas.ModelOptionList:
    """The models the stored key can use, as the provider lists them."""
    return schemas.ModelOptionList(
        items=_models(ai.list_models(principal, organization_id, credential_id))
    )
