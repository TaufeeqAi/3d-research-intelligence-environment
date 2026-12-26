"""Events and jobs that name the records of somebody else.

The worker takes work for every tenant from two queues, and trusts what it finds there. A bug
that writes a wrong identifier into an event or a job, or somebody who can, must not make the
worker read the records of ``alpha`` for another workspace, or change them. Each test here gives
the real handlers such a message and compares every row of ``alpha`` before and after.
"""

import contextlib
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.application.graph.projection import ENTITY_EVENTS, REVIEWED_EVENT
from app.application.ingestion.pipeline import IngestionPipeline, PipelineSettings
from app.application.ports import ClaimedJob, OutboxMessage
from app.application.retrieval.indexing import INGESTED_EVENT
from app.domain.common.errors import DomainError
from app.domain.graphrag.models import BUILD_REQUESTED
from app.domain.retrieval.models import IndexScope
from app.domain.vocabulary import IngestionState
from app.infrastructure.extraction.builtin import BuiltinExtractor
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.worker import EventHandler, graph_handlers
from tests.integration.isolation.world import World

WORKER = "forged-work"
OUTSIDERS = ("neighbour", "sister", "beta")
STAGES = (
    IngestionState.UPLOADED,
    IngestionState.VALIDATING,
    IngestionState.PARSING,
    IngestionState.EXTRACTING,
    IngestionState.VERIFYING,
    IngestionState.PERSISTING,
)

# For each event a projection listens to: the record it is about, and what its data names.
EVENTS: dict[str, tuple[str, Callable[[World], dict[str, Any]]]] = {
    INGESTED_EVENT: ("version", lambda world: {"parse_run_id": world.ids["parse_run"]}),
    **dict.fromkeys(
        ENTITY_EVENTS, ("merged_entity", lambda world: {"papers": [world.ids["paper"]]})
    ),
    REVIEWED_EVENT: ("relationship", lambda world: {}),
    BUILD_REQUESTED: ("community_build", lambda world: {}),
}


@dataclass(frozen=True)
class Records:
    """Every row of a workspace, as text, by table, and its entries in the search index."""

    rows: Mapping[str, tuple[str, ...]]
    indexed: frozenset[UUID]

    def naming(self, identifiers: set[str]) -> set[str]:
        return {
            row
            for rows in self.rows.values()
            for row in rows
            if any(identifier in row for identifier in identifiers)
        }


@pytest.fixture
def records_of(client: TestClient, owner_engine: Engine) -> Callable[[World], Records]:
    index = client.app.state.search_index  # type: ignore[attr-defined]
    with owner_engine.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid "
                "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') "
                "AND a.attname = 'workspace_id' AND NOT a.attisdropped ORDER BY 1"
            )
        ).scalars()
        names = list(tables)
    assert len(names) > 40

    def read(world: World) -> Records:
        with owner_engine.connect() as connection:
            rows = {
                name: tuple(
                    connection.execute(
                        text(f"SELECT t::text FROM {name} t WHERE workspace_id = :id ORDER BY 1"),
                        {"id": world.workspace_id},
                    ).scalars()
                )
                for name in names
            }
        scope = IndexScope(world.tenant_id, world.workspace_id)
        return Records(rows, frozenset(index.chunk_ids(scope)))

    return read


@pytest.fixture(scope="module")
def handlers(client: TestClient, worlds: Mapping[str, World]) -> dict[str, EventHandler]:
    """The production worker's handlers, on the services the four workspaces were built with."""
    state = client.app.state  # type: ignore[attr-defined]
    for world in worlds.values():
        builds = world.organization.admin.get(f"{world.base}/graphrag")["builds"]
        world.ids.setdefault("community_build", builds[0]["id"])
    return graph_handlers(
        state.indexing.handle_ingested, state.graph_projector, state.graphrag_indexer
    )


@pytest.fixture
def fresh(owner_engine: Engine, worlds: Mapping[str, World]) -> None:
    """No community index is stale yet. Building the workspaces left them all stale, and what
    is stale cannot be seen to be marked so again."""
    with owner_engine.begin() as connection:
        changed = connection.execute(
            text(
                "UPDATE graphrag_indexes SET stale_since = NULL "
                "WHERE status = 'current' AND workspace_id = ANY(:ids)"
            ),
            {"ids": [world.workspace_id for world in worlds.values()]},
        )
    assert changed.rowcount == len(worlds)


