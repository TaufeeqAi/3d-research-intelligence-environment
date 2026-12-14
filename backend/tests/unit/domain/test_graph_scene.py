"""The scene read model: anchoring, folding, focus and truncation of a graph build."""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.domain.common.errors import InvalidInputError, NotFoundError
from app.domain.graph.models import GraphEdge, GraphFilter, GraphNode, GraphPredicate
from app.domain.graph.scene import (
    MAX_EDGE_SAMPLE,
    Scene,
    SceneGranularity,
    SceneOptions,
    build_scene,
    edge_spans,
    scene_edge_id,
)
from app.domain.vocabulary import (
    GraphRecordType,
    Predicate,
    RefType,
    RelationshipBasis,
    ReviewStatus,
    StructuralPredicate,
)

TENANT, WORKSPACE, BUILD = UUID(int=1), UUID(int=2), UUID(int=3)


@dataclass
class Graph:
    nodes: dict[str, GraphNode] = field(default_factory=dict)
    edges: list[GraphEdge] = field(default_factory=list)

    def node(
        self,
        name: str,
        node_type: RefType,
        paper: str | None = None,
        **properties: Any,
    ) -> GraphNode:
        canonical = uuid4()
        paper_id = (
            canonical if node_type is RefType.PAPER else self.nodes[paper].canonical_id
            if paper else None
        )  # fmt: skip
        created = GraphNode(
            uuid4(), TENANT, WORKSPACE, BUILD, node_type, canonical, name, paper_id, properties
        )
        self.nodes[name] = created
        return created

    def edge(
        self,
        predicate: GraphPredicate,
        source: str,
        target: str,
        *,
        status: ReviewStatus | None = ReviewStatus.PROPOSED,
        spans: tuple[UUID, ...] = (),
        citation: bool = False,
        entry: UUID | None = None,
    ) -> GraphEdge:
        structural = isinstance(predicate, StructuralPredicate)
        start, end = self.nodes[source], self.nodes[target]
        qualifiers: dict[str, Any] = {"evidence_span_ids": [str(span) for span in spans]}
        if entry is not None:
            qualifiers["entry_span_id"] = str(entry)
        created = GraphEdge(
            uuid4(), TENANT, WORKSPACE, BUILD, start.id, end.id, predicate,
            None if structural or citation else uuid4(),
            uuid4() if citation else None,
            GraphRecordType.ENTITY_MENTION if structural else None,
            uuid4() if structural else None,
            None if structural else RelationshipBasis.EVIDENCE,
            None if structural else status,
            start.paper_id or end.paper_id,
            qualifiers,
        )  # fmt: skip
        self.edges.append(created)
        return created

    def id(self, name: str) -> UUID:
        return self.nodes[name].id

    def build(self, scope: GraphFilter | None = None, **options: Any) -> Scene:
        return build_scene(list(self.nodes.values()), self.edges, SceneOptions(**options), scope)


SPANS = [UUID(int=100 + n) for n in range(5)]


def _lab() -> Graph:
    """Two papers and their records, a method, a metric and an entity nothing touches.

    WorldSim (2020) reports two results measured with FVD; it mentions OurNet. RoadDream (2022)
    cites WorldSim and proposes OurNet, a statement a reviewer rejected.
    """
    graph = Graph()
    graph.node("worldsim", RefType.PAPER, year=2020, venue="ICLR", retraction_status="none")
    graph.node("roaddream", RefType.PAPER, year=2022, retraction_status="retracted")
    graph.node("worldsim v1", RefType.PAPER_VERSION, "worldsim")
    graph.node("roaddream v1", RefType.PAPER_VERSION, "roaddream")
    graph.node("experiment", RefType.EXPERIMENT, "worldsim")
    graph.node("fvd 87.5", RefType.RESULT, "worldsim")
    graph.node("fvd 90.1", RefType.RESULT, "worldsim")
    graph.node("OurNet", RefType.ENTITY, entity_type="method")
    graph.node("FVD", RefType.ENTITY, entity_type="metric")
    graph.node("Lonely", RefType.ENTITY, entity_type="dataset")

    graph.edge(StructuralPredicate.HAS_VERSION, "worldsim", "worldsim v1")
    graph.edge(StructuralPredicate.HAS_VERSION, "roaddream", "roaddream v1")
    graph.edge(StructuralPredicate.HAS_EXPERIMENT, "worldsim v1", "experiment")
    graph.edge(StructuralPredicate.HAS_RESULT, "experiment", "fvd 87.5")
    graph.edge(StructuralPredicate.HAS_RESULT, "experiment", "fvd 90.1")
    graph.edge(Predicate.REPORTS, "worldsim", "fvd 87.5", spans=(SPANS[0],))
    graph.edge(Predicate.MEASURED_WITH, "fvd 87.5", "FVD", spans=(SPANS[0],))
    graph.edge(Predicate.MEASURED_WITH, "fvd 90.1", "FVD",
               status=ReviewStatus.HUMAN_VERIFIED, spans=(SPANS[0], SPANS[1]))  # fmt: skip
    graph.edge(StructuralPredicate.MENTIONS, "worldsim v1", "OurNet", spans=(SPANS[2],))
    graph.edge(Predicate.PROPOSES, "roaddream", "OurNet", status=ReviewStatus.REJECTED)
    graph.edge(Predicate.CITES, "roaddream v1", "worldsim", citation=True, entry=SPANS[3])
    return graph


