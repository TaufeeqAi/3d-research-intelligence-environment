"""Does an installation work? Asked of its data, not of its processes.

Used after a restore, and on its own against a running installation (``verify``): are all files
there, does evidence still point at what it quotes, are the tenants apart, is the graph in line
with its records, does a search find a passage and say where it stands.

It also builds the derived data again, because a restore needs both.
"""

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from app.application.library.documents import load_parse_output, locator_rules
from app.composition import (
    blob_store_factory,
    credential_cipher,
    graph_stack,
    graphrag_stack,
    model_stack,
    retrieval_stack,
)
from app.core.config import Settings
from app.domain.ai.models import secret_context
from app.domain.common.errors import DomainError
from app.domain.common.text import content_hash
from app.domain.retrieval.models import IndexScope
from app.infrastructure.postgres.database import Database
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from research_backup.create import Reference, references
from research_backup.database import Server
from research_backup.errors import BackupError
from research_backup.objects import ObjectStore

# How many tenants the runtime role is tried with, and how many problems are listed.
TENANTS_TRIED = 5
LISTED = 20

type Owner = psycopg.Connection[tuple[Any, ...]]


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    ok: bool
    detail: dict[str, Any]

    def as_json(self) -> dict[str, Any]:
        return {"check": self.name, "ok": self.ok, **self.detail}


@contextmanager
def _application(settings: Settings) -> Iterator[PostgresUnitOfWorkFactory]:
    """The application's own way to the database: as the runtime role, tenant by tenant."""
    database = Database(settings.database_url, pool_size=2)
    try:
        yield PostgresUnitOfWorkFactory(database.engine)
    finally:
        database.dispose()


def workspaces(owner: Owner) -> list[tuple[UUID, UUID]]:
    return [
        (row[0], row[1])
        for row in owner.execute("SELECT tenant_id, id FROM public.workspaces ORDER BY 1, 2")
    ]


# --------------------------------------------------------------------------------- building
def rebuild(
    settings: Settings, owner: Owner, communities: frozenset[str], timed: Callable[[str], None]
) -> dict[str, Any]:
    """The search index, the graph and the community indexes, for every workspace. ``timed`` is
    called with a name after each of the three."""
    places = workspaces(owner)
    passages = nodes = edges = failed = 0
    wanted = [place for place in places if str(place[1]) in communities]
    with _application(settings) as units:
        stores = blob_store_factory(settings)
        models = model_stack(settings, units).models
        indexing = retrieval_stack(settings, units, stores, models=models).indexing
        for tenant_id, workspace_id in places:
            passages += indexing.reconcile(tenant_id, workspace_id, rebuild=True)["chunks"]
        timed("search index")

        projector = graph_stack(units, stores).projector
        for tenant_id, workspace_id in places:
            projector.rebuild(tenant_id, workspace_id)
            state = projector.check(tenant_id, workspace_id)
            nodes += state.get("nodes", 0)
            edges += state.get("edges", 0)
        timed("knowledge graph")

        if wanted:
            indexer = graphrag_stack(settings, units, models=models).indexer
            for tenant_id, workspace_id in wanted:
                failed += indexer.build(tenant_id, workspace_id, force=True).error is not None
        timed("community index")
    return {
        "workspaces": len(places),
        "passages": passages,
        "nodes": nodes,
        "edges": edges,
        "community_indexes": len(wanted) - failed,
        "community_indexes_failed": failed,
    }


# --------------------------------------------------------------------------------- checking
def verify(settings: Settings, objects: ObjectStore) -> list[Check]:
    """Every check, also after one has failed: the operator needs the whole picture."""
    server = Server.from_url(settings.effective_migration_database_url)
    runtime = Server.from_url(settings.database_url)
    checks: list[Check] = []
    with server.connect(autocommit=True) as owner, _application(settings) as units:
        steps: tuple[tuple[str, Callable[[], Check]], ...] = (
            ("stored files", lambda: _files(owner, objects)),
            ("evidence", lambda: _evidence(settings, owner, units)),
            ("tenant isolation", lambda: _isolation(owner, runtime)),
            ("knowledge graph", lambda: _graph(settings, owner, units)),
            ("search", lambda: _search(settings, owner, units)),
            ("provider keys", lambda: _provider_keys(settings, owner, units)),
        )
        for name, step in steps:
            try:
                checks.append(step())
            except Exception as error:
                # A check that cannot run has not passed. The message of an unexpected error stays
                # out of the report: it can repeat a paper's text or the values of a statement.
                known = isinstance(error, (BackupError, DomainError))
                checks.append(
                    Check(name, False, {"error": str(error) if known else type(error).__name__})
                )
    return checks


