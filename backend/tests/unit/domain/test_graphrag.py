"""Communities, the graph they are found in, their reports and their ranking."""

import random
from itertools import combinations, pairwise
from uuid import UUID, uuid4

import pytest

from app.domain.common.errors import InvalidInputError
from app.domain.graph.models import GraphEdge, GraphNode, GraphPredicate
from app.domain.graphrag.adapter import CorpusLink, CorpusNode, corpus_graph
from app.domain.graphrag.communities import hierarchy, modularity
from app.domain.graphrag.models import (
    CommunityReport,
    Finding,
    IndexConfiguration,
    NodeKey,
    NodeType,
    ReviewPolicy,
)
from app.domain.graphrag.ranking import rank
from app.domain.graphrag.reports import community_input, extractive_report
from app.domain.vocabulary import (
    GraphRecordType,
    Predicate,
    RefType,
    RelationshipBasis,
    ReportKind,
    ReviewStatus,
    StructuralPredicate,
)

TENANT, WORKSPACE = uuid4(), uuid4()


# ------------------------------------------------------------------- communities
def two_cliques(bridge: float = 0.1) -> tuple[list[str], dict[tuple[str, str], float]]:
    left, right = ["a1", "a2", "a3", "a4"], ["b1", "b2", "b3", "b4"]
    weights = {pair: 1.0 for group in (left, right) for pair in combinations(group, 2)}
    weights[("a1", "b1")] = bridge
    return left + right, weights


def test_two_dense_groups_joined_by_a_weak_edge_are_two_communities() -> None:
    nodes, weights = two_cliques()

    levels = hierarchy(nodes, weights)

    assert levels, "a graph with edges has at least one level"
    broadest = levels[0]
    assert sorted(sorted(c) for c in broadest) == [
        ["a1", "a2", "a3", "a4"],
        ["b1", "b2", "b3", "b4"],
    ]
    assert modularity(broadest, weights) > modularity([frozenset(nodes)], weights)


def test_the_same_graph_always_gives_the_same_communities() -> None:
    rng = random.Random(7)  # noqa: S311 - a seeded generator makes the test graph
    nodes = [f"n{i:02d}" for i in range(40)]
    weights: dict[tuple[str, str], float] = {}
    for a, b in combinations(nodes, 2):
        same_block = int(a[1:]) // 10 == int(b[1:]) // 10
        if rng.random() < (0.6 if same_block else 0.03):
            weights[(a, b)] = round(rng.uniform(0.5, 2.0), 3)

    first = hierarchy(nodes, weights)
    shuffled_nodes = nodes[:]
    rng.shuffle(shuffled_nodes)
    shuffled_weights = dict(rng.sample(sorted(weights.items()), len(weights)))
    second = hierarchy(shuffled_nodes, shuffled_weights)

    assert [sorted(sorted(c) for c in level) for level in first] == [
        sorted(sorted(c) for c in level) for level in second
    ]