def _edges(graph: Graph, scene: Scene) -> dict[tuple[str, str, str], Any]:
    names = {node.id: name for name, node in graph.nodes.items()}
    return {(names[e.source], names[e.target], e.predicate): e for e in scene.edges}


def _names(graph: Graph, scene: Scene) -> list[str]:
    names = {node.id: name for name, node in graph.nodes.items()}
    return [names[item.node.id] for item in scene.nodes]


def test_research_granularity_anchors_records_to_their_paper_and_folds_edges() -> None:
    graph = _lab()
    scene = graph.build()

    assert set(_names(graph, scene)) == {"worldsim", "roaddream", "OurNet", "FVD"}
    edges = _edges(graph, scene)
    # Versions, experiments and results fold into the paper; the structure between them and
    # the paper's report of its own result become loops, and loops are dropped.
    assert set(edges) == {
        ("worldsim", "FVD", "MEASURED_WITH"),
        ("worldsim", "OurNet", "MENTIONS"),
        ("roaddream", "worldsim", "CITES"),
    }
    measured = edges[("worldsim", "FVD", "MEASURED_WITH")]
    assert measured.weight == 2
    assert measured.evidence_count == 2
    assert measured.review_statuses == {"human_verified": 1, "proposed": 1}
    assert not measured.structural
    assert len(measured.graph_edge_ids) == 2
    assert list(measured.graph_edge_ids) == sorted(measured.graph_edge_ids)
    mentions = edges[("worldsim", "OurNet", "MENTIONS")]
    assert mentions.structural
    assert mentions.review_statuses == {}
    assert mentions.evidence_count == 1
    # A citation's reference entry is its evidence when no citing sentence was found.
    assert edges[("roaddream", "worldsim", "CITES")].evidence_count == 1
    assert scene.truncated is False
    assert (scene.total_nodes, scene.total_edges) == (4, 3)
    assert scene.focus_node_id is None


def test_nodes_carry_their_kind_year_and_degree() -> None:
    graph = _lab()
    scene = graph.build()
    by_name = dict(zip(_names(graph, scene), scene.nodes, strict=True))

    worldsim, roaddream = by_name["worldsim"], by_name["roaddream"]
    assert (worldsim.kind, worldsim.year, worldsim.first_year) == ("paper", 2020, 2020)
    assert (worldsim.venue, worldsim.retracted, worldsim.degree) == ("ICLR", False, 3)
    assert (roaddream.retracted, roaddream.degree) == (True, 1)
    ournet = by_name["OurNet"]
    assert (ournet.kind, ournet.year, ournet.first_year, ournet.degree) == ("method", None, 2020, 1)
    assert by_name["FVD"].kind == "metric"
    # Ranked by degree, papers before entities on a tie.
    assert _names(graph, scene)[:2] == ["worldsim", "roaddream"]


def test_rejected_statements_are_left_out_unless_asked_for() -> None:
    graph = _lab()
    edges = _edges(graph, graph.build(include_rejected=True))

    proposes = edges[("roaddream", "OurNet", "PROPOSES")]
    assert proposes.review_statuses == {"rejected": 1}
    scene = graph.build(include_rejected=True)
    ournet = next(n for n in scene.nodes if n.node.id == graph.id("OurNet"))
    assert ournet.first_year == 2020  # the earliest of WorldSim (2020) and RoadDream (2022)


def test_records_granularity_keeps_every_node_and_edge() -> None:
    graph = _lab()
    scene = graph.build(granularity=SceneGranularity.RECORDS)

    # Only the entity that nothing touches is left out.
    assert set(_names(graph, scene)) == set(graph.nodes) - {"Lonely"}
    assert len(scene.edges) == len(graph.edges) - 1  # the rejected statement
    assert all(edge.weight == 1 for edge in scene.edges)
    result = next(n for n in scene.nodes if n.node.id == graph.id("fvd 87.5"))
    assert (result.kind, result.year, result.first_year) == ("result", None, 2020)
    version = next(n for n in scene.nodes if n.node.id == graph.id("worldsim v1"))
    assert version.kind == "paper_version"