def _files(owner: Owner, objects: ObjectStore) -> Check:
    """Every file a record refers to is there, with the checksum the record holds."""
    wanted: dict[str, tuple[Reference, bool]] = {}
    for reference, uploaded in references(owner):
        known = wanted.get(reference.key)
        # Several records can name one file; the checksum may be on only one of them.
        kept = reference if known is None or known[0].sha256 is None else known[0]
        wanted[reference.key] = (kept, uploaded or (known is not None and known[1]))
    missing: list[str] = []
    damaged: list[str] = []
    intact = never_uploaded = 0
    for key, (reference, uploaded) in wanted.items():
        found = objects.read(key)
        if found is None and uploaded:
            missing.append(f"{reference.source} {reference.id}")
        elif found is None:
            never_uploaded += 1
        elif reference.sha256 and hashlib.sha256(found[0]).hexdigest() != reference.sha256:
            damaged.append(f"{reference.source} {reference.id}")
        else:
            intact += 1
    stored = iter(objects.keys())
    return Check(
        "stored files",
        not missing and not damaged,
        {
            "intact": intact,
            "missing": len(missing),
            "damaged": len(damaged),
            "registered_without_a_file": never_uploaded,
            "files_without_a_record": sum(1 for key in stored if key not in wanted),
            "problems": [*missing, *damaged][:LISTED],
        },
    )


def _evidence(settings: Settings, owner: Owner, units: PostgresUnitOfWorkFactory) -> Check:
    """Every quoted passage still has its checksum and still stands where it says it does."""
    stores = blob_store_factory(settings)
    runs: dict[tuple[UUID, UUID, UUID], list[UUID]] = {}
    for tenant_id, workspace_id, parse_run_id, span_id in owner.execute(
        "SELECT tenant_id, workspace_id, parse_run_id, id FROM public.source_spans"
    ):
        runs.setdefault((tenant_id, workspace_id, parse_run_id), []).append(span_id)
    problems: list[str] = []
    passages = located = 0
    for (tenant_id, workspace_id, parse_run_id), span_ids in runs.items():
        with units.begin(tenant_id) as uow:
            parse_run = uow.library.get_parse_run(workspace_id, parse_run_id)
            assert parse_run is not None  # noqa: S101 - guaranteed by foreign keys
            asset = uow.library.get_asset(workspace_id, parse_run.asset_id)
            assert asset is not None  # noqa: S101 - guaranteed by foreign keys
            document, problem = load_parse_output(stores(tenant_id), parse_run)
            for span_id in span_ids:
                span = uow.library.get_span(workspace_id, span_id)
                assert span is not None  # noqa: S101 - it was just listed
                passages += 1
                if content_hash(span.normalized_text) != span.content_hash:
                    problems.append(f"{span_id}: its text does not match its checksum")
                    continue
                if parse_run.output_storage_key is None:
                    continue  # entered by hand, for a paper without a stored parse
                table = (
                    uow.library.get_table(workspace_id, span.table_id) if span.table_id else None
                )
                rules = locator_rules(
                    span, parse_run, asset, document, table, file_intact=None, problem=problem
                )
                broken = [f"{rule.rule} {rule.reason}" for rule in rules if not rule.passed]
                if broken:
                    problems.append(f"{span_id}: {', '.join(broken)}")
                else:
                    located += 1
    return Check(
        "evidence",
        not problems,
        {
            "passages": passages,
            "located_in_the_document": located,
            "problems": problems[:LISTED],
        },
    )


def _isolation(owner: Owner, runtime: Server) -> Check:
    """Row-level security is on for every table with tenant data, and the role the application
    runs as cannot get around it. Asked of the catalog, and then tried."""
    problems: list[str] = []
    tables = {
        row[0]: (row[1], row[2], row[3], row[4])
        for row in owner.execute(
            """
            SELECT c.relname, a.attname, c.relrowsecurity,
                   EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid),
                   coalesce((SELECT has_table_privilege(r.oid, c.oid, 'SELECT')
                             FROM pg_roles r WHERE r.rolname = %s), false)
            FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
            WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
              AND (a.attname = 'tenant_id' OR (c.relname = 'tenants' AND a.attname = 'id'))
            ORDER BY c.relname
            """,
            [runtime.user],
        )
    }
    problems += [
        f"{name}: row-level security is off or has no policy"
        for name, (_, enabled, policy, _) in tables.items()
        if not (enabled and policy)
    ]
    role = owner.execute(
        "SELECT rolsuper, rolbypassrls, "
        "EXISTS (SELECT 1 FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace "
        "        AND pg_has_role(r.oid, c.relowner, 'MEMBER')) "
        "FROM pg_roles r WHERE rolname = %s",
        [runtime.user],
    ).fetchone()
    if role is None or any(role):
        problems.append(
            f"the role {runtime.user} is a superuser, bypasses row-level security or owns tables"
        )

    tenants = [row[0] for row in owner.execute("SELECT id FROM public.tenants ORDER BY id")]
    tried = 0
    with runtime.connect() as connection:
        for name, (column, _, _, readable) in tables.items():
            if not readable:
                continue  # the role may not read this table at all: nothing can leak from it
            every = sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(name))
            of_others = sql.SQL("{} WHERE {} <> %s").format(every, sql.Identifier(column))
            its_own = sql.SQL("{} WHERE {} = %s").format(every, sql.Identifier(column))
            connection.execute("SELECT set_config('app.tenant_id', '', true)")
            if _number(connection, every):
                problems.append(f"{name}: rows are visible without a tenant")
            for tenant in tenants[:TENANTS_TRIED]:
                connection.execute("SELECT set_config('app.tenant_id', %s, true)", [str(tenant)])
                if _number(connection, of_others, tenant):
                    problems.append(f"{name}: rows of another tenant are visible")
                if _number(connection, its_own, tenant) != _number(owner, its_own, tenant):
                    problems.append(f"{name}: a tenant does not see all of its own rows")
                tried += 1
        connection.rollback()
    return Check(
        "tenant isolation",
        not problems,
        {
            "tables": len(tables),
            "tenants": len(tenants),
            "reads_tried": tried,
            "problems": problems[:LISTED],
        },
    )


