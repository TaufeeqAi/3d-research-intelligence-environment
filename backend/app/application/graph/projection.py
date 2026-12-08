"""Building the graph projection from canonical records (ADR-008, ADR-018, invariant I7).

The projection is written only here. A paper's part of the graph is a function of the
canonical records of that paper (its versions, latest successful extraction, relationships,
citations, mentions) and of the entities they name after merges. It is replaced as a whole
whenever one of those changes, so an incremental update and a rebuild produce the same rows.

Node and edge identifiers are derived from the projection version and the canonical records,
and a rebuild writes a new projection version in one transaction: readers see the previous
build until the new one is complete. ``fingerprint`` shows that two builds say the same thing.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.graph.relations import RelationshipService
from app.application.ports import OutboxMessage, UnitOfWork, UnitOfWorkFactory
from app.domain.common.ids import new_id
from app.domain.extraction.models import Entity, ExtractionRun
from app.domain.graph.derivation import RULES_VERSION
from app.domain.graph.models import (
    GRAPH_PROJECTION,
    PROJECTOR_VERSION,
    GraphEdge,
    GraphNode,
    GraphPredicate,
    Relationship,
    edge_id,
    final_entity,
    fingerprint,
    node_id,
)
from app.domain.graph.references import READER_VERSION
from app.domain.library.models import Paper
from app.domain.retrieval.records import ProjectionVersion
from app.domain.vocabulary import (
    GraphRecordType,
    Predicate,
    ProjectionStatus,
    RefType,
    RelationshipBasis,
    ReviewStatus,
    RunStatus,
    StructuralPredicate,
    VerificationStatus,
)

MAX_EDGE_SPANS = 10
ENTITY_EVENTS = ("entity.merged", "entity.merge_reverted")
REVIEWED_EVENT = "relationship.reviewed"


def _versions() -> dict[str, str]:
    return {"projector": PROJECTOR_VERSION, "rules": RULES_VERSION, "reader": READER_VERSION}


@dataclass
class _Build:
    """The nodes and edges of one paper, collected before they are written."""

    projection_version_id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_id: UUID | None
    nodes: dict[UUID, GraphNode] = field(default_factory=dict)
    edges: dict[UUID, GraphEdge] = field(default_factory=dict)

    def node(
        self,
        node_type: RefType,
        canonical_id: UUID,
        label: str,
        paper_id: UUID | None,
        properties: Mapping[str, Any] | None = None,
    ) -> GraphNode:
        identifier = node_id(self.projection_version_id, node_type, canonical_id)
        if identifier not in self.nodes:
            self.nodes[identifier] = GraphNode(
                id=identifier, tenant_id=self.tenant_id, workspace_id=self.workspace_id,
                projection_version_id=self.projection_version_id, node_type=node_type,
                canonical_id=canonical_id, label=label[:500] or "(untitled)", paper_id=paper_id,
                properties=dict(properties or {}),
            )  # fmt: skip
        return self.nodes[identifier]

    def edge(
        self,
        predicate: GraphPredicate,
        source: GraphNode,
        target: GraphNode,
        *,
        relationship: Relationship | None = None,
        citation_id: UUID | None = None,
        record: tuple[GraphRecordType, UUID] | None = None,
        qualifiers: Mapping[str, Any] | None = None,
    ) -> None:
        basis: RelationshipBasis | None = None
        status: ReviewStatus | None = None
        if relationship is not None:
            canonical, basis, status = (
                relationship.id,
                relationship.basis,
                relationship.review_status,
            )
        elif citation_id is not None:
            # A citation's reference entry is its evidence, and nobody has reviewed it yet.
            canonical, basis, status = (
                citation_id,
                RelationshipBasis.EVIDENCE,
                ReviewStatus.PROPOSED,
            )
        elif record is not None:
            canonical = record[1]
        else:  # pragma: no cover - every caller names a source
            raise ValueError("a graph edge needs a canonical source")
        identifier = edge_id(self.projection_version_id, predicate, source.id, target.id, canonical)
        self.edges[identifier] = GraphEdge(
            id=identifier, tenant_id=self.tenant_id, workspace_id=self.workspace_id,
            projection_version_id=self.projection_version_id, source_node_id=source.id,
            target_node_id=target.id, predicate=predicate,
            relationship_id=relationship.id if relationship else None, citation_id=citation_id,
            record_type=record[0] if record else None, record_id=record[1] if record else None,
            basis=basis, review_status=status, paper_id=self.paper_id,
            qualifiers=dict(qualifiers or {}),
        )  # fmt: skip


class GraphProjector:
    def __init__(
        self, uow: UnitOfWorkFactory, relations: RelationshipService, *, clock: Clock = utc_now
    ) -> None:
        self._uow = uow
        self._relations = relations
        self._clock = clock

    # ------------------------------------------------------------------------ events
    def handle_ingested(self, event: OutboxMessage) -> None:
        """Outbox handler for ``paper_version.ingested``: derive, then project."""
        if event.workspace_id is None:
            return
        report = self._relations.derive_version(
            event.tenant_id, event.workspace_id, event.aggregate_id
        )
        self.project_papers(event.tenant_id, event.workspace_id, report.papers)

    def handle_entity_changed(self, event: OutboxMessage) -> None:
        """``entity.merged`` and ``entity.merge_reverted``: re-project the papers involved."""
        if event.workspace_id is None:
            return
        data = event.payload.get("data") or {}
        papers = {UUID(value) for value in data.get("papers", [])}
        self.project_papers(event.tenant_id, event.workspace_id, papers)

    def handle_relationship_reviewed(self, event: OutboxMessage) -> None:
        if event.workspace_id is None:
            return
        with self._uow.begin(event.tenant_id) as uow:
            uow.graph.lock(event.workspace_id)
            projection = uow.graph.projection(event.workspace_id)
            relationship = uow.graph.get_relationship(event.workspace_id, event.aggregate_id)
            if projection is not None and relationship is not None:
                uow.graph.update_edge_status(
                    projection.id, relationship.id, relationship.review_status
                )

    # -------------------------------------------------------------------- projecting
    def project_papers(
        self, tenant_id: UUID, workspace_id: UUID, paper_ids: Collection[UUID]
    ) -> dict[str, Any]:
        """Bring the current projection up to date for these papers (incremental)."""
        with self._uow.begin(tenant_id) as uow:
            uow.graph.lock(workspace_id)
            projection = uow.graph.projection(workspace_id)
            if projection is None:
                return self._rebuild(uow, tenant_id, workspace_id)
            context = _Context.load(uow, workspace_id)
            for paper_id in sorted(paper_ids):
                paper = uow.library.get_paper(workspace_id, paper_id)
                if paper is None:
                    continue
                build = self._paper(uow, context, projection, paper)
                uow.graph.write_paper(
                    projection.id, paper_id, list(build.nodes.values()), list(build.edges.values())
                )
            pruned = uow.graph.prune_nodes(projection.id)
        return {"projection_version": projection.version, "papers": len(paper_ids),
                "pruned_nodes": pruned}  # fmt: skip

    def rebuild(
        self, tenant_id: UUID, workspace_id: UUID, *, derive: bool = False
    ) -> dict[str, Any]:
        """A new projection version from every canonical record of the workspace.

        With ``derive``, relationships and citations are first derived for every paper version
        that has a successful extraction but was never derived (papers ingested before the
        graph existed).
        """
        derived: list[dict[str, Any]] = []
        if derive:
            with self._uow.begin(tenant_id) as uow:
                versions = [
                    version.id
                    for paper in _all_papers(uow, workspace_id)
                    for version in uow.library.list_versions(workspace_id, paper.id)
                ]
            for version_id in versions:
                report = self._relations.derive_version(tenant_id, workspace_id, version_id)
                if report.skipped is None:
                    derived.append(report.as_json())
        with self._uow.begin(tenant_id) as uow:
            uow.graph.lock(workspace_id)
            summary = self._rebuild(uow, tenant_id, workspace_id)
        return {**summary, "derived": derived}

    def _rebuild(self, uow: UnitOfWork, tenant_id: UUID, workspace_id: UUID) -> dict[str, Any]:
        previous = uow.graph.projection(workspace_id)
        latest = uow.retrieval.current_projection(workspace_id, GRAPH_PROJECTION)
        now = self._clock()
        projection = ProjectionVersion(
            id=new_id(), tenant_id=tenant_id, workspace_id=workspace_id,
            projection_name=GRAPH_PROJECTION, version=(latest.version + 1) if latest else 1,
            status=ProjectionStatus.BUILDING, built_at=None, details=_versions(),
            created_at=now, created_by=None,
        )  # fmt: skip
        uow.graph.start_projection(projection)
        for paper_id, build in self._build_all(uow, projection).items():
            uow.graph.write_paper(projection.id, paper_id, list(build.nodes.values()),
                                  list(build.edges.values()))  # fmt: skip
        uow.graph.prune_nodes(projection.id)
        stored_nodes = uow.graph.all_nodes(projection.id)
        stored_edges = uow.graph.all_edges(projection.id)
        details = {
            **_versions(),
            "fingerprint": fingerprint(stored_nodes, stored_edges),
            "nodes": len(stored_nodes),
            "edges": len(stored_edges),
        }
        finished = ProjectionVersion(
            id=projection.id, tenant_id=tenant_id, workspace_id=workspace_id,
            projection_name=GRAPH_PROJECTION, version=projection.version,
            status=ProjectionStatus.CURRENT, built_at=self._clock(), details=details,
            created_at=now, created_by=None,
        )  # fmt: skip
        uow.graph.promote(finished)
        if previous is not None:
            uow.graph.drop_projection_rows(previous.id)
        return {"projection_version": projection.version, **details}

    def _build_all(
        self, uow: UnitOfWork, projection: ProjectionVersion
    ) -> dict[UUID | None, _Build]:
        context = _Context.load(uow, projection.workspace_id)
        builds: dict[UUID | None, _Build] = {}
        for paper in _all_papers(uow, projection.workspace_id):
            builds[paper.id] = self._paper(uow, context, projection, paper)
        builds[None] = self._unscoped(uow, context, projection)
        return builds

    # ------------------------------------------------------------------- one paper
    def _paper(
        self, uow: UnitOfWork, context: _Context, projection: ProjectionVersion, paper: Paper
    ) -> _Build:
        build = _Build(projection.id, paper.tenant_id, paper.workspace_id, paper.id)
        paper_node = context.paper_node(build, paper)
        versions = uow.library.list_versions(paper.workspace_id, paper.id)
        runs: dict[UUID, ExtractionRun] = {}
        for version in versions:
            node = build.node(
                RefType.PAPER_VERSION, version.id, version.version_label, paper.id,
                {"version_kind": version.version_kind.value, "source": version.source.value},
            )  # fmt: skip
            build.edge(StructuralPredicate.HAS_VERSION, paper_node, node,
                       record=(GraphRecordType.PAPER_VERSION, version.id))  # fmt: skip
            run = _latest_run(uow, paper.workspace_id, version.id)
            if run is not None:
                runs[version.id] = run
        for version_id, run in runs.items():
            self._content(uow, context, build, version_id, run)
        self._citations(uow, context, build, [v.id for v in versions])
        return build

    def _content(
        self, uow: UnitOfWork, context: _Context, build: _Build, version_id: UUID,
        run: ExtractionRun,
    ) -> None:  # fmt: skip
        workspace_id = build.workspace_id
        version_node = build.nodes[node_id(build.projection_version_id, RefType.PAPER_VERSION,
                                           version_id)]  # fmt: skip
        experiments = [
            e for e in uow.extraction.list_experiments(workspace_id, version_id)
            if e.extraction_run_id == run.id
        ]  # fmt: skip
        results = [
            r for r in uow.extraction.list_results(workspace_id, version_id)
            if r.extraction_run_id == run.id
        ]  # fmt: skip
        links = uow.extraction.list_links("result_evidence", [r.id for r in results])
        spans: dict[UUID, list[UUID]] = {}
        for link in links:
            if link.verification_status is not VerificationStatus.FAILED:
                spans.setdefault(link.owner_id, []).append(link.evidence_span_id)
        mentions = [m for m in uow.graph.mentions_of([version_id]) if m.extraction_run_id == run.id]
        relationships = [
            r for r in uow.graph.list_relationships(workspace_id, paper_version_ids=[version_id])
            if r.extraction_run_id == run.id
        ]  # fmt: skip
        context.need(
            [final_entity(m.entity_id, context.merged) for m in mentions]
            + [r.metric_entity_id for r in results]
            + [r.subject_entity_id for r in results if r.subject_entity_id]
            + [r.object_id for r in relationships if r.object_type is RefType.ENTITY]
            + [r.subject_id for r in relationships if r.subject_type is RefType.ENTITY],
            uow,
        )
        experiment_nodes: dict[UUID, GraphNode] = {}
        for experiment in experiments:
            node = build.node(RefType.EXPERIMENT, experiment.id, experiment.label, build.paper_id,
                              {"review_status": experiment.review_status.value})  # fmt: skip
            experiment_nodes[experiment.id] = node
            build.edge(StructuralPredicate.HAS_EXPERIMENT, version_node, node,
                       record=(GraphRecordType.EXPERIMENT, experiment.id))  # fmt: skip
        for result in results:
            metric = context.entity(result.metric_entity_id)
            node = build.node(
                RefType.RESULT, result.id,
                f"{metric.canonical_name if metric else 'value'} = {result.value_text}",
                build.paper_id,
                {"value_text": result.value_text,
                 "value_numeric": str(result.value_numeric) if result.value_numeric is not None
                 else None,
                 "direction": result.direction.value, "value_origin": result.value_origin.value,
                 "review_status": result.review_status.value},
            )  # fmt: skip
            evidence = {
                "evidence_span_ids": [str(s) for s in spans.get(result.id, [])[:MAX_EDGE_SPANS]]
            }
            owner = experiment_nodes.get(result.experiment_id)
            if owner is not None:
                build.edge(
                    StructuralPredicate.HAS_RESULT, owner, node,
                    record=(GraphRecordType.RESULT, result.id), qualifiers=evidence,
                )  # fmt: skip
            if result.subject_entity_id is not None:
                subject = context.entity_node(build, result.subject_entity_id)
                if subject is not None:
                    build.edge(
                        StructuralPredicate.RESULT_FOR, node, subject,
                        record=(GraphRecordType.RESULT, result.id), qualifiers=evidence,
                    )  # fmt: skip
        by_entity: dict[UUID, list[Any]] = {}
        for mention in mentions:
            by_entity.setdefault(final_entity(mention.entity_id, context.merged), []).append(
                mention
            )
        for entity_id, found in by_entity.items():
            target = context.entity_node(build, entity_id)
            if target is None:
                continue
            build.edge(
                StructuralPredicate.MENTIONS, version_node, target,
                record=(GraphRecordType.ENTITY_MENTION, found[0].id),
                qualifiers={"mentions": len(found),
                            "evidence_span_ids": [str(m.evidence_span_id)
                                                  for m in found[:MAX_EDGE_SPANS]]},
            )  # fmt: skip
        evidence_links = uow.extraction.list_links(
            "relationship_evidence", [r.id for r in relationships]
        )
        by_relationship: dict[UUID, list[UUID]] = {}
        for link in evidence_links:
            if link.verification_status is not VerificationStatus.FAILED:
                by_relationship.setdefault(link.owner_id, []).append(link.evidence_span_id)
        for relationship in relationships:
            self._relationship_edge(context, build, relationship, by_relationship)

    def _relationship_edge(
        self, context: _Context, build: _Build, relationship: Relationship,
        spans: Mapping[UUID, list[UUID]],
    ) -> None:  # fmt: skip
        source = context.endpoint(build, relationship.subject_type, relationship.subject_id)
        target = context.endpoint(build, relationship.object_type, relationship.object_id)
        if source is None or target is None or source.id == target.id:
            return
        build.edge(
            relationship.predicate, source, target, relationship=relationship,
            qualifiers={**dict(relationship.qualifiers), "derivation": relationship.derivation,
                        "evidence_span_ids": [str(s) for s in
                                              spans.get(relationship.id, [])[:MAX_EDGE_SPANS]]},
        )  # fmt: skip

    def _citations(
        self, uow: UnitOfWork, context: _Context, build: _Build, version_ids: list[UUID]
    ) -> None:
        citations = [c for c in uow.graph.citations_of(version_ids) if c.resolved_paper_id]
        mentions = uow.graph.citation_mentions([c.id for c in citations])
        for citation in citations:
            assert citation.resolved_paper_id is not None  # noqa: S101
            cited = context.paper(uow, citation.resolved_paper_id)
            if cited is None or citation.reference_entry_span_id is None:
                continue
            source = build.nodes[node_id(build.projection_version_id, RefType.PAPER_VERSION,
                                         citation.citing_paper_version_id)]  # fmt: skip
            target = context.paper_node(build, cited)
            if source.paper_id == target.canonical_id:
                continue  # a paper citing itself adds nothing to traverse
            build.edge(
                Predicate.CITES, source, target, citation_id=citation.id,
                qualifiers={
                    "label": citation.label,
                    "entry_span_id": str(citation.reference_entry_span_id),
                    "evidence_span_ids": [str(s) for s in
                                          mentions.get(citation.id, [])[:MAX_EDGE_SPANS]],
                    "resolution": dict(citation.resolution or {}),
                },
            )  # fmt: skip

    def _unscoped(
        self, uow: UnitOfWork, context: _Context, projection: ProjectionVersion
    ) -> _Build:
        """Relationships read from no paper, such as a person's between two entities."""
        build = _Build(projection.id, projection.tenant_id, projection.workspace_id, None)
        relationships = uow.graph.list_relationships(projection.workspace_id, unscoped=True)
        context.need(
            [r.subject_id for r in relationships if r.subject_type is RefType.ENTITY]
            + [r.object_id for r in relationships if r.object_type is RefType.ENTITY],
            uow,
        )
        links = uow.extraction.list_links("relationship_evidence", [r.id for r in relationships])
        spans: dict[UUID, list[UUID]] = {}
        for link in links:
            spans.setdefault(link.owner_id, []).append(link.evidence_span_id)
        for relationship in relationships:
            if (
                relationship.subject_type is RefType.ENTITY
                and relationship.object_type is RefType.ENTITY
            ):
                self._relationship_edge(context, build, relationship, spans)
        return build

    # ---------------------------------------------------------------- inspection
    def check(self, tenant_id: UUID, workspace_id: UUID) -> dict[str, Any]:
        """Integrity of the current projection, and whether it matches the canonical records.

        The expected graph is built in memory from the canonical records and compared by
        fingerprint with what is stored; nothing is written.
        """
        with self._uow.begin(tenant_id) as uow:
            projection = uow.graph.projection(workspace_id)
            if projection is None:
                return {"projection_version": None, "in_sync": False, "problems": []}
            stored_nodes = uow.graph.all_nodes(projection.id)
            stored_edges = uow.graph.all_edges(projection.id)
            builds = self._build_all(uow, projection)
            expected_nodes = {n.id: n for b in builds.values() for n in b.nodes.values()}
            expected_edges = [e for b in builds.values() for e in b.edges.values()]
            touched = {e.source_node_id for e in expected_edges} | {
                e.target_node_id for e in expected_edges
            }
            kept = [
                n for n in expected_nodes.values()
                if n.id in touched or n.node_type in (RefType.PAPER, RefType.PAPER_VERSION)
            ]  # fmt: skip
            problems = uow.graph.provenance_problems(projection.id)
            stored = fingerprint(stored_nodes, stored_edges)
            expected = fingerprint(kept, expected_edges)
            return {
                "projection_version": projection.version,
                "nodes": len(stored_nodes),
                "edges": len(stored_edges),
                "fingerprint": stored,
                "expected_fingerprint": expected,
                "in_sync": stored == expected,
                "problems": problems,
                **{k: v for k, v in projection.details.items() if k in _versions()},
            }


