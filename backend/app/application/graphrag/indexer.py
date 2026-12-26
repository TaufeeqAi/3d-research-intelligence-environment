"""Building the GraphRAG community index from the graph projection (ADR-013).

    projection -> community graph -> hierarchical communities -> reports -> stored build

A build is requested (through the API or the command line) and run by the worker. It reads
the current projection in one transaction, computes communities and reports with no
transaction open, since a model reporter may take minutes, and writes the result in a second
transaction that makes it current. Readers keep the previous build until then.

A build is skipped when the community graph, the configuration and the versions are all the
same as the current build's: rebuilding would reproduce it, and with a model reporter would
pay for it again. A change to the graph marks the current build stale through the outbox; it
is still served, with the staleness shown, until the next build replaces it.

Model reports run under a token budget. A community whose report would exceed it, whose
report fails, or whose report has no finding grounded in a link with evidence, gets the
extractive report instead, and the build records how many of each it holds and why.
Communities of builds older than the last two are deleted; the build records stay.
"""

import logging
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.observation import SILENT, Observer, Step
from app.application.ports import (
    CommunityReporter,
    OutboxMessage,
    TaskModels,
    UnitOfWork,
    UnitOfWorkFactory,
)
from app.domain.ai.budget import TokenBudget
from app.domain.common.errors import ConflictError, DomainError
from app.domain.common.ids import new_id
from app.domain.graph.models import GraphEdge, GraphNode
from app.domain.graphrag.adapter import CorpusGraph, CorpusLink, corpus_graph
from app.domain.graphrag.communities import hierarchy
from app.domain.graphrag.models import (
    ADAPTER_VERSION,
    ALGORITHM_VERSION,
    BUILD_REQUESTED,
    KEPT_BUILDS,
    Community,
    CommunityMember,
    CommunityReport,
    GraphRagIndex,
    IndexConfiguration,
    NodeKey,
)
from app.domain.graphrag.reports import (
    EXTRACTIVE,
    CommunityInput,
    ReportOutcome,
    community_input,
    extractive_report,
)
from app.domain.identity.models import Principal
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass, IndexBuildStatus

logger = logging.getLogger(__name__)

BUILT_ACTION = "graphrag_index.built"
# A build run at once by the caller (the command line); no worker is asked to run it.
STARTED_ACTION = "graphrag_index.started"
# Rough characters per token, to keep model reports inside the budget before calling.
_CHARS_PER_TOKEN = 3.5
_MAX_EVIDENCE_SPANS = 24
_MAX_EVIDENCE_CHARACTERS = 400
# After this many failed model reports in a row, the rest of the build is extractive.
_MAX_CONSECUTIVE_FAILURES = 3


@dataclass(frozen=True, slots=True)
class GraphRagSettings:
    configuration: IndexConfiguration = field(default_factory=IndexConfiguration)
    # Model reports: the most tokens one build may spend, and the most reports it may write.
    report_token_budget: int = 200_000
    max_model_reports: int = 200
    # A larger community graph is refused rather than half built.
    max_links: int = 200_000
    # A build still running after this long is taken to have died with its worker.
    abandoned_after: timedelta = timedelta(hours=1)
    # Request a new build whenever the graph changes (costs model tokens with a model reporter).
    rebuild_on_change: bool = False


@dataclass(slots=True)
class _Planned:
    level: int
    ordinal: int
    members: frozenset[NodeKey]
    community: CommunityInput
    weight: float
    parent: frozenset[NodeKey] | None
    id: UUID = field(default_factory=new_id)


@dataclass(slots=True)
class _Usage:
    budget: TokenBudget
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal | None = None
    model_reports: int = 0
    extractive_reports: int = 0
    reused_reports: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    fallbacks: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def add(self, outcome: ReportOutcome) -> None:
        self.input_tokens += outcome.input_tokens
        self.output_tokens += outcome.output_tokens
        if outcome.cost_estimate_usd is not None:
            self.cost = (self.cost or Decimal(0)) + outcome.cost_estimate_usd

    @property
    def spent(self) -> int:
        # The budget also counts what failed calls cost, which no outcome reports.
        return max(self.input_tokens + self.output_tokens, self.budget.spent)

    def as_json(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_estimate_usd": str(self.cost) if self.cost is not None else None,
            "token_budget": self.budget.limit,
            "tokens_spent": self.spent,
            "model_reports": self.model_reports,
            "extractive_reports": self.extractive_reports,
            "reused_reports": self.reused_reports,
            "model_failures": self.failures,
            "fallbacks": dict(self.fallbacks),
        }


