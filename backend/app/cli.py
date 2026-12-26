"""Operator commands.

    uv run python -m app.cli create-tenant --name "Example Lab" --slug example-lab \
        --admin-subject alice --admin-name "Alice Example"
    uv run python -m app.cli add-user --tenant-id ... --organization-id ... \
        --subject bob --name "Bob Example" --role reviewer

    uv run python -m app.cli reindex --tenant-id ... --workspace-id ... [--rebuild]
    uv run python -m app.cli evaluate-retrieval --tenant-id ... --workspace-id ... \
        --project-id ... --questions ../evaluations/golden_questions/dev --split dev \
        [--configurations A,B,C,D,E,R]
    uv run python -m app.cli evaluate-conflicts --tenant-id ... --workspace-id ... \
        --project-id ... --pairs ../evaluations/contradiction_pairs/dev --split dev
    uv run python -m app.cli evaluate-hypotheses --tenant-id ... --workspace-id ... \
        --project-id ...
    uv run python -m app.cli rebuild-graph --tenant-id ... --workspace-id ... [--derive]
    uv run python -m app.cli check-graph --tenant-id ... --workspace-id ...
    uv run python -m app.cli build-graphrag-index --tenant-id ... --workspace-id ... [--force]
    uv run python -m app.cli seed-corpus --corpus ../evaluations/corpora/world-models.json \
        --subject alice --workspace-name "World models" --project-name "World models" \
        [--dry-run] [--limit N]
    uv run python -m app.cli reingest --subject alice --workspace-id ... [--limit N]
    uv run python -m app.cli generate-credentials-key
    uv run python -m app.cli rewrap-credentials
    uv run python -m app.cli delete-tenant --tenant-id ... [--confirm-name "Example Lab"]
    uv run python -m app.cli cancel-tenant-deletion --tenant-id ...
    uv run python -m app.cli list-deletions [--open]
    uv run python -m app.cli reapply-deletions [--ledger-file FILE] [--dry-run]
    uv run python -m app.cli apply-retention [--dry-run]
    uv run python -m app.cli failed-events [--requeue all|EVENT_ID]
    uv run python -m app.cli disable-user --subject alice [--issuer ...]
    uv run python -m app.cli enable-user --subject alice [--issuer ...]
    uv run python -m app.cli end-sessions --subject alice [--issuer ...] [--revoke-api-tokens]
    uv run python -m app.cli revoke-all-access [--tenant-id ...] [--dry-run]

The first two use the schema-owner connection (RESEARCH_MIGRATION_DATABASE_URL), because the
application role is not allowed to create tenants. The others work inside one tenant, through
the application connection and the configured search index, like the API and the worker.
The graph commands, the GraphRAG index build and the conflict and hypothesis evaluations need
no search index. ``seed-corpus`` uploads public papers on behalf of a registered user, through
the same upload as the API; the worker then ingests them. ``reingest`` queues every paper of a
workspace again as that user, for example after switching the extractor to a model; stages
whose inputs did not change reuse their output. ``generate-credentials-key`` prints a new master
key for stored provider keys; ``rewrap-credentials`` moves every stored key under the current
master key after a rotation (ADR-027). ``failed-events`` lists the outbox events that no attempt
could deliver, across tenants and without their content, and with ``--requeue`` queues them again
(docs/operations/failure-modes.md). ``delete-tenant`` and the four after it delete tenants and
apply retention on the schema-owner connection; see app/cli_lifecycle.py. ``disable-user`` and
the three after it close accounts and end sessions and API tokens; see app/cli_access.py.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import create_engine, text

from app import cli_access, cli_lifecycle
from app.application.evaluation.conflicts import ConflictEvaluation
from app.application.evaluation.hypotheses import HypothesisAudit
from app.application.evaluation.retrieval import (
    CONFIGURATIONS,
    GRAPHRAG_CONFIGURATIONS,
    RetrievalConfiguration,
    RetrievalEvaluation,
)
from app.application.identity.service import IdentityService
from app.application.ingestion.seeding import CorpusSeeder, SeedOutcome, SeedReport, SeedStatus
from app.application.ingestion.service import IngestionService, ReingestOutcome
from app.application.ports import PaperSource
from app.composition import (
    blob_store_factory,
    credential_cipher,
    graph_stack,
    graphrag_stack,
    model_stack,
    retrieval_stack,
)
from app.core.config import Settings, get_settings
from app.domain.common.errors import DomainError, InvalidInputError
from app.domain.retrieval.records import EvaluationRun
from app.domain.vocabulary import IndexBuildStatus, Role
from app.infrastructure.corpora.arxiv import ArxivSource
from app.infrastructure.corpora.files import load_corpus
from app.infrastructure.evaluation.questions import load_pairs, load_questions
from app.infrastructure.postgres.database import Database
from app.infrastructure.postgres.failed_events import failed_events, requeue_failed_events
from app.infrastructure.postgres.provisioning import DEV_ISSUER, add_user, provision_tenant
from app.infrastructure.postgres.unit_of_work import (
    PostgresPrincipalDirectory,
    PostgresUnitOfWorkFactory,
)
from app.infrastructure.secrets.cipher import generate_master_key
from app.monitoring import report_command

_GRAPH_COMMANDS = {"rebuild-graph", "check-graph", "build-graphrag-index"}
_ANALYSIS_COMMANDS = {"evaluate-conflicts", "evaluate-hypotheses"}
_TENANT_COMMANDS = {"reindex", "evaluate-retrieval", *_GRAPH_COMMANDS, *_ANALYSIS_COMMANDS}
_CONFIGURATIONS = {configuration.name: configuration for configuration in GRAPHRAG_CONFIGURATIONS}


def _configurations(value: str) -> tuple[RetrievalConfiguration, ...]:
    names = list(dict.fromkeys(name.strip().upper() for name in value.split(",") if name.strip()))
    unknown = [name for name in names if name not in _CONFIGURATIONS]
    if not names or unknown:
        raise argparse.ArgumentTypeError(
            f"expected a comma-separated list of {', '.join(_CONFIGURATIONS)}"
            + (f"; unknown: {', '.join(unknown)}" if unknown else "")
        )
    return tuple(_CONFIGURATIONS[name] for name in names)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    tenant = commands.add_parser("create-tenant", help="create a tenant and its administrator")
    tenant.add_argument("--name", required=True)
    tenant.add_argument("--slug", required=True, help="lowercase letters, digits and hyphens")
    tenant.add_argument("--organization", help="organization name (defaults to the tenant name)")
    tenant.add_argument("--admin-subject", required=True, help="subject of the identity provider")
    tenant.add_argument("--admin-name", required=True)
    tenant.add_argument("--admin-email")
    tenant.add_argument("--issuer", default=DEV_ISSUER)

    user = commands.add_parser("add-user", help="register a user in an organization")
    user.add_argument("--tenant-id", required=True, type=UUID)
    user.add_argument("--organization-id", required=True, type=UUID)
    user.add_argument("--subject", required=True)
    user.add_argument("--name", required=True)
    user.add_argument("--email")
    user.add_argument("--role", required=True, choices=[role.value for role in Role])
    user.add_argument("--issuer", default=DEV_ISSUER)

    reindex = commands.add_parser(
        "reindex", help="bring the search index in line with the stored parses of a workspace"
    )
    reindex.add_argument("--tenant-id", required=True, type=UUID)
    reindex.add_argument("--workspace-id", required=True, type=UUID)
    reindex.add_argument(
        "--rebuild",
        action="store_true",
        help="write every point again, under a new projection version",
    )

    evaluate = commands.add_parser(
        "evaluate-retrieval",
        help="compare retrieval configurations (keyword, dense, hybrid, graph, GraphRAG, "
        "routed) on gold questions",
    )
    evaluate.add_argument("--tenant-id", required=True, type=UUID)
    evaluate.add_argument("--workspace-id", required=True, type=UUID)
    evaluate.add_argument("--project-id", required=True, type=UUID)
    evaluate.add_argument("--questions", required=True, type=Path, help="folder of question files")
    evaluate.add_argument("--split", choices=["dev", "test"], help="only questions of this split")
    evaluate.add_argument("--benchmark", help="name recorded with the run (default: folder name)")
    evaluate.add_argument("--output", type=Path, help="write the full report to this file")
    evaluate.add_argument(
        "--configurations",
        type=_configurations,
        default=",".join(configuration.name for configuration in CONFIGURATIONS),
        help="configurations to compare (default: A,B,C,D). E runs GraphRAG for every question "
        "and R routes; both need a community index (build-graphrag-index)",
    )

    conflicts = commands.add_parser(
        "evaluate-conflicts",
        help="score conflict detection and assessment against gold contradiction pairs",
    )
    conflicts.add_argument("--tenant-id", required=True, type=UUID)
    conflicts.add_argument("--workspace-id", required=True, type=UUID)
    conflicts.add_argument("--project-id", required=True, type=UUID)
    conflicts.add_argument("--pairs", required=True, type=Path, help="folder of pair files")
    conflicts.add_argument("--split", choices=["dev", "test"], help="only pairs of this split")
    conflicts.add_argument("--benchmark", help="name recorded with the run (default: folder name)")
    conflicts.add_argument("--output", type=Path, help="write the full report to this file")

    hypotheses = commands.add_parser(
        "evaluate-hypotheses",
        help="check the structure and coverage disclosure of a project's hypotheses and gap "
        "analyses",
    )
    hypotheses.add_argument("--tenant-id", required=True, type=UUID)
    hypotheses.add_argument("--workspace-id", required=True, type=UUID)
    hypotheses.add_argument("--project-id", required=True, type=UUID)
    hypotheses.add_argument("--output", type=Path, help="write the full report to this file")

    rebuild = commands.add_parser(
        "rebuild-graph",
        help="build the knowledge graph of a workspace again, as a new projection version",
    )
    rebuild.add_argument("--tenant-id", required=True, type=UUID)
    rebuild.add_argument("--workspace-id", required=True, type=UUID)
    rebuild.add_argument(
        "--derive",
        action="store_true",
        help="first derive relationships and citations for versions that never had them",
    )
    check = commands.add_parser(
        "check-graph",
        help="compare the knowledge graph with its canonical records and check edge provenance",
    )
    check.add_argument("--tenant-id", required=True, type=UUID)
    check.add_argument("--workspace-id", required=True, type=UUID)
    communities = commands.add_parser(
        "build-graphrag-index",
        help="build the GraphRAG community index of a workspace from its knowledge graph",
    )
    communities.add_argument("--tenant-id", required=True, type=UUID)
    communities.add_argument("--workspace-id", required=True, type=UUID)
    communities.add_argument(
        "--force",
        action="store_true",
        help="build even when nothing changed since the current build",
    )

    again = commands.add_parser(
        "reingest",
        help="queue every paper of a workspace for ingestion again, as a registered user",
    )
    again.add_argument("--subject", required=True, help="registered user the jobs are queued as")
    again.add_argument("--issuer", default=DEV_ISSUER)
    again.add_argument("--workspace-id", required=True, type=UUID)
    again.add_argument("--limit", type=int, help="only the N most recently added papers")

    seed = commands.add_parser(
        "seed-corpus",
        help="load the open-access arXiv papers of a corpus file into a workspace",
    )
    seed.add_argument("--corpus", required=True, type=Path, help="corpus file (JSON)")
    seed.add_argument("--subject", required=True, help="registered user the papers are uploaded as")
    seed.add_argument("--issuer", default=DEV_ISSUER)
    seed.add_argument(
        "--workspace-name", required=True, help="used when it exists, created when it does not"
    )
    seed.add_argument(
        "--project-name", help="also select every paper into this project (created if missing)"
    )
    seed.add_argument(
        "--organization-id",
        type=UUID,
        help="organization of a new workspace, when the user belongs to several",
    )
    seed.add_argument(
        "--dry-run",
        action="store_true",
        help="only check every entry against arXiv; download and write nothing",
    )
    seed.add_argument("--limit", type=int, help="only the first N papers of the corpus")
    commands.add_parser(
        "generate-credentials-key",
        help="print a new master key for RESEARCH_CREDENTIALS_KEY (stored provider keys)",
    )
    commands.add_parser(
        "rewrap-credentials",
        help="re-wrap every stored provider key under the current master key, after rotation",
    )
    failed = commands.add_parser(
        "failed-events",
        help="list the outbox events that were given up, or queue them again",
    )
    failed.add_argument(
        "--requeue", metavar="all|EVENT_ID", help="queue every given-up event, or one, again"
    )
    seed.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(".data/corpora"),
        help="where downloaded PDFs are kept between runs (default: .data/corpora)",
    )
    cli_lifecycle.add_commands(commands)
    cli_access.add_commands(commands)
    return parser


def _graph_command(arguments: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    database = Database(settings.database_url, pool_size=2)
    try:
        graph = graph_stack(
            PostgresUnitOfWorkFactory(database.engine), blob_store_factory(settings)
        )
        if arguments.command == "rebuild-graph":
            return graph.projector.rebuild(
                arguments.tenant_id, arguments.workspace_id, derive=arguments.derive
            )
        if arguments.command == "build-graphrag-index":
            units_of_work = PostgresUnitOfWorkFactory(database.engine)
            models = model_stack(settings, units_of_work).models
            index = graphrag_stack(settings, units_of_work, models=models).indexer
            built = index.build(arguments.tenant_id, arguments.workspace_id, force=arguments.force)
            return {
                "index_id": str(built.id),
                "version": built.version,
                "status": built.status.value,
                "counts": dict(built.counts),
                "usage": dict(built.usage),
                "error": dict(built.error) if built.error else None,
            }
        return graph.projector.check(arguments.tenant_id, arguments.workspace_id)
    finally:
        database.dispose()


def _write_report(path: Path | None, run: EvaluationRun) -> None:
    if path is None:
        return
    report = {
        "evaluation_run_id": str(run.id),
        "suite": run.suite,
        "configuration": run.configuration,
        "inputs": run.inputs,
        "versions": run.versions,
        "outputs": dict(run.outputs or {}),
    }
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def _analysis_command(arguments: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    database = Database(settings.database_url, pool_size=2)
    try:
        units_of_work = PostgresUnitOfWorkFactory(database.engine)
        run: EvaluationRun
        if arguments.command == "evaluate-conflicts":
            run = ConflictEvaluation(units_of_work).run(
                arguments.tenant_id,
                arguments.workspace_id,
                arguments.project_id,
                load_pairs(arguments.pairs),
                benchmark=arguments.benchmark or arguments.pairs.resolve().name,
                split=arguments.split,
            )
        else:
            run = HypothesisAudit(units_of_work).run(
                arguments.tenant_id, arguments.workspace_id, arguments.project_id
            )
        _write_report(arguments.output, run)
        outputs = dict(run.outputs or {})
        summary: dict[str, Any] = {
            key: outputs[key]
            for key in (
                "pairs_scored",
                "pairs_aligned",
                "gold_conflicts",
                "detection",
                "generated_hypotheses",
                "researcher_hypotheses",
                "gap_analyses",
                "requirement_failures",
            )
            if key in outputs
        }
        return {
            "evaluation_run_id": str(run.id),
            "suite": run.suite,
            **summary,
            "metrics": outputs["metrics"],
            **({"unaligned": outputs["unaligned"]} if "unaligned" in outputs else {}),
        }
    finally:
        database.dispose()


def _paper_source(arguments: argparse.Namespace) -> PaperSource:
    return ArxivSource(arguments.cache_dir)


def _report_progress(index: int, total: int, outcome: SeedOutcome) -> None:
    label = f"{outcome.arxiv_id}{outcome.version or ''}"
    line = f"[{index:>{len(str(total))}}/{total}] {outcome.status.value:<15} {label:<16} "
    sys.stderr.write(line + outcome.title + "\n")
    if outcome.reason:
        sys.stderr.write(f"{' ' * len(line)}{outcome.reason}\n")


def _seed_summary(report: SeedReport) -> dict[str, Any]:
    uploaded = report.count(SeedStatus.UPLOADED)
    summary: dict[str, Any] = {
        "corpus": report.corpus,
        "dry_run": report.dry_run,
        "workspace_id": str(report.workspace_id) if report.workspace_id else None,
        "workspace_created": report.workspace_created,
        "project_id": str(report.project_id) if report.project_id else None,
        "project_created": report.project_created,
        "counts": {status.value: report.count(status) for status in SeedStatus},
        "papers": [
            {
                "arxiv_id": outcome.arxiv_id,
                "version": outcome.version,
                "title": outcome.title,
                "status": outcome.status.value,
                "paper_id": str(outcome.paper_id) if outcome.paper_id else None,
                "reason": outcome.reason,
            }
            for outcome in report.outcomes
        ],
    }
    if uploaded:
        summary["next"] = (
            "run the worker (pnpm api:worker) to parse, extract and index the uploaded papers"
        )
    return summary


def _seed_command(arguments: argparse.Namespace, settings: Settings) -> tuple[dict[str, Any], int]:
    corpus = load_corpus(arguments.corpus)
    database = Database(settings.database_url, pool_size=2)
    try:
        units_of_work = PostgresUnitOfWorkFactory(database.engine)
        identity = IdentityService(PostgresPrincipalDirectory(database.engine), units_of_work)
        principal = identity.authenticate(arguments.issuer, arguments.subject)
        ingestion = IngestionService(
            units_of_work, blob_store_factory(settings), max_upload_bytes=settings.upload_max_bytes
        )
        seeder = CorpusSeeder(
            identity, ingestion, _paper_source(arguments), max_bytes=settings.upload_max_bytes
        )
        report = seeder.seed(
            principal,
            corpus,
            workspace_name=arguments.workspace_name,
            project_name=arguments.project_name,
            organization_id=arguments.organization_id,
            dry_run=arguments.dry_run,
            limit=arguments.limit,
            progress=_report_progress,
        )
    finally:
        database.dispose()
    # Skipped papers are reported, not failures; a run that loaded nothing at all failed.
    failed = not report.dry_run and report.loaded == 0
    return _seed_summary(report), 1 if failed else 0


def _reingest_summary(outcomes: Sequence[ReingestOutcome]) -> dict[str, Any]:
    queued = [outcome for outcome in outcomes if outcome.job is not None]
    summary: dict[str, Any] = {
        "queued": len(queued),
        "skipped": len(outcomes) - len(queued),
        "papers": [
            {
                "paper_id": str(outcome.paper_id),
                "title": outcome.paper_title,
                "paper_version_id": str(outcome.version_id),
                "job_id": str(outcome.job.id) if outcome.job else None,
                "skipped_reason": outcome.skipped_reason,
            }
            for outcome in outcomes
        ],
    }
    if queued:
        summary["next"] = "run the worker (pnpm api:worker) to process the queued jobs"
    return summary


def _reingest_command(arguments: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    if arguments.limit is not None and arguments.limit < 1:
        raise InvalidInputError("--limit must be at least 1")
    database = Database(settings.database_url, pool_size=2)
    try:
        units_of_work = PostgresUnitOfWorkFactory(database.engine)
        identity = IdentityService(PostgresPrincipalDirectory(database.engine), units_of_work)
        principal = identity.authenticate(arguments.issuer, arguments.subject)
        ingestion = IngestionService(
            units_of_work, blob_store_factory(settings), max_upload_bytes=settings.upload_max_bytes
        )
        outcomes = ingestion.reingest_workspace(
            principal, arguments.workspace_id, limit=arguments.limit
        )
    finally:
        database.dispose()
    return _reingest_summary(outcomes)


def _tenant_command(arguments: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    if arguments.command in _GRAPH_COMMANDS:
        return _graph_command(arguments, settings)
    if arguments.command in _ANALYSIS_COMMANDS:
        return _analysis_command(arguments, settings)
    if settings.vector_backend == "memory":
        raise InvalidInputError(
            "the in-memory search index exists only inside one process; "
            "set RESEARCH_VECTOR_BACKEND=qdrant to use this command"
        )
    database = Database(settings.database_url, pool_size=2)
    try:
        units_of_work = PostgresUnitOfWorkFactory(database.engine)
        stores = blob_store_factory(settings)
        stack = retrieval_stack(settings, units_of_work, stores)
        if arguments.command == "reindex":
            return stack.indexing.reconcile(
                arguments.tenant_id, arguments.workspace_id, rebuild=arguments.rebuild
            )
        run = RetrievalEvaluation(units_of_work, stores, stack.retrieval).run(
            arguments.tenant_id,
            arguments.workspace_id,
            arguments.project_id,
            load_questions(arguments.questions),
            benchmark=arguments.benchmark or arguments.questions.resolve().name,
            split=arguments.split,
            configurations=arguments.configurations,
        )
        outputs = dict(run.outputs or {})
        _write_report(arguments.output, run)
        return {
            "evaluation_run_id": str(run.id),
            "questions_scored": outputs["questions_scored"],
            "gold_spans": outputs["gold_spans"],
            "alignment": outputs["alignment"],
            "metrics": {
                name: configuration["metrics"]
                for name, configuration in outputs["configurations"].items()
            },
            "comparisons": outputs["comparisons"],
        }
    finally:
        database.dispose()


def _rewrap_command(settings: Settings) -> dict[str, Any]:
    """Move every stored key's data key under the current master key. The encrypted keys
    themselves are not touched, and a key already under the current master key is skipped."""
    cipher = credential_cipher(settings)
    if not cipher.ready:
        raise InvalidInputError("RESEARCH_CREDENTIALS_KEY is not set")
    owner = create_engine(settings.effective_migration_database_url)
    try:
        with owner.connect() as connection:
            tenant_ids = list(connection.execute(text("SELECT id FROM tenants")).scalars())
    finally:
        owner.dispose()
    database = Database(settings.database_url, pool_size=2)
    rewrapped = kept = 0
    try:
        units_of_work = PostgresUnitOfWorkFactory(database.engine)
        for tenant_id in tenant_ids:
            with units_of_work.begin(tenant_id) as uow:
                for credential, sealed in uow.ai.list_sealed():
                    if not cipher.needs_rewrap(sealed):
                        kept += 1
                        continue
                    uow.ai.update_credential(
                        credential, sealed=cipher.rewrap(sealed), replace_secret=True
                    )
                    rewrapped += 1
    finally:
        database.dispose()
    return {"rewrapped": rewrapped, "already_current": kept}


def _failed_events_command(arguments: argparse.Namespace, settings: Settings) -> dict[str, Any]:
    """Uses the schema-owner connection: events of every tenant are listed."""
    engine = create_engine(settings.effective_migration_database_url)
    try:
        if arguments.requeue is None:
            events = failed_events(engine)
            return {"failed": len(events), "events": events}
        try:
            only = None if arguments.requeue == "all" else UUID(arguments.requeue)
        except ValueError as error:
            raise InvalidInputError("--requeue takes 'all' or the id of an event") from error
        return {"requeued": requeue_failed_events(engine, only)}
    finally:
        engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    settings = get_settings()
    if arguments.command == "generate-credentials-key":
        sys.stdout.write(
            json.dumps(
                {
                    "credentials_key": generate_master_key(),
                    "use": "set RESEARCH_CREDENTIALS_KEY to this value in .env or the secret "
                    "manager; keep it out of the database and out of git",
                },
                indent=2,
            )
            + "\n"
        )
        return 0
    if arguments.command == "rewrap-credentials":
        try:
            result = _rewrap_command(settings)
        except DomainError as error:
            sys.stderr.write(f"error: {error.detail}\n")
            return 1
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        return 0
    if arguments.command == "failed-events":
        try:
            result = _failed_events_command(arguments, settings)
        except DomainError as error:
            sys.stderr.write(f"error: {error.detail}\n")
            return 1
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        return 0
    if arguments.command == "seed-corpus":
        try:
            summary, status = _seed_command(arguments, settings)
        except DomainError as error:
            sys.stderr.write(f"error: {error.detail}\n")
            return 1
        sys.stdout.write(json.dumps(summary, indent=2) + "\n")
        return status
    if arguments.command == "reingest":
        try:
            result = _reingest_command(arguments, settings)
        except DomainError as error:
            sys.stderr.write(f"error: {error.detail}\n")
            return 1
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        return 0
    if arguments.command in cli_lifecycle.COMMANDS:
        try:
            output, status = cli_lifecycle.run(arguments, settings)
        except DomainError as error:
            sys.stderr.write(f"error: {error.detail}\n")
            return 1
        sys.stdout.write(output)
        return status
    if arguments.command in cli_access.COMMANDS:
        try:
            sys.stdout.write(cli_access.run(arguments, settings))
        except DomainError as error:
            sys.stderr.write(f"error: {error.detail}\n")
            return 1
        return 0
    if arguments.command in _TENANT_COMMANDS:
        try:
            result = _tenant_command(arguments, settings)
        except DomainError as error:
            sys.stderr.write(f"error: {error.detail}\n")
            return 1
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        report_command(settings, arguments.command, result)
        # A build that failed is reported like any other, but the command fails with it.
        return 1 if result.get("status") == IndexBuildStatus.FAILED.value else 0

    engine = create_engine(settings.effective_migration_database_url)
    try:
        if arguments.command == "create-tenant":
            created = provision_tenant(
                engine,
                name=arguments.name,
                slug=arguments.slug,
                organization_name=arguments.organization or arguments.name,
                admin_subject=arguments.admin_subject,
                admin_display_name=arguments.admin_name,
                admin_email=arguments.admin_email,
                admin_issuer=arguments.issuer,
            )
            result = {
                "tenant_id": str(created.tenant_id),
                "organization_id": str(created.organization_id),
                "admin_user_id": str(created.admin_user_id),
            }
        else:
            user_id = add_user(
                engine,
                tenant_id=arguments.tenant_id,
                organization_id=arguments.organization_id,
                subject=arguments.subject,
                display_name=arguments.name,
                role=Role(arguments.role),
                email=arguments.email,
                issuer=arguments.issuer,
            )
            result = {"user_id": str(user_id)}
    except DomainError as error:
        sys.stderr.write(f"error: {error.detail}\n")
        return 1
    finally:
        engine.dispose()
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