def test_levels_are_nested_partitions_of_every_node() -> None:
    rng = random.Random(3)  # noqa: S311 - a seeded generator makes the test graph
    nodes = [f"n{i:03d}" for i in range(120)]
    weights = {
        (a, b): 1.0
        for a, b in combinations(nodes, 2)
        if rng.random() < (0.3 if int(a[1:]) // 8 == int(b[1:]) // 8 else 0.004)
    }

    levels = hierarchy(nodes, weights, max_levels=6)

    for level in levels:
        assert sorted(node for community in level for node in community) == nodes
    for coarse, fine in pairwise(levels):
        for community in fine:
            assert sum(1 for parent in coarse if community <= parent) == 1


def test_levels_beyond_the_limit_keep_the_finest_and_the_broadest() -> None:
    rng = random.Random(11)  # noqa: S311 - a seeded generator makes the test graph
    nodes = [f"n{i:03d}" for i in range(200)]
    weights = {
        (a, b): 1.0
        for a, b in combinations(nodes, 2)
        if rng.random() < (0.25 if int(a[1:]) // 5 == int(b[1:]) // 5 else 0.003)
    }
    full = hierarchy(nodes, weights, max_levels=6)
    assert len(full) >= 2

    one = hierarchy(nodes, weights, max_levels=1)
    assert one == [full[-1]]  # the finest level
    two = hierarchy(nodes, weights, max_levels=2)
    assert two == [full[0], full[-1]]


def test_a_graph_without_edges_has_no_communities() -> None:
    assert hierarchy(["a", "b", "c"], {}) == []
    assert hierarchy(["a", "b"], {("a", "b"): 0.0, ("a", "a"): 3.0}) == []
    assert modularity([frozenset({"a"})], {}) == 0.0


# --------------------------------------------------------------------- the adapter
class Projection:
    """A small graph projection built by hand."""

    def __init__(self) -> None:
        self.version = uuid4()
        self.nodes: list[GraphNode] = []
        self.edges: list[GraphEdge] = []

    def node(
        self, node_type: RefType, label: str, paper_id: UUID | None = None, **properties: str
    ) -> GraphNode:
        canonical = uuid4()
        node = GraphNode(
            id=uuid4(), tenant_id=TENANT, workspace_id=WORKSPACE,
            projection_version_id=self.version, node_type=node_type, canonical_id=canonical,
            label=label, paper_id=canonical if node_type is RefType.PAPER else paper_id,
            properties=properties,
        )  # fmt: skip
        self.nodes.append(node)
        return node

    def edge(
        self,
        predicate: GraphPredicate,
        source: GraphNode,
        target: GraphNode,
        *,
        status: ReviewStatus | None = None,
        spans: tuple[UUID, ...] = (),
        citation: bool = False,
    ) -> GraphEdge:
        structural = isinstance(predicate, StructuralPredicate)
        relationship = None if structural or citation else uuid4()
        edge = GraphEdge(
            id=uuid4(), tenant_id=TENANT, workspace_id=WORKSPACE,
            projection_version_id=self.version, source_node_id=source.id,
            target_node_id=target.id, predicate=predicate, relationship_id=relationship,
            citation_id=uuid4() if citation else None,
            record_type=GraphRecordType.ENTITY_MENTION if structural else None,
            record_id=uuid4() if structural else None,
            basis=None if structural else RelationshipBasis.EVIDENCE,
            review_status=None if structural else (status or ReviewStatus.PROPOSED),
            paper_id=source.paper_id, qualifiers={"evidence_span_ids": [str(s) for s in spans]},
        )  # fmt: skip
        self.edges.append(edge)
        return edge


@pytest.fixture
def projection() -> Projection:
    graph = Projection()
    worldsim = graph.node(RefType.PAPER, "WorldSim: Latent Video World Models")
    dreamflow = graph.node(RefType.PAPER, "DreamFlow: Flow Matching for Driving")
    version = graph.node(RefType.PAPER_VERSION, "v1", worldsim.canonical_id)
    flow_version = graph.node(RefType.PAPER_VERSION, "v1", dreamflow.canonical_id)
    kinetics = graph.node(RefType.ENTITY, "Kinetics-600", entity_type="dataset")
    fvd = graph.node(RefType.ENTITY, "FVD", entity_type="metric")
    graph.edge(StructuralPredicate.HAS_VERSION, worldsim, version)
    graph.edge(StructuralPredicate.HAS_VERSION, dreamflow, flow_version)
    graph.edge(StructuralPredicate.MENTIONS, version, kinetics, spans=(uuid4(),))
    graph.edge(Predicate.USES_DATASET, version, kinetics, spans=(uuid4(),))
    graph.edge(
        Predicate.MEASURED_WITH, version, fvd, status=ReviewStatus.HUMAN_VERIFIED,
        spans=(uuid4(),),
    )  # fmt: skip
    graph.edge(Predicate.MEASURED_WITH, flow_version, fvd, status=ReviewStatus.REJECTED)
    graph.edge(Predicate.CITES, flow_version, worldsim, citation=True, spans=(uuid4(),))
    return graph


def keys_of(graph: Projection, *labels: str) -> tuple[NodeKey, ...]:
    found = {
        node.label: NodeKey(NodeType(node.node_type.value), node.canonical_id)
        for node in graph.nodes
        if node.node_type in (RefType.PAPER, RefType.ENTITY)
    }
    return tuple(next(key for name, key in found.items() if name.startswith(label))
                 for label in labels)  # fmt: skip


def pair(a: NodeKey, b: NodeKey) -> tuple[NodeKey, NodeKey]:
    """The two ends of a link, in the order the adapter stores them."""
    return (a, b) if a <= b else (b, a)


def test_versions_stand_for_their_paper_and_the_review_policy_filters_relationships(
    projection: Projection,
) -> None:
    worldsim, dreamflow, kinetics, fvd = keys_of(
        projection, "WorldSim", "DreamFlow", "Kinetics", "FVD"
    )

    accepted = corpus_graph(projection.nodes, projection.edges, IndexConfiguration())

    assert set(accepted.nodes) == {worldsim, dreamflow, kinetics, fvd}
    links = {link.ends: link for link in accepted.links.values()}
    # The mention is a weak tie; the proposed USES_DATASET is not admitted by default.
    assert links[pair(worldsim, kinetics)].predicates == {"MENTIONS"}
    assert links[pair(worldsim, kinetics)].weight == pytest.approx(0.5)
    assert links[pair(worldsim, fvd)].weight == pytest.approx(2.0)
    citation = links[pair(worldsim, dreamflow)]
    assert citation.predicates == {"CITES"}
    assert len(citation.citation_ids) == 1
    assert citation.paper_ids == {dreamflow.canonical_id}
    # Rejected relationships never count, and nothing inside one paper is a link.
    assert pair(dreamflow, fvd) not in links
    assert len(links) == 3

    lenient = corpus_graph(
        projection.nodes,
        projection.edges,
        IndexConfiguration(review_policy=ReviewPolicy.NOT_REJECTED, include_citations=False),
    )
    tie = lenient.links[pair(worldsim, kinetics)]
    assert tie.predicates == {"MENTIONS", "USES_DATASET"}
    assert tie.weight == pytest.approx(2.5)
    assert len(tie.evidence_span_ids) == 2
    assert len(tie.relationship_ids) == 1
    assert pair(worldsim, dreamflow) not in lenient.links
    assert pair(dreamflow, fvd) not in lenient.links


def test_the_fingerprint_depends_on_what_the_graph_says_not_on_row_identifiers(
    projection: Projection,
) -> None:
    configuration = IndexConfiguration()
    first = corpus_graph(projection.nodes, projection.edges, configuration)
    again = corpus_graph(projection.nodes[::-1], projection.edges[::-1], configuration)
    assert first.fingerprint() == again.fingerprint()

    without_mentions = corpus_graph(
        projection.nodes, projection.edges, IndexConfiguration(include_mentions=False)
    )
    assert without_mentions.fingerprint() != first.fingerprint()


# ------------------------------------------------------------------------- reports
def node(node_type: NodeType, label: str, entity_type: str | None = None) -> CorpusNode:
    return CorpusNode(NodeKey(node_type, uuid4()), label, entity_type)


def link(a: CorpusNode, b: CorpusNode, weight: float, predicate: str, *, spans: int = 1,
         citing: CorpusNode | None = None) -> CorpusLink:  # fmt: skip
    first, second = sorted((a.key, b.key))
    made = CorpusLink(first, second, weight, {predicate})
    made.evidence_span_ids = [uuid4() for _ in range(spans)]
    made.relationship_ids = {uuid4()} if predicate != "CITES" else set()
    made.citation_ids = {uuid4()} if predicate == "CITES" else set()
    paper = citing or (a if a.key.node_type is NodeType.PAPER else b)
    made.paper_ids = {paper.key.canonical_id}
    return made


def test_an_extractive_report_says_what_the_graph_says_with_its_evidence() -> None:
    worldsim = node(NodeType.PAPER, "WorldSim: Latent Video World Models")
    terranav = node(NodeType.PAPER, "TerraNav: Navigation in Imagined Worlds")
    pixelleap = node(NodeType.PAPER, "PixelLeap")
    kinetics = node(NodeType.ENTITY, "Kinetics-600", "dataset")
    fvd = node(NodeType.ENTITY, "FVD", "metric")
    links = [
        link(worldsim, kinetics, 2.0, "USES_DATASET", spans=2),
        link(terranav, kinetics, 0.5, "MENTIONS"),
        link(worldsim, fvd, 1.5, "MEASURED_WITH"),
        link(pixelleap, fvd, 0.5, "MENTIONS", spans=0),
        link(terranav, worldsim, 1.0, "CITES", citing=terranav),
    ]
    outside = node(NodeType.ENTITY, "nuScenes", "dataset")
    links.append(link(worldsim, outside, 3.0, "USES_DATASET"))

    community = community_input([worldsim, terranav, pixelleap, kinetics, fvd], links)
    report = extractive_report(community, max_findings=8)

    assert report.kind is ReportKind.EXTRACTIVE
    assert report.title == "Kinetics-600, FVD"
    assert report.summary.startswith("3 papers and 2 entities.")
    assert "Datasets: Kinetics-600." in report.summary
    assert "Metrics: FVD." in report.summary
    texts = [finding.text for finding in report.findings]
    assert texts[0] == (
        "2 papers in this community mention or use the dataset Kinetics-600: WorldSim and TerraNav."
    )
    assert "WorldSim is cited by 1 paper in this community: TerraNav." in texts
    # A finding about one paper says so in the singular.
    single = community_input([terranav, fvd], [link(terranav, fvd, 0.5, "MENTIONS")])
    assert [f.text for f in extractive_report(single, max_findings=8).findings] == [
        "1 paper in this community mentions the metric FVD: TerraNav."
    ]
    kinetics_finding = report.findings[0]
    assert len(kinetics_finding.evidence_span_ids) == 3
    assert set(kinetics_finding.paper_ids) == {worldsim.key.canonical_id, terranav.key.canonical_id}
    # The FVD finding keeps WorldSim's evidence; nuScenes lies outside the community.
    assert not any("nuScenes" in text for text in texts)
    assert all(finding.evidence_span_ids for finding in report.findings)


def test_reports_are_clipped_and_findings_without_text_dropped() -> None:
    report = CommunityReport(
        title="  ",
        summary="word " * 1000,
        findings=(Finding("  "), Finding("kept " * 200)),
        kind=ReportKind.MODEL,
    )
    assert report.title == "(untitled)"
    assert len(report.summary) == 2000
    assert report.summary.endswith("\N{HORIZONTAL ELLIPSIS}")
    assert len(report.findings) == 1
    assert len(report.findings[0].text) == 600


def test_a_finding_survives_its_stored_form() -> None:
    finding = Finding("text", (uuid4(),), (uuid4(),), (uuid4(), uuid4()), (uuid4(),))
    assert Finding.from_json(finding.as_json()) == finding


def test_the_configuration_is_checked_and_survives_its_stored_form() -> None:
    configuration = IndexConfiguration(
        review_policy=ReviewPolicy.NOT_REJECTED, resolution=1.5, max_levels=3
    )
    assert IndexConfiguration.from_json(configuration.as_json()) == configuration
    assert IndexConfiguration.from_json({}) == IndexConfiguration()
    for bad in ({"resolution": 0}, {"max_levels": 9}, {"min_community_size": 1}):
        with pytest.raises(InvalidInputError):
            IndexConfiguration.from_json(bad)


# ------------------------------------------------------------------------- ranking
def test_communities_are_ranked_by_how_well_their_reports_match_the_question() -> None:
    documents = {
        "driving": "Driving world models: nuScenes, flow matching, closed-loop planning.",
        "video": "Video prediction on Kinetics-600 measured with FVD and latent diffusion.",
        "robots": "Robot pushing, BAIR, action-conditioned prediction.",
    }
    ranked = rank("Which approaches to video prediction use latent diffusion?", documents)
    assert [key for key, _ in ranked][:2] == ["video", "robots"]
    assert all(score > 0 for _, score in ranked)
    assert rank("quantum chromodynamics", documents) == []
    assert rank("", documents) == []


def test_only_words_that_tell_communities_apart_choose_one() -> None:
    documents = {
        "driving": "2 papers in this community mention the dataset nuScenes.",
        "robots": "3 papers in this community mention the dataset BAIR Robot Pushing.",
    }
    # Words about the papers themselves, and words every report has, choose nothing.
    assert rank("What are the main research themes across the papers?", documents) == []
    assert rank("Which dataset do they use?", documents) == []
    assert [key for key, _ in rank("What do the papers say about nuScenes?", documents)] == [
        "driving"
    ]
    # With a single report there is nothing to tell apart; a shared word still counts.
    assert rank("nuScenes dataset", {"only": documents["driving"]})[0][0] == "only"
