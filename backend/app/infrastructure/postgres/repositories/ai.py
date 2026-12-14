"""Stored provider keys and the model chosen for each task (ADR-027)."""

from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Connection, Row, and_, delete, insert, select, update

from app.domain.ai.models import (
    ChoiceKind,
    CredentialStatus,
    ModelTask,
    ProviderCredential,
    ProviderId,
    SealedSecret,
    TaskAssignment,
    TaskChoice,
)
from app.infrastructure.postgres.tables.ai import provider_credentials, task_model_assignments

_SEALED = ("ciphertext", "nonce", "wrapped_key", "master_key_id")
# Every column but the sealed key, which is read only when a key is opened.
_METADATA = [c for c in provider_credentials.c if c.name not in _SEALED]


def _credential(row: Row[Any]) -> ProviderCredential:
    return ProviderCredential(
        id=row.id,
        tenant_id=row.tenant_id,
        organization_id=row.organization_id,
        provider=ProviderId(row.provider),
        label=row.label,
        base_url=row.base_url,
        key_hint=row.key_hint,
        status=CredentialStatus(row.status),
        version=row.key_version,
        checked_at=row.checked_at,
        check_error=row.check_error,
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
    )


def _sealed(row: Row[Any]) -> SealedSecret | None:
    if row.ciphertext is None:
        return None
    return SealedSecret(
        bytes(row.ciphertext), bytes(row.nonce), bytes(row.wrapped_key), row.master_key_id
    )


def _sealed_values(sealed: SealedSecret | None) -> dict[str, Any]:
    if sealed is None:
        return dict.fromkeys(_SEALED)
    return {
        "ciphertext": sealed.ciphertext,
        "nonce": sealed.nonce,
        "wrapped_key": sealed.wrapped_key,
        "master_key_id": sealed.key_id,
    }


def _assignment(row: Row[Any]) -> TaskAssignment:
    return TaskAssignment(
        tenant_id=row.tenant_id,
        organization_id=row.organization_id,
        workspace_id=row.workspace_id,
        task=ModelTask(row.task),
        choice=TaskChoice(
            kind=ChoiceKind(row.kind),
            credential_id=row.credential_id,
            model=row.model,
            max_output_tokens=row.max_output_tokens,
        ),
        updated_at=row.created_at,
        updated_by=row.created_by,
    )


class PostgresAiSettingsRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # ----------------------------------------------------------------------- credentials
    def list_credentials(self, organization_id: UUID) -> list[ProviderCredential]:
        rows = self._connection.execute(
            select(*_METADATA)
            .where(provider_credentials.c.organization_id == organization_id)
            .order_by(provider_credentials.c.label, provider_credentials.c.id)
        )
        return [_credential(row) for row in rows]

    def get_credential(self, credential_id: UUID) -> ProviderCredential | None:
        row = self._connection.execute(
            select(*_METADATA).where(provider_credentials.c.id == credential_id)
        ).one_or_none()
        return _credential(row) if row else None

    def sealed_secret(self, credential_id: UUID) -> SealedSecret | None:
        row = self._connection.execute(
            select(*(provider_credentials.c[name] for name in _SEALED)).where(
                provider_credentials.c.id == credential_id
            )
        ).one_or_none()
        return _sealed(row) if row else None

    def add_credential(self, credential: ProviderCredential, sealed: SealedSecret | None) -> None:
        self._connection.execute(
            insert(provider_credentials).values(
                id=credential.id,
                tenant_id=credential.tenant_id,
                organization_id=credential.organization_id,
                provider=credential.provider.value,
                label=credential.label,
                base_url=credential.base_url,
                key_hint=credential.key_hint,
                status=credential.status.value,
                key_version=credential.version,
                checked_at=credential.checked_at,
                check_error=credential.check_error,
                created_at=credential.created_at,
                created_by=credential.created_by,
                updated_at=credential.updated_at,
                **_sealed_values(sealed),
            )
        )

    def update_credential(
        self,
        credential: ProviderCredential,
        *,
        sealed: SealedSecret | None = None,
        replace_secret: bool = False,
    ) -> None:
        values: dict[str, Any] = {
            "label": credential.label,
            "base_url": credential.base_url,
            "key_hint": credential.key_hint,
            "status": credential.status.value,
            "key_version": credential.version,
            "checked_at": credential.checked_at,
            "check_error": credential.check_error,
        }
        if replace_secret:
            values.update(_sealed_values(sealed))
        self._connection.execute(
            update(provider_credentials)
            .where(provider_credentials.c.id == credential.id)
            .values(**values)
        )

    def delete_credential(self, credential_id: UUID) -> None:
        self._connection.execute(
            delete(provider_credentials).where(provider_credentials.c.id == credential_id)
        )

    def list_sealed(self) -> list[tuple[ProviderCredential, SealedSecret]]:
        rows = self._connection.execute(
            select(provider_credentials)
            .where(provider_credentials.c.ciphertext.is_not(None))
            .order_by(provider_credentials.c.id)
        )
        found: list[tuple[ProviderCredential, SealedSecret]] = []
        for row in rows:
            sealed = _sealed(row)
            if sealed is not None:
                found.append((_credential(row), sealed))
        return found

    # ----------------------------------------------------------------------- assignments
    def list_assignments(
        self, organization_id: UUID, workspace_id: UUID | None = None
    ) -> list[TaskAssignment]:
        scope: ColumnElement[bool] = task_model_assignments.c.workspace_id.is_(None)
        if workspace_id is not None:
            scope = scope | (task_model_assignments.c.workspace_id == workspace_id)
        rows = self._connection.execute(
            select(task_model_assignments)
            .where(task_model_assignments.c.organization_id == organization_id, scope)
            .order_by(task_model_assignments.c.task, task_model_assignments.c.workspace_id)
        )
        return [_assignment(row) for row in rows]

    def set_assignment(self, assignment: TaskAssignment) -> None:
        self.clear_assignment(assignment.organization_id, assignment.workspace_id, assignment.task)
        choice = assignment.choice
        self._connection.execute(
            insert(task_model_assignments).values(
                tenant_id=assignment.tenant_id,
                organization_id=assignment.organization_id,
                workspace_id=assignment.workspace_id,
                task=assignment.task.value,
                kind=choice.kind.value,
                credential_id=choice.credential_id,
                model=choice.model,
                max_output_tokens=choice.max_output_tokens,
                created_at=assignment.updated_at,
                created_by=assignment.updated_by,
            )
        )

    def clear_assignment(
        self, organization_id: UUID, workspace_id: UUID | None, task: ModelTask
    ) -> bool:
        table = task_model_assignments
        scope = (
            table.c.workspace_id.is_(None)
            if workspace_id is None
            else table.c.workspace_id == workspace_id
        )
        result = self._connection.execute(
            delete(table).where(
                and_(table.c.organization_id == organization_id, scope, table.c.task == task.value)
            )
        )
        return result.rowcount > 0

    def assignments_using(self, credential_id: UUID) -> list[TaskAssignment]:
        rows = self._connection.execute(
            select(task_model_assignments)
            .where(task_model_assignments.c.credential_id == credential_id)
            .order_by(task_model_assignments.c.task, task_model_assignments.c.workspace_id)
        )
        return [_assignment(row) for row in rows]