def test_edge_identifiers_are_stable_for_the_same_build() -> None:
    graph = _lab()
    first, second = graph.build(), graph.build()

    assert [e.id for e in first.edges] == [e.id for e in second.edges]
    for edge in first.edges:
        assert edge.id == scene_edge_id(edge.source, edge.target, edge.predicate)
    assert len({e.id for e in first.edges}) == len(first.edges)


def test_truncation_keeps_the_best_connected_nodes_and_their_edges() -> None:
    graph = _lab()
    scene = graph.build(limit=2)

    assert scene.truncated is True
    assert _names(graph, scene) == ["worldsim", "roaddream"]
    assert set(_edges(graph, scene)) == {("roaddream", "worldsim", "CITES")}
    # Totals describe the slice before it was cut.
    assert (scene.total_nodes, scene.total_edges) == (4, 3)


def test_a_focus_keeps_its_neighbourhood_and_anchors_to_the_paper() -> None:
    graph = _lab()

    # A result anchors to its paper.
    around_result = graph.build(focus_node_id=graph.id("fvd 87.5"), depth=1)
    assert around_result.focus_node_id == graph.id("worldsim")
    assert set(_names(graph, around_result)) == {"worldsim", "roaddream", "OurNet", "FVD"}

    near = graph.build(focus_node_id=graph.id("FVD"), depth=1)
    assert _names(graph, near) == ["FVD", "worldsim"]  # the focus comes first
    assert set(_edges(graph, near)) == {("worldsim", "FVD", "MEASURED_WITH")}
    assert (near.total_nodes, near.total_edges) == (2, 1)
    # Degree still counts the whole slice.
    assert next(n for n in near.nodes if n.node.id == graph.id("worldsim")).degree == 3

    two_hops = graph.build(focus_node_id=graph.id("FVD"), depth=2)
    assert set(_names(graph, two_hops)) == {"FVD", "worldsim", "roaddream", "OurNet"}

    # Truncation never drops the focus.
    only = graph.build(focus_node_id=graph.id("OurNet"), depth=2, limit=1)
    assert _names(graph, only) == ["OurNet"]
    assert only.truncated is True

    # At records granularity the focus is the node itself.
    record = graph.build(
        granularity=SceneGranularity.RECORDS, focus_node_id=graph.id("fvd 87.5"), depth=1
    )
    assert record.focus_node_id == graph.id("fvd 87.5")
    assert set(_names(graph, record)) == {"fvd 87.5", "experiment", "worldsim", "FVD"}


def test_a_focus_that_is_not_in_the_scope_is_not_found() -> None:
    graph = _lab()
    with pytest.raises(NotFoundError):
        graph.build(focus_node_id=uuid4())
    roaddream_only = GraphFilter(paper_ids=frozenset({graph.nodes["roaddream"].canonical_id}))
    with pytest.raises(NotFoundError):
        graph.build(roaddream_only, focus_node_id=graph.id("worldsim"))
    # An entity with no edge in the slice can still be the focus.
    lonely = graph.build(focus_node_id=graph.id("Lonely"))
    assert _names(graph, lonely) == ["Lonely"]


def test_a_project_scope_drops_other_papers_and_what_only_they_touch() -> None:
    graph = _lab()
    scope = GraphFilter(paper_ids=frozenset({graph.nodes["roaddream"].canonical_id}))
    scene = graph.build(scope)

    # The citation leads out of the project, and the only statement about OurNet is rejected.
    assert _names(graph, scene) == ["roaddream"]
    assert scene.edges == []


def test_a_folded_edge_names_at_most_fifty_graph_edges() -> None:
    graph = _lab()
    for _ in range(MAX_EDGE_SAMPLE + 10):
        graph.edge(StructuralPredicate.MENTIONS, "worldsim v1", "OurNet", spans=(uuid4(),))
    mentions = _edges(graph, graph.build())[("worldsim", "OurNet", "MENTIONS")]

    assert mentions.weight == MAX_EDGE_SAMPLE + 11
    assert len(mentions.graph_edge_ids) == MAX_EDGE_SAMPLE
    assert mentions.evidence_count == MAX_EDGE_SAMPLE + 11


def test_a_citation_lists_its_citing_sentences_then_its_reference_entry() -> None:
    graph = _lab()
    cites = graph.edge(Predicate.CITES, "roaddream v1", "worldsim", citation=True,
                       spans=(SPANS[4],), entry=SPANS[3])  # fmt: skip
    assert edge_spans(cites) == (SPANS[4], SPANS[3])
    statement = graph.edge(Predicate.PROPOSES, "worldsim", "OurNet", spans=(SPANS[1],))
    assert edge_spans(statement) == (SPANS[1],)


@pytest.mark.parametrize("bounds", [{"limit": 0}, {"limit": 5001}, {"depth": 0}, {"depth": 4}])
def test_scene_options_are_bounded(bounds: dict[str, int]) -> None:
    with pytest.raises(InvalidInputError):
        SceneOptions(**bounds)  # type: ignore[arg-type]
