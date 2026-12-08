"""Helpers that define canonical tables with consistent ownership columns and constraints.

Every tenant-owned table gets the same shape (docs/research/scientific-ontology.md §2):

* ``tenant_id`` on every row, ``workspace_id`` and ``project_id`` according to scope;
* a unique constraint over ``(scope columns, id)`` so other tables can reference it with a
  composite foreign key;
* references expressed with :func:`ref`, which always include the scope columns. A row can
  therefore never point at a row of another tenant or workspace (invariant I5), and the database
  enforces this without triggers.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import Enum, StrEnum

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.schema import SchemaItem

from app.infrastructure.postgres.metadata import metadata

MAX_IDENTIFIER_LENGTH = 63
SELF = "<self>"


class Scope(Enum):
    GLOBAL = "global"
    TENANT = "tenant"
    WORKSPACE = "workspace"
    PROJECT = "project"


_SCOPE_COLUMNS: dict[Scope, tuple[str, ...]] = {
    Scope.GLOBAL: (),
    Scope.TENANT: ("tenant_id",),
    Scope.WORKSPACE: ("tenant_id", "workspace_id"),
    Scope.PROJECT: ("tenant_id", "workspace_id", "project_id"),
}

TABLE_SCOPES: dict[str, Scope] = {}


@dataclass(frozen=True)
class Ref:
    """A reference to another canonical table, expanded into a composite foreign key."""

    column: str
    target: str
    target_scope: Scope
    nullable: bool = False
    use_alter: bool = False


@dataclass(frozen=True)
class Uq:
    columns: tuple[str, ...]
    key: str | None = None


type Item = SchemaItem | Ref | Uq
type Items = Item | Sequence[Item]


def ref(
    column: str,
    target: str,
    scope: Scope = Scope.WORKSPACE,
    *,
    nullable: bool = False,
    use_alter: bool = False,
) -> Ref:
    return Ref(column, target, scope, nullable, use_alter)


def user_ref(column: str, *, nullable: bool = False) -> Ref:
    return Ref(column, "users", Scope.TENANT, nullable)


def uq(*columns: str, key: str | None = None) -> Uq:
    return Uq(columns, key)


def enum_column(
    name: str,
    values: type[StrEnum],
    *,
    nullable: bool = False,
    default: StrEnum | None = None,
) -> list[Item]:
    """A TEXT column restricted to the members of a domain vocabulary."""
    allowed = ", ".join(f"'{member.value}'" for member in values)
    return [
        Column(
            name,
            Text,
            nullable=nullable,
            server_default=text(f"'{default.value}'") if default is not None else None,
        ),
        CheckConstraint(f"{name} IN ({allowed})", name=f"{name}_valid"),
    ]


def jsonb(name: str, *, default: str | None = None, nullable: bool = True) -> Column[object]:
    # Python None is SQL NULL, never the JSON value null: checks such as "resolution IS NULL"
    # must see a missing value as missing.
    return Column(
        name,
        JSONB(none_as_null=True),
        nullable=nullable if default is None else False,
        server_default=text(f"'{default}'::jsonb") if default is not None else None,
    )


def timestamp(name: str, *, nullable: bool = True) -> Column[object]:
    return Column(name, DateTime(timezone=True), nullable=nullable)


def sha256_column(name: str, *, nullable: bool = False) -> list[Item]:
    return [
        Column(name, Text, nullable=nullable),
        CheckConstraint(f"{name} ~ '^[0-9a-f]{{64}}$'", name=f"{name}_is_sha256"),
    ]


def _flatten(items: Sequence[Items]) -> Iterator[Item]:
    for item in items:
        if isinstance(item, (list, tuple)):
            yield from _flatten(item)
        else:
            yield item  # type: ignore[misc]


def _name(*parts: str) -> str:
    name = "_".join(parts)
    if len(name) > MAX_IDENTIFIER_LENGTH:
        raise ValueError(f"identifier too long for PostgreSQL: {name}")
    return name


def _foreign_key(table: str, scope: Scope, reference: Ref) -> ForeignKeyConstraint:
    target = table if reference.target == SELF else reference.target
    shared = _SCOPE_COLUMNS[reference.target_scope]
    if not set(shared) <= set(_SCOPE_COLUMNS[scope]):
        raise ValueError(f"{table}.{reference.column}: cannot reference {target} from {scope}")
    # "workspaces" and "projects" are referenced through the scope columns themselves.
    local = [*shared, reference.column]
    remote = [*(f"{target}.{column}" for column in shared), f"{target}.id"]
    return ForeignKeyConstraint(
        local, remote, name=_name("fk", table, reference.column), use_alter=reference.use_alter
    )


def define(name: str, scope: Scope, *items: Items, mutable: bool = False) -> Table:
    """Create a table with the ownership columns and constraints for its scope."""
    columns: list[SchemaItem] = [
        Column("id", Uuid, primary_key=True, server_default=text("uuidv7()"))
    ]
    constraints: list[SchemaItem] = []
    scope_columns = _SCOPE_COLUMNS[scope]

    if scope is not Scope.GLOBAL:
        columns.append(Column("tenant_id", Uuid, nullable=False))
        constraints.append(
            ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name=_name("fk", name, "tenant_id"))
        )
    if scope in (Scope.WORKSPACE, Scope.PROJECT):
        columns.append(Column("workspace_id", Uuid, nullable=False))
        constraints.append(
            ForeignKeyConstraint(
                ["tenant_id", "workspace_id"],
                ["workspaces.tenant_id", "workspaces.id"],
                name=_name("fk", name, "workspace_id"),
            )
        )
    if scope is Scope.PROJECT:
        columns.append(Column("project_id", Uuid, nullable=False))
        constraints.append(
            ForeignKeyConstraint(
                ["tenant_id", "workspace_id", "project_id"],
                ["projects.tenant_id", "projects.workspace_id", "projects.id"],
                name=_name("fk", name, "project_id"),
            )
        )
        constraints.append(Index(_name("ix", name, "project_id"), "project_id"))

    for item in _flatten(items):
        if isinstance(item, Ref):
            columns.append(Column(item.column, Uuid, nullable=item.nullable))
            constraints.append(_foreign_key(name, scope, item))
            constraints.append(Index(_name("ix", name, item.column), item.column))
        elif isinstance(item, Uq):
            constraints.append(
                UniqueConstraint(
                    *item.columns, name=_name("uq", name, item.key or "_".join(item.columns))
                )
            )
        elif isinstance(item, Column):
            columns.append(item)
        else:
            constraints.append(item)

    columns.append(
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()"))
    )
    if scope is not Scope.GLOBAL:
        # NULL means the row was written by a system actor rather than a user.
        columns.append(Column("created_by", Uuid, nullable=True))
        constraints.append(
            ForeignKeyConstraint(
                ["tenant_id", "created_by"],
                ["users.tenant_id", "users.id"],
                name=_name("fk", name, "created_by"),
            )
        )
    if mutable:
        columns.append(
            Column(
                "updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")
            )
        )
        columns.append(Column("row_version", Integer, nullable=False, server_default=text("1")))

    if scope is not Scope.GLOBAL:
        unique_scope = scope_columns if scope is not Scope.PROJECT else scope_columns[:2]
        constraints.append(UniqueConstraint(*unique_scope, "id", name=_name("uq", name, "scope")))
    if scope is Scope.PROJECT:
        constraints.append(
            UniqueConstraint(*scope_columns, "id", name=_name("uq", name, "project_scope"))
        )

    TABLE_SCOPES[name] = scope
    return Table(name, metadata, *columns, *constraints)