class GraphRagIndexer:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        *,
        reporter: CommunityReporter | None = None,
        settings: GraphRagSettings | None = None,
        clock: Clock = utc_now,
        models: TaskModels | None = None,
        observer: Observer = SILENT,
    ) -> None:
        """``reporter`` is the deployment's own; ``models``, when given, chooses per workspace
        instead (ADR-027)."""
        self._uow = uow
        self._reporter = reporter
        self._settings = settings or GraphRagSettings()
        self._clock = clock
        self._models = models
        self._observer = observer

    def for_workspace(self, tenant_id: UUID, workspace_id: UUID) -> GraphRagIndexer:
        """This indexer with the report writer the workspace chose."""
        if self._models is None:
            return self
        return GraphRagIndexer(
            self._uow,
            reporter=self._models.reporter(tenant_id, workspace_id),
            settings=self._settings,
            clock=self._clock,
            observer=self._observer,
        )

    @property
    def settings(self) -> GraphRagSettings:
        return self._settings

    def versions(self) -> dict[str, Any]:
        reporter = self._reporter.identity if self._reporter else EXTRACTIVE
        return {
            "adapter": ADAPTER_VERSION,
            "algorithm": ALGORITHM_VERSION,
            "reporter": reporter.as_json(),
            "fallback_reporter": EXTRACTIVE.as_json(),
        }

    # ------------------------------------------------------------------- requests
    def request(
        self,
        tenant_id: UUID,
        workspace_id: UUID,
        *,
        actor: Principal | None,
        configuration: IndexConfiguration | None = None,
        queue: bool = True,
    ) -> tuple[GraphRagIndex, bool]:
        """Ask for a build. Returns the build and whether it is new.

        With ``queue`` the worker runs it; without, the caller runs it at once. A build that is
        already requested or running is returned instead of a second one.
        """
        versions = self.for_workspace(tenant_id, workspace_id).versions()
        with self._uow.begin(tenant_id) as uow:
            uow.graphrag.lock(workspace_id)
            active = self._live_build(uow, workspace_id)
            if active is not None:
                return active, False
            index = GraphRagIndex.request(
                tenant_id=tenant_id,
                workspace_id=workspace_id,
                version=uow.graphrag.next_version(workspace_id),
                configuration=configuration or self._settings.configuration,
                versions=versions,
                now=self._clock(),
                created_by=actor.user_id if actor else None,
            )
            uow.graphrag.add_index(index)
            uow.activity.record(
                actor=actor,
                action=BUILD_REQUESTED if queue else STARTED_ACTION,
                object_type="graphrag_index",
                object_id=index.id,
                workspace_id=workspace_id,
                after={"version": index.version, "configuration": dict(index.configuration)},
            )
            return index, True

    def _live_build(self, uow: UnitOfWork, workspace_id: UUID) -> GraphRagIndex | None:
        """The active build, unless it has been running so long that its worker must have died;
        such a build is marked failed so that a new one can start."""
        active = uow.graphrag.active_build(workspace_id)
        if active is None or active.status is not IndexBuildStatus.BUILDING:
            return active
        now = self._clock()
        started = active.started_at
        if started is not None and now - started > self._settings.abandoned_after:
            uow.graphrag.update_index(
                active.failed(
                    {
                        "failure_class": FailureClass.INTERNAL_ERROR.value,
                        "message": "the build stopped without finishing",
                    },
                    now,
                )
            )
            return None
        return active

    # -------------------------------------------------------------------- events
    def handle_build_requested(self, event: OutboxMessage) -> None:
        """Outbox handler for ``graphrag_index.requested``."""
        if event.workspace_id is None:
            return
        self.build(event.tenant_id, event.workspace_id, index_id=event.aggregate_id)

    def handle_graph_changed(self, event: OutboxMessage) -> None:
        """Outbox handler for changes to the graph: the current build becomes stale."""
        if event.workspace_id is None:
            return
        with self._uow.begin(event.tenant_id) as uow:
            changed = uow.graphrag.mark_stale(event.workspace_id, self._clock())
        if changed and self._settings.rebuild_on_change:
            self.request(event.tenant_id, event.workspace_id, actor=None)

    # --------------------------------------------------------------------- build
    def build(
        self,
        tenant_id: UUID,
        workspace_id: UUID,
        *,
        index_id: UUID | None = None,
        actor: Principal | None = None,
        force: bool = False,
    ) -> GraphRagIndex:
        """Run a requested build, or (without ``index_id``) request one and run it now.

        Returns the build in its final state. A requested build that is no longer waiting
        (another worker took it, or it was replaced) is returned unchanged.
        """
        if self._models is not None:
            return self.for_workspace(tenant_id, workspace_id).build(
                tenant_id, workspace_id, index_id=index_id, actor=actor, force=force
            )
        if index_id is None:
            created, fresh = self.request(tenant_id, workspace_id, actor=actor, queue=False)
            if not fresh:
                raise ConflictError("a build of the community index is already waiting or running")
            index_id = created.id

        with self._uow.begin(tenant_id) as uow:
            uow.graphrag.lock(workspace_id)
            index = uow.graphrag.get_index(workspace_id, index_id)
            if index is None or index.status is not IndexBuildStatus.REQUESTED:
                if index is None:
                    raise ConflictError("the requested build no longer exists")
                return index
            projection = uow.graph.projection(workspace_id)
            if projection is None:
                return uow.graphrag.update_index(
                    index.failed(
                        {
                            "failure_class": FailureClass.INVALID_INPUT.value,
                            "message": "the workspace has no knowledge graph yet",
                        },
                        self._clock(),
                    )
                )
            nodes = uow.graph.all_nodes(projection.id)
            edges = uow.graph.all_edges(projection.id)
            index = uow.graphrag.update_index(index.started(projection.id, self._clock()))
            current = uow.graphrag.current_index(workspace_id)

        with self._observer.step(
            Step.COMMUNITY_BUILD, tenant_id=str(tenant_id), workspace_id=str(workspace_id),
            index_id=str(index.id),
        ) as record:  # fmt: skip
            built = self._attempt(
                tenant_id, workspace_id, index, current, nodes, edges, force, actor
            )
            failure = (built.error or {}).get("failure_class")
            record.note(
                outcome=built.status.value,
                failure_class=str(failure) if failure is not None else None,
            )
            return built

    def _attempt(
        self,
        tenant_id: UUID,
        workspace_id: UUID,
        index: GraphRagIndex,
        current: GraphRagIndex | None,
        nodes: Sequence[GraphNode],
        edges: Sequence[GraphEdge],
        force: bool,
        actor: Principal | None,
    ) -> GraphRagIndex:
        """The build in its final state, failed when it could not be finished."""
        try:
            return self._run(tenant_id, workspace_id, index, current, nodes, edges, force, actor)
        except Exception as error:
            failure = (
                error.failure_class
                if isinstance(error, IngestionFailure)
                else FailureClass.INTERNAL_ERROR
            )
            message = (
                error.detail
                if isinstance(error, (IngestionFailure, DomainError))
                else "the build stopped unexpectedly"
            )
            logger.exception("graphrag.build_failed index_id=%s", index.id)
            with self._uow.begin(tenant_id) as uow:
                return uow.graphrag.update_index(
                    index.failed(
                        {"failure_class": failure.value, "message": message}, self._clock()
                    )
                )

    def _run(
        self,
        tenant_id: UUID,
        workspace_id: UUID,
        index: GraphRagIndex,
        current: GraphRagIndex | None,
        nodes: Sequence[GraphNode],
        edges: Sequence[GraphEdge],
        force: bool,
        actor: Principal | None,
    ) -> GraphRagIndex:
        configuration = index.settings
        graph = corpus_graph(nodes, edges, configuration)
        if len(graph.links) > self._settings.max_links:
            raise IngestionFailure(
                FailureClass.BUDGET_EXCEEDED,
                f"the community graph has {len(graph.links)} links; the limit is "
                f"{self._settings.max_links}",
            )
        fingerprint = graph.fingerprint()
        unchanged = (
            current is not None
            and current.input_fingerprint == fingerprint
            and dict(current.configuration) == dict(index.configuration)
            and dict(current.versions) == dict(index.versions)
        )
        if unchanged and not force and current is not None:
            with self._uow.begin(tenant_id) as uow:
                uow.graphrag.lock(workspace_id)
                # The same community graph was read from a newer projection: the current
                # build describes that projection too, so it is no longer stale.
                if (
                    current.stale_since is not None
                    or current.projection_version_id != index.projection_version_id
                ):
                    uow.graphrag.update_index(
                        replace(
                            current,
                            stale_since=None,
                            projection_version_id=index.projection_version_id,
                        )
                    )
                return uow.graphrag.update_index(
                    index.finished(
                        IndexBuildStatus.SKIPPED,
                        fingerprint=fingerprint,
                        counts={"same_as": str(current.id), "same_as_version": current.version},
                        usage={},
                        now=self._clock(),
                    )
                )

        planned = self._plan(graph, configuration)
        evidence = self._evidence(tenant_id, workspace_id, planned) if self._reporter else {}
        usage = _Usage(TokenBudget(self._settings.report_token_budget, "the theme reports"))
        communities, members = self._rows(index, planned, evidence, usage)
        counts = {
            "nodes": len(graph.nodes),
            "links": len(graph.links),
            "communities": len(communities),
            "members": len(members),
            "levels": {
                str(level): sum(1 for c in communities if c.level == level)
                for level in sorted({c.level for c in communities})
            },
        }

        with self._uow.begin(tenant_id) as uow:
            uow.graphrag.lock(workspace_id)
            fresh = uow.graphrag.get_index(workspace_id, index.id)
            if fresh is None or fresh.status is not IndexBuildStatus.BUILDING:
                raise ConflictError("the build was replaced while it ran")
            uow.graphrag.add_communities(communities, members)
            previous = uow.graphrag.current_index(workspace_id)
            if previous is not None:
                uow.graphrag.update_index(replace(previous, status=IndexBuildStatus.SUPERSEDED))
            finished = uow.graphrag.update_index(
                index.finished(
                    IndexBuildStatus.CURRENT,
                    fingerprint=fingerprint,
                    counts=counts,
                    usage=usage.as_json(),
                    now=self._clock(),
                )
            )
            for old in uow.graphrag.builds_with_communities(workspace_id)[KEPT_BUILDS:]:
                uow.graphrag.delete_communities(old)
            uow.activity.record(
                actor=actor,
                action=BUILT_ACTION,
                object_type="graphrag_index",
                object_id=finished.id,
                workspace_id=workspace_id,
                after={"version": finished.version, **counts, "usage": usage.as_json()},
            )
        return finished

    # -------------------------------------------------------------------- planning
    def _plan(self, graph: CorpusGraph, configuration: IndexConfiguration) -> list[_Planned]:
        levels = hierarchy(
            sorted(graph.nodes),
            graph.weights(),
            resolution=configuration.resolution,
            max_levels=configuration.max_levels,
        )
        touching: dict[NodeKey, list[CorpusLink]] = defaultdict(list)
        for link in graph.links.values():
            touching[link.a].append(link)
            touching[link.b].append(link)
        planned: list[_Planned] = []
        above: list[frozenset[NodeKey]] = []
        for level, groups in enumerate(levels):
            kept = [g for g in groups if len(g) >= configuration.min_community_size]
            inputs = []
            for group in kept:
                links = {id(link): link for key in group for link in touching[key]}
                community = community_input((graph.nodes[key] for key in group), links.values())
                weight = sum(link.weight for link in community.links)
                inputs.append((group, community, weight))
            inputs.sort(key=lambda item: (-item[2], min(item[0])))
            for ordinal, (group, community, weight) in enumerate(inputs):
                parent = next((p for p in above if group <= p), None)
                planned.append(_Planned(level, ordinal, group, community, weight, parent))
            above = [group for group, _, _ in inputs]
        return planned

    def _evidence(
        self, tenant_id: UUID, workspace_id: UUID, planned: Sequence[_Planned]
    ) -> dict[UUID, str]:
        """The text of the evidence spans a model reporter may quote, a few per community."""
        wanted: list[UUID] = []
        for item in planned:
            strongest = sorted(item.community.links, key=lambda link: -link.weight)
            taken = 0
            for link in strongest:
                for span in link.evidence_span_ids[:2]:
                    if taken >= _MAX_EVIDENCE_SPANS:
                        break
                    wanted.append(span)
                    taken += 1
        with self._uow.begin(tenant_id) as uow:
            spans = uow.library.get_spans(workspace_id, set(wanted))
        return {
            span_id: " ".join(span.exact_text.split())[:_MAX_EVIDENCE_CHARACTERS]
            for span_id, span in spans.items()
        }

    # ------------------------------------------------------------------------ rows
    def _rows(
        self,
        index: GraphRagIndex,
        planned: Sequence[_Planned],
        evidence: Mapping[UUID, str],
        usage: _Usage,
    ) -> tuple[list[Community], list[CommunityMember]]:
        configuration = index.settings
        ids = {(item.level, item.members): item.id for item in planned}
        reports: dict[frozenset[NodeKey], CommunityReport] = {}
        communities: list[Community] = []
        members: list[CommunityMember] = []
        now = self._clock()
        for item in planned:
            # A community that did not merge with anything is the same group one level down;
            # it gets the report already written for it.
            report = reports.get(item.members)
            if report is not None:
                usage.reused_reports += 1
            else:
                report = self._report(item, evidence, configuration.max_findings, usage)
                reports[item.members] = report
            communities.append(
                Community(
                    id=item.id,
                    tenant_id=index.tenant_id,
                    workspace_id=index.workspace_id,
                    index_id=index.id,
                    level=item.level,
                    parent_id=ids.get((item.level - 1, item.parent)) if item.parent else None,
                    ordinal=item.ordinal,
                    title=report.title,
                    summary=report.summary,
                    findings=report.findings,
                    report_kind=report.kind,
                    paper_count=len(item.community.papers),
                    entity_count=len(item.community.entities),
                    weight=round(item.weight, 6),
                    created_at=now,
                )
            )
            for node in item.community.members:
                members.append(
                    CommunityMember(
                        tenant_id=index.tenant_id,
                        workspace_id=index.workspace_id,
                        index_id=index.id,
                        community_id=item.id,
                        node_type=node.key.node_type,
                        canonical_id=node.key.canonical_id,
                        label=node.label[:500],
                        weight=round(item.community.strength.get(node.key, 0.0), 6),
                        entity_type=node.entity_type,
                    )
                )
        return communities, members

    def _report(
        self,
        item: _Planned,
        evidence: Mapping[UUID, str],
        max_findings: int,
        usage: _Usage,
    ) -> CommunityReport:
        fallback = extractive_report(item.community, max_findings=max_findings)
        reason = self._model_refused(item, evidence, usage)
        if reason is not None:
            usage.extractive_reports += 1
            if self._reporter is not None:
                usage.fallbacks[reason] += 1
            return fallback
        assert self._reporter is not None  # noqa: S101 - _model_refused checks it
        try:
            outcome = self._reporter.report(
                item.community, evidence, max_findings=max_findings, budget=usage.budget
            )
        except IngestionFailure as failure:
            logger.warning(
                "graphrag.report_failed failure_class=%s community_level=%s",
                failure.failure_class.value,
                item.level,
            )
            usage.failures += 1
            usage.consecutive_failures += 1
            usage.extractive_reports += 1
            usage.fallbacks[failure.failure_class.value] += 1
            return fallback
        usage.consecutive_failures = 0
        usage.add(outcome)
        if not outcome.report.findings:
            # Every finding named links that do not exist or have no evidence: the report could
            # not lead retrieval anywhere, so the community keeps the extractive one.
            usage.extractive_reports += 1
            usage.fallbacks["no_grounded_findings"] += 1
            return fallback
        usage.model_reports += 1
        return outcome.report

    def _model_refused(
        self, item: _Planned, evidence: Mapping[UUID, str], usage: _Usage
    ) -> str | None:
        """Why this community gets the extractive report, or None for a model report."""
        if self._reporter is None:
            return "no_model_reporter"
        if usage.consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
            return "provider_failing"
        if usage.model_reports >= self._settings.max_model_reports:
            return "report_limit"
        size = sum(len(node.label) + 40 for node in item.community.members) + sum(
            len(evidence.get(span, "")) + 120
            for link in item.community.links
            for span in link.evidence_span_ids[:2]
        )
        estimate = int(size / _CHARS_PER_TOKEN) + 2_000
        if usage.spent + estimate > usage.budget.limit:
            return "token_budget"
        return None