def _event(
    event_type: str, *, tenant: World, workspace: World, record: World, data: World
) -> OutboxMessage:
    name, payload = EVENTS[event_type]
    return OutboxMessage(
        id=uuid4(),
        tenant_id=tenant.tenant_id,
        workspace_id=workspace.workspace_id,
        event_type=event_type,
        aggregate_type=name,
        aggregate_id=UUID(record.ids[name]),
        payload={"data": payload(data)},
        attempts=1,
        created_at=datetime.now(UTC),
    )


def _foreign(world: World, outsider: World) -> set[str]:
    """What names a record of ``world`` and cannot be in a row of ``outsider``."""
    return world.secrets() - outsider.secrets()


def test_every_event_a_projection_listens_to_is_forged_here(
    handlers: Mapping[str, EventHandler],
) -> None:
    assert handlers.keys() == EVENTS.keys()


@pytest.mark.usefixtures("fresh")
@pytest.mark.parametrize("name", OUTSIDERS)
@pytest.mark.parametrize("event_type", EVENTS)
def test_an_event_that_names_the_records_of_another_workspace_reaches_none_of_them(
    worlds: Mapping[str, World],
    handlers: Mapping[str, EventHandler],
    records_of: Callable[[World], Records],
    event_type: str,
    name: str,
) -> None:
    alpha, outsider = worlds["alpha"], worlds[name]
    forged = [
        _event(event_type, tenant=outsider, workspace=outsider, record=alpha, data=alpha),
        _event(event_type, tenant=outsider, workspace=outsider, record=outsider, data=alpha),
    ]
    if outsider.tenant_id != alpha.tenant_id:
        forged.append(
            _event(event_type, tenant=outsider, workspace=alpha, record=alpha, data=alpha)
        )
    before, own_before = records_of(alpha), records_of(outsider)
    foreign = _foreign(alpha, outsider)

    for event in forged:
        # Refusing the message is as good as finding nothing for it.
        with contextlib.suppress(DomainError, DBAPIError):
            handlers[event_type](event)

    assert records_of(alpha) == before
    after = records_of(outsider)
    assert after.naming(foreign) <= own_before.naming(foreign)
    assert not after.indexed & before.indexed


@pytest.mark.usefixtures("fresh")
def test_the_handlers_do_work_for_the_events_of_the_workspace_itself(
    worlds: Mapping[str, World],
    handlers: Mapping[str, EventHandler],
    records_of: Callable[[World], Records],
) -> None:
    """Otherwise the test above would pass with handlers that do nothing at all."""
    beta, others = worlds["beta"], [worlds[name] for name in ("alpha", "neighbour", "sister")]
    before, others_before = records_of(beta), [records_of(world) for world in others]

    for event_type in ENTITY_EVENTS:
        handlers[event_type](
            _event(event_type, tenant=beta, workspace=beta, record=beta, data=beta)
        )

    after = records_of(beta)
    assert after.rows["graphrag_indexes"] != before.rows["graphrag_indexes"]
    assert len(after.rows["kg_nodes"]) == len(before.rows["kg_nodes"]) > 0
    assert [records_of(world) for world in others] == others_before


# ------------------------------------------------------------------------------------- jobs
@pytest.fixture
def pipeline(app_engine: Engine, object_root: Path) -> IngestionPipeline:
    store = FilesystemBlobStore(object_root)
    return IngestionPipeline(
        PostgresUnitOfWorkFactory(app_engine),
        lambda tenant_id: TenantScopedStore(store, tenant_id),
        PdfLayoutParser(),
        BuiltinExtractor(),
        None,
        PipelineSettings(max_attempts=1),
    )


@pytest.fixture
def forge(owner_engine: Engine) -> Iterator[Callable[..., ClaimedJob]]:
    """Writes a job as the schema owner, leased to this worker, at a stage of the pipeline.
    Removed afterwards."""
    written: list[UUID] = []

    def write(
        world: World, *, version: str, asset: str, state: IngestionState, outputs: dict[str, Any]
    ) -> ClaimedJob:
        job = ClaimedJob(uuid4(), world.tenant_id, world.workspace_id)
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO ingestion_jobs (id, tenant_id, workspace_id, paper_version_id, "
                    "asset_id, stage_outputs, available_at, lease_owner, lease_expires_at) "
                    "VALUES (:id, :tenant, :workspace, :version, :asset, "
                    "CAST(:outputs AS jsonb), now(), :worker, now() + interval '1 hour')"
                ),
                {
                    "id": job.job_id,
                    "tenant": job.tenant_id,
                    "workspace": job.workspace_id,
                    "version": version,
                    "asset": asset,
                    "outputs": json.dumps(outputs),
                    "worker": WORKER,
                },
            )
            # The database lets a job move from one stage to the next only.
            for passed in STAGES[1 : STAGES.index(state) + 1]:
                connection.execute(
                    text("UPDATE ingestion_jobs SET state = :state WHERE id = :id"),
                    {"state": passed.value, "id": job.job_id},
                )
        written.append(job.job_id)
        return job

    yield write
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM ingestion_jobs WHERE id = ANY(:ids)"), {"ids": written}
        )