@dataclass
class _Context:
    """Lookups shared by every paper of one build."""

    workspace_id: UUID
    merged: dict[UUID, UUID]
    entities: dict[UUID, Entity] = field(default_factory=dict)
    aliases: dict[UUID, list[str]] = field(default_factory=dict)
    papers: dict[UUID, Paper | None] = field(default_factory=dict)

    @classmethod
    def load(cls, uow: UnitOfWork, workspace_id: UUID) -> _Context:
        return cls(workspace_id, uow.graph.merged_entities(workspace_id))

    def need(self, entity_ids: Iterable[UUID], uow: UnitOfWork) -> None:
        wanted = {final_entity(e, self.merged) for e in entity_ids} - set(self.entities)
        if wanted:
            self.entities.update(uow.extraction.get_entities(wanted))
            self.aliases.update(uow.graph.aliases_of(wanted))

    def entity(self, entity_id: UUID) -> Entity | None:
        return self.entities.get(final_entity(entity_id, self.merged))

    def entity_node(self, build: _Build, entity_id: UUID) -> GraphNode | None:
        entity = self.entity(entity_id)
        if entity is None:
            return None
        return build.node(
            RefType.ENTITY, entity.id, entity.canonical_name, None,
            {"entity_type": entity.entity_type.value,
             "aliases": sorted(self.aliases.get(entity.id, []))},
        )  # fmt: skip

    def paper(self, uow: UnitOfWork, paper_id: UUID) -> Paper | None:
        if paper_id not in self.papers:
            self.papers[paper_id] = uow.library.get_paper(self.workspace_id, paper_id)
        return self.papers[paper_id]

    def paper_node(self, build: _Build, paper: Paper) -> GraphNode:
        return build.node(
            RefType.PAPER, paper.id, paper.title, paper.id,
            {"year": paper.year, "venue": paper.venue,
             "retraction_status": paper.retraction_status.value},
        )  # fmt: skip

    def endpoint(self, build: _Build, ref_type: RefType, ref_id: UUID) -> GraphNode | None:
        if ref_type is RefType.ENTITY:
            return self.entity_node(build, ref_id)
        identifier = node_id(build.projection_version_id, ref_type, ref_id)
        if identifier in build.nodes:
            return build.nodes[identifier]
        if ref_type is RefType.PAPER and ref_id in self.papers and self.papers[ref_id]:
            return self.paper_node(build, self.papers[ref_id])  # type: ignore[arg-type]
        return None


def _latest_run(uow: UnitOfWork, workspace_id: UUID, version_id: UUID) -> ExtractionRun | None:
    runs = uow.extraction.list_runs(workspace_id, version_id)
    return next((run for run in runs if run.status is RunStatus.SUCCEEDED), None)


def _all_papers(uow: UnitOfWork, workspace_id: UUID) -> list[Paper]:
    papers: list[Paper] = []
    while True:
        page = uow.library.list_papers(workspace_id, 500, len(papers))
        papers.extend(page)
        if len(page) < 500:
            return papers