def _number(connection: Owner, query: sql.Composed, *parameters: object) -> int:
    row = connection.execute(query, parameters or None).fetchone()
    return int(row[0]) if row else 0


def _graph(settings: Settings, owner: Owner, units: PostgresUnitOfWorkFactory) -> Check:
    projector = graph_stack(units, blob_store_factory(settings)).projector
    problems: list[str] = []
    nodes = edges = 0
    for tenant_id, workspace_id in workspaces(owner):
        state = projector.check(tenant_id, workspace_id)
        nodes += state.get("nodes", 0)
        edges += state.get("edges", 0)
        if state["projection_version"] is None:
            row = owner.execute(
                "SELECT count(*) FROM public.papers WHERE workspace_id = %s", [workspace_id]
            ).fetchone()
            if row and row[0]:
                problems.append(f"workspace {workspace_id} has papers and no graph")
        elif not state["in_sync"] or state["problems"]:
            problems.append(f"the graph of workspace {workspace_id} does not match its records")
    return Check(
        "knowledge graph",
        not problems,
        {"nodes": nodes, "edges": edges, "problems": problems[:LISTED]},
    )


def _search(settings: Settings, owner: Owner, units: PostgresUnitOfWorkFactory) -> Check:
    """In every workspace whose projects hold parsed papers, a passage that is quoted as evidence
    is found by searching for its words, in the right version, with the page it stands on."""
    retrieval = retrieval_stack(settings, units, blob_store_factory(settings)).retrieval
    problems: list[str] = []
    searched = 0
    example: dict[str, Any] = {}
    quoted = owner.execute(
        """
        SELECT DISTINCT ON (s.workspace_id) s.tenant_id, s.workspace_id, pp.project_id,
               s.paper_version_id, s.normalized_text
        FROM public.source_spans s
        JOIN public.paper_versions v ON v.id = s.paper_version_id
        JOIN public.project_papers pp ON pp.paper_id = v.paper_id
        JOIN public.parse_runs r ON r.id = s.parse_run_id AND r.output_storage_key IS NOT NULL
        WHERE s.span_kind = 'text'
        ORDER BY s.workspace_id, length(s.normalized_text) DESC, s.id
        """
    ).fetchall()
    for tenant_id, workspace_id, project_id, version_id, words in quoted:
        with units.begin(tenant_id) as uow:
            corpus = retrieval.corpus(uow, workspace_id, project_id)
            found = retrieval.retrieve(
                uow, IndexScope(tenant_id, workspace_id), corpus, words[:500], use_planner=False
            )
        searched += 1
        hit = next((hit for hit in found.hits if hit.chunk.paper_version_id == version_id), None)
        if hit is None:
            problems.append(f"workspace {workspace_id}: a quoted passage was not found")
        elif not example:
            example = {
                "paper_version": str(version_id),
                "rank": hit.rank,
                "pages": [hit.chunk.page_start, hit.chunk.page_end],
            }
    return Check(
        "search",
        not problems,
        {"workspaces_searched": searched, "example": example, "problems": problems[:LISTED]},
    )


def _provider_keys(settings: Settings, owner: Owner, units: PostgresUnitOfWorkFactory) -> Check:
    """Whether the master key of this installation opens the stored provider keys. It is not part
    of a set; without it they are lost and have to be entered again."""
    cipher = credential_cipher(settings)
    readable = 0
    lost: list[str] = []
    for (tenant_id,) in owner.execute("SELECT id FROM public.tenants ORDER BY id").fetchall():
        with units.begin(tenant_id) as uow:
            for credential, sealed in uow.ai.list_sealed():
                context = secret_context(tenant_id, credential.organization_id, credential.id)
                try:
                    cipher.open(sealed, context)
                    readable += 1
                except DomainError:
                    lost.append(f"organization {credential.organization_id}")
    detail: dict[str, Any] = {
        "readable": readable,
        "unreadable": len(lost),
        "problems": sorted(set(lost))[:LISTED],
    }
    if lost:
        detail["help"] = (
            "RESEARCH_CREDENTIALS_KEY is not the key these were stored under; set the right one, "
            "or have these organizations enter their provider keys again"
        )
    return Check("provider keys", not lost, detail)