@pytest.fixture
def products(owner_engine: Engine) -> Callable[[World], dict[str, str]]:
    """What the finished stages of a workspace's own job handed to one another."""

    def read(world: World) -> dict[str, str]:
        with owner_engine.connect() as connection:
            outputs = connection.execute(
                text("SELECT stage_outputs FROM ingestion_jobs WHERE id = :id"),
                {"id": world.ids["job"]},
            ).scalar_one()
        names = ("parse_run_id", "extraction_run_id", "extraction_output_key", "verification_key")
        return {name: str(outputs[name]) for name in names}

    return read


@pytest.mark.parametrize("name", OUTSIDERS)
def test_a_job_cannot_be_worked_on_for_another_workspace(
    worlds: Mapping[str, World], pipeline: IngestionPipeline, name: str
) -> None:
    alpha, outsider = worlds["alpha"], worlds[name]
    job = UUID(alpha.ids["job"])
    claims = [ClaimedJob(job, outsider.tenant_id, outsider.workspace_id)]
    if outsider.tenant_id != alpha.tenant_id:
        claims.append(ClaimedJob(job, outsider.tenant_id, alpha.workspace_id))
    for claimed in claims:
        assert pipeline.process(claimed, WORKER) is None


@pytest.mark.parametrize("name", OUTSIDERS)
@pytest.mark.parametrize("named", ["version", "asset"])
def test_a_job_for_the_file_of_another_workspace_cannot_be_written(
    worlds: Mapping[str, World], forge: Callable[..., ClaimedJob], named: str, name: str
) -> None:
    """The keys name tenant and workspace, so this holds inside a tenant, and for the owner."""
    alpha, outsider = worlds["alpha"], worlds[name]
    target = {key: outsider.ids[key] for key in ("version", "asset")} | {named: alpha.ids[named]}
    with pytest.raises(DBAPIError, match="violates foreign key constraint"):
        forge(outsider, **target, state=IngestionState.UPLOADED, outputs={})


@pytest.mark.parametrize("name", OUTSIDERS)
@pytest.mark.parametrize(
    ("state", "named"),
    [
        (IngestionState.EXTRACTING, {"parse_run_id"}),
        (IngestionState.VERIFYING, {"parse_run_id"}),
        (IngestionState.VERIFYING, {"extraction_output_key"}),
        (IngestionState.PERSISTING, {"parse_run_id"}),
        (IngestionState.PERSISTING, {"extraction_output_key"}),
        (IngestionState.PERSISTING, {"verification_key"}),
        (IngestionState.PERSISTING, {"extraction_run_id"}),
    ],
    ids=lambda value: value.value if isinstance(value, IngestionState) else "+".join(value),
)
def test_a_job_that_names_the_products_of_another_workspace_fails_without_reading_them(
    worlds: Mapping[str, World],
    pipeline: IngestionPipeline,
    forge: Callable[..., ClaimedJob],
    products: Callable[[World], dict[str, str]],
    records_of: Callable[[World], Records],
    name: str,
    state: IngestionState,
    named: set[str],
) -> None:
    """Everything else in the job is the outsider's own, so only the forged value can fail it."""
    alpha, outsider = worlds["alpha"], worlds[name]
    own, foreign = products(outsider), products(alpha)
    before, own_before = records_of(alpha), records_of(outsider)

    failed = pipeline.process(
        forge(
            outsider,
            version=outsider.ids["version"],
            asset=outsider.ids["asset"],
            state=state,
            outputs={key: foreign[key] if key in named else own[key] for key in own},
        ),
        WORKER,
    )

    assert failed is not None
    assert (failed.state, failed.failed_stage) == (IngestionState.FAILED, state)
    assert records_of(alpha) == before
    after = records_of(outsider)
    jobs = {"ingestion_jobs": ()}
    assert replace(after, rows={**after.rows, **jobs}) == replace(
        own_before, rows={**own_before.rows, **jobs}
    )
