"""The knowledge graph rules that need no database: reference lists, in-text citations,
resolution, relationship derivation, question anchors, identifiers, fingerprints, traversal
bounds and merge candidates."""

from collections.abc import Sequence
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from app.application.graph.service import find_merge_candidates
from app.application.ports import OutboxMessage
from app.domain.common.errors import InvalidInputError
from app.domain.documents.parsed import PageInfo, ParsedDocument, ParsedSection, TextLine
from app.domain.extraction.models import Entity
from app.domain.graph.derivation import (
    RULES_VERSION,
    AuthorFact,
    EntityFact,
    ExperimentFact,
    LinkFact,
    ResultFact,
    VersionFacts,
    derive,
)
from app.domain.graph.linking import (
    Anchor,
    CitationDirection,
    citation_direction,
    find_names,
)
from app.domain.graph.models import (
    GraphEdge,
    GraphFilter,
    GraphNode,
    HumanReview,
    Relationship,
    TraversalLimits,
    edge_id,
    final_entity,
    fingerprint,
    graph_predicate,
    node_id,
)
from app.domain.graph.references import (
    CandidatePaper,
    ReferenceEntry,
    candidates_from,
    find_citations_in_text,
    read_references,
    resolve_entry,
)
from app.domain.library.identifiers import normalize_identifier
from app.domain.vocabulary import (
    EntityStatus,
    EntityType,
    EvidenceRole,
    GraphRecordType,
    Origin,
    PaperIdentifierScheme,
    Predicate,
    RefType,
    RelationshipBasis,
    ReviewDecision,
    ReviewStatus,
    SectionKind,
    StructuralPredicate,
    VerificationStatus,
)
from app.worker import fan_out

EN_DASH = chr(0x2013)
NOW = datetime(2026, 12, 1, tzinfo=UTC)


# ------------------------------------------------------------------------ documents
def _document(body: str, references: Sequence[tuple[str, float]]) -> ParsedDocument:
    """A one-page document: an introduction, then a reference list of (line, left edge).

    Like the PDF parser's text layer, a blank line follows every block, headings included.
    """
    text = "Introduction\n\n" + body + "\n\n"
    reference_start = len(text)
    lines = [TextLine(1, 0, 12, 60, 70, (72.0,))]
    lines.append(TextLine(1, reference_start, reference_start + 10, 400, 410, (72.0,)))
    text += "References\n"
    top = 420.0
    for line, left in references:
        lines.append(TextLine(1, len(text), len(text) + len(line), top, top + 10, (left,)))
        text += line + "\n"
        top += 12
    sections = (
        ParsedSection(1, "Introduction", 1, SectionKind.INTRODUCTION, 1, 1, 0, reference_start),
        ParsedSection(2, "References", 1, SectionKind.REFERENCES, 1, 1, reference_start, len(text)),
    )
    return ParsedDocument(
        parser_name="test",
        parser_version="1",
        text=text,
        pages=(PageInfo(1, 612, 792, 0, len(text)),),
        lines=tuple(lines),
        sections=sections,
    )


BRACKETED = [
    ("[1] A. Smith and B. Lee. WorldSim: Learning Interactive World Simulators.", 72.0),
    ("    arXiv:2401.01234v2, 2024.", 72.0),
    ("[2] C. Jones. DreamFlow: Video Generation with Latent Flows. doi:10.5555/DF.2023.7.", 72.0),
    ("[3] D. Park. A Survey of Video Models. 2022.", 72.0),
    ("[4] E. Wu. Unrelated Work on Graphs. 2021.", 72.0),
]


def test_bracketed_entries_keep_their_labels_identifiers_and_years() -> None:
    entries = read_references(_document("We build on prior work [1].", BRACKETED))

    assert [entry.label for entry in entries] == ["[1]", "[2]", "[3]", "[4]"]
    assert [entry.number for entry in entries] == [1, 2, 3, 4]
    first = entries[0]
    assert first.text.startswith("A. Smith and B. Lee. WorldSim")
    assert first.text.endswith("2024.")  # the continuation line belongs to the entry
    assert first.arxiv_id == "2401.01234"
    assert first.year == 2024
    expected_doi = normalize_identifier(PaperIdentifierScheme.DOI, "10.5555/DF.2023.7").value
    assert entries[1].doi == expected_doi
    assert entries[1].parsed()["doi"] == expected_doi
    assert "doi" not in entries[2].parsed()


def test_numbered_entries_must_count_up() -> None:
    document = _document(
        "Text.",
        [
            ("1. A. Smith. WorldSim: Learning Interactive World Simulators.", 72.0),
            ("2023. Proceedings of a conference.", 72.0),
            ("2. C. Jones. DreamFlow: Video Generation with Latent Flows. 2023.", 72.0),
        ],
    )
    entries = read_references(document)

    assert [entry.label for entry in entries] == ["1.", "2."]
    assert "2023. Proceedings" in entries[0].text  # not taken for entry 2023


def test_hanging_indent_starts_an_entry_at_the_left_margin() -> None:
    document = _document(
        "Smith et al. (2023) learn worlds. Later work (Jones and Brown, 2022) uses flows.",
        [
            ("Jones, C. and Brown, D. Video Generation with Latent", 72.0),
            ("Flows. In CVPR, 2022.", 84.0),
            ("Smith, A., Lee, B., and Kim, C. Learning Interactive World", 72.0),
            ("Simulators. 2023.", 84.0),
        ],
    )
    entries = read_references(document)

    assert len(entries) == 2
    assert entries[0].label is None
    assert entries[0].number is None
    assert entries[0].year == 2022
    assert entries[1].year == 2023
    assert "Flows. In CVPR" in entries[0].text

    citations = find_citations_in_text(document, entries)
    cited = {(c.entry_ordinal, document.text[c.char_start : c.char_end]) for c in citations}
    assert cited == {
        (1, "Later work (Jones and Brown, 2022) uses flows."),
        (2, "Smith et al. (2023) learn worlds."),
    }


def test_numeric_markers_lists_and_ranges_cite_sentences_of_the_body() -> None:
    body = (
        "WorldSim [1] learns a simulator. "
        "Flows help [2, 3]. "
        f"Many works [1{EN_DASH}3] exist. "
        "A marker [9] names no entry."
    )
    document = _document(body, BRACKETED)
    entries = read_references(document)
    citations = find_citations_in_text(document, entries)

    by_entry: dict[int, list[str]] = {}
    for citation in citations:
        sentence = document.text[citation.char_start : citation.char_end]
        by_entry.setdefault(citation.entry_ordinal, []).append(sentence)
    assert by_entry[1] == ["WorldSim [1] learns a simulator.", f"Many works [1{EN_DASH}3] exist."]
    assert by_entry[2] == ["Flows help [2, 3].", f"Many works [1{EN_DASH}3] exist."]
    assert by_entry[3] == ["Flows help [2, 3].", f"Many works [1{EN_DASH}3] exist."]
    assert 4 not in by_entry  # never cited
    # The labels of the reference list itself are not citations.
    reference_start = document.sections[1].text_start
    assert all(citation.char_start < reference_start for citation in citations)


def test_a_document_without_a_reference_section_has_no_entries() -> None:
    document = ParsedDocument(
        parser_name="test",
        parser_version="1",
        text="Just text [1].",
        pages=(PageInfo(1, 612, 792, 0, 14),),
        lines=(),
    )
    assert read_references(document) == []
    assert find_citations_in_text(document, []) == []


# ----------------------------------------------------------------------- resolution
def _entry(text: str, *, doi: str | None = None, arxiv_id: str | None = None) -> ReferenceEntry:
    return ReferenceEntry(1, "[1]", 1, 0, len(text), text, doi, arxiv_id, None)


def test_resolution_prefers_doi_then_arxiv_then_title() -> None:
    worldsim, dreamflow, survey = uuid4(), uuid4(), uuid4()
    candidates = candidates_from(
        {
            worldsim: "WorldSim: Learning Interactive World Simulators",
            dreamflow: "DreamFlow: Video Generation with Latent Flows",
            survey: "Video",
        },
        {worldsim: [("arxiv_id", "2401.01234")], dreamflow: [("doi", "10.5555/df.2023.7")]},
    )

    by_doi = resolve_entry(_entry("Anything", doi="10.5555/df.2023.7"), candidates)
    assert by_doi is not None
    assert (by_doi.paper_id, by_doi.by) == (dreamflow, "doi")

    by_arxiv = resolve_entry(_entry("Anything", arxiv_id="2401.01234"), candidates)
    assert by_arxiv is not None
    assert (by_arxiv.paper_id, by_arxiv.by) == (worldsim, "arxiv_id")
    assert by_arxiv.as_json()["reader"] == "references-1"

    text = "A. Smith. WorldSim: learning interactive world-simulators. 2024."
    by_title = resolve_entry(_entry(text), candidates)
    assert by_title is not None
    assert (by_title.paper_id, by_title.by) == (worldsim, "title")

    # A title too short to be specific never matches on its own.
    assert resolve_entry(_entry("B. Video. 2021."), candidates) is None


def test_two_titles_of_the_same_length_are_ambiguous_and_a_longer_one_wins() -> None:
    first, second, longer = uuid4(), uuid4(), uuid4()
    text = "Graph Neural Network Layers and Graph Neural Network Models, extended edition"
    same_length = [
        CandidatePaper(first, "Graph Neural Network Layers"),
        CandidatePaper(second, "Graph Neural Network Models"),
    ]
    assert resolve_entry(_entry(text), same_length) is None

    with_longer = [*same_length, CandidatePaper(longer, "Graph Neural Network Models, extended")]
    resolution = resolve_entry(_entry(text), with_longer)
    assert resolution is not None
    assert resolution.paper_id == longer


# ----------------------------------------------------------------------- derivation
def _link(status: VerificationStatus = VerificationStatus.SUPPORT_VERIFIED) -> LinkFact:
    return LinkFact(uuid4(), status)


def _facts(**overrides: Any) -> VersionFacts:
    values: dict[str, Any] = {
        "paper_id": uuid4(),
        "paper_version_id": uuid4(),
        "entities": {},
        "mentions": {},
        "introduced": {},
        "experiments": (),
        "results": (),
    }
    values.update(overrides)
    return VersionFacts(**values)


def test_a_result_is_reported_and_its_metric_measured_with_the_results_evidence() -> None:
    experiment = ExperimentFact(uuid4(), "Table 1")
    metric = uuid4()
    accepted = ResultFact(
        uuid4(), experiment.id, None, metric, ReviewStatus.MACHINE_VERIFIED, (_link(),)
    )
    failed_only = ResultFact(
        uuid4(), experiment.id, None, uuid4(), ReviewStatus.PROPOSED,
        (_link(VerificationStatus.FAILED),),
    )  # fmt: skip
    facts = _facts(experiments=[experiment], results=[accepted, failed_only])

    drafts = derive(facts)
    reports = [d for d in drafts if d.predicate is Predicate.REPORTS]
    assert [(d.subject_id, d.object_id) for d in reports] == [(facts.paper_version_id, accepted.id)]
    assert reports[0].accepted
    assert reports[0].basis is RelationshipBasis.EVIDENCE
    assert reports[0].evidence[0].span_id == accepted.links[0].span_id
    assert reports[0].derivation == f"{RULES_VERSION}/reports"

    measured = [d for d in drafts if d.predicate is Predicate.MEASURED_WITH]
    assert [(d.subject_id, d.object_id) for d in measured] == [(experiment.id, metric)]
    assert measured[0].accepted
    assert measured[0].qualifiers == {"result_ids": [str(accepted.id)]}


def test_a_proposed_result_gives_relationships_that_wait_for_review() -> None:
    experiment = ExperimentFact(uuid4(), "Table 1")
    result = ResultFact(uuid4(), experiment.id, None, uuid4(), ReviewStatus.PROPOSED, (_link(),))
    drafts = derive(_facts(experiments=[experiment], results=[result]))
    assert drafts
    assert not any(draft.accepted for draft in drafts)


def test_baselines_are_compared_only_beside_a_method_the_paper_introduces() -> None:
    ours, baseline, dataset_row = uuid4(), uuid4(), uuid4()
    entities = {
        ours: EntityFact(ours, EntityType.METHOD, "OurNet"),
        baseline: EntityFact(baseline, EntityType.MODEL, "BaseNet"),
        dataset_row: EntityFact(dataset_row, EntityType.DATASET, "Kinetics"),
    }
    with_ours, without = ExperimentFact(uuid4(), "Table 1"), ExperimentFact(uuid4(), "Table 2")
    metric = uuid4()

    def result(experiment: ExperimentFact, subject: UUID) -> ResultFact:
        return ResultFact(
            uuid4(), experiment.id, subject, metric, ReviewStatus.PROPOSED, (_link(),)
        )

    facts = _facts(
        entities=entities,
        introduced={ours: uuid4()},
        experiments=[with_ours, without],
        results=[
            result(with_ours, ours),
            result(with_ours, baseline),
            result(with_ours, dataset_row),
            result(without, baseline),
        ],
    )
    compared = [d for d in derive(facts) if d.predicate is Predicate.COMPARES_AGAINST]
    assert [(d.subject_id, d.object_id) for d in compared] == [(with_ours.id, baseline)]
    assert compared[0].qualifiers == {"compared_with": [str(ours)]}


def test_a_dataset_condition_naming_one_dataset_is_an_inference() -> None:
    kinetics, ucf, ucf_again = uuid4(), uuid4(), uuid4()
    mention = uuid4()
    entities = {
        kinetics: EntityFact(kinetics, EntityType.DATASET, "Kinetics-600", ("K600",)),
        ucf: EntityFact(ucf, EntityType.DATASET, "UCF-101"),
        ucf_again: EntityFact(ucf_again, EntityType.BENCHMARK, "UCF 101"),
    }
    by_alias = ExperimentFact(uuid4(), "Table 1", uuid4(), "k600")
    ambiguous = ExperimentFact(uuid4(), "Table 2", uuid4(), "UCF101")
    no_condition = ExperimentFact(uuid4(), "Table 3", None, "Kinetics-600")
    facts = _facts(
        entities=entities,
        mentions={kinetics: (mention,)},
        experiments=[by_alias, ambiguous, no_condition],
    )

    uses = [d for d in derive(facts) if d.predicate is Predicate.USES_DATASET]
    assert [(d.subject_id, d.object_id) for d in uses] == [(by_alias.id, kinetics)]
    draft = uses[0]
    assert draft.basis is RelationshipBasis.INFERENCE
    assert draft.inference_rule
    assert draft.inference_rule.startswith(f"{RULES_VERSION}/uses_dataset")
    assert draft.inference_inputs is not None
    assert draft.inference_inputs["condition_value"] == "k600"
    assert [(e.span_id, e.role) for e in draft.evidence] == [(mention, EvidenceRole.CONTEXT)]


def test_introduced_entities_map_to_their_predicates() -> None:
    method, dataset, metric, task = uuid4(), uuid4(), uuid4(), uuid4()
    entities = {
        method: EntityFact(method, EntityType.METHOD, "OurNet"),
        dataset: EntityFact(dataset, EntityType.DATASET, "OurSet"),
        metric: EntityFact(metric, EntityType.METRIC, "OurScore"),
        task: EntityFact(task, EntityType.TASK, "Our task"),
    }
    facts = _facts(
        entities=entities,
        introduced={method: uuid4(), dataset: uuid4(), metric: uuid4(), task: uuid4()},
    )
    introduced = {d.object_id: d.predicate for d in derive(facts) if d.rule == "introduces"}
    assert introduced == {
        method: Predicate.PROPOSES,
        dataset: Predicate.INTRODUCES_DATASET,
        metric: Predicate.INTRODUCES_METRIC,
    }
    assert all(
        d.subject_type is RefType.PAPER and d.subject_id == facts.paper_id for d in derive(facts)
    )


def test_an_author_on_the_title_page_is_evidence_and_one_only_in_metadata_an_inference() -> None:
    seen, listed = (
        AuthorFact(uuid4(), uuid4(), "Ada Lovelace", uuid4()),
        AuthorFact(uuid4(), uuid4(), "Alan Turing", None),
    )
    drafts = [d for d in derive(_facts(authors=[seen, listed])) if d.rule == "authored_by"]

    assert [d.basis for d in drafts] == [RelationshipBasis.EVIDENCE, RelationshipBasis.INFERENCE]
    assert drafts[0].evidence[0].span_id == seen.span_id
    assert drafts[1].evidence == ()
    assert drafts[1].inference_inputs == {
        "paper_author_id": str(listed.paper_author_id),
        "name": "Alan Turing",
    }


# -------------------------------------------------------------------------- linking
def test_names_are_found_as_whole_words_and_the_longest_wins() -> None:
    kinetics, kinetics600, model, short = uuid4(), uuid4(), uuid4(), uuid4()
    anchors = find_names(
        "Which methods report FVD on Kinetics-600 with a model?",
        {
            kinetics: ["Kinetics"],
            kinetics600: ["Kinetics-600", "K600"],
            model: ["Model"],
            short: ["On"],
        },
        "entity",
    )
    assert [(a.canonical_id, a.name) for a in anchors] == [(kinetics600, "Kinetics-600")]


def test_a_citation_cue_before_or_after_the_name_sets_the_direction() -> None:
    anchor = find_names("Which papers build on WorldSim?", {uuid4(): ["WorldSim"]}, "paper")[0]
    assert citation_direction("Which papers build on WorldSim?", anchor) is CitationDirection.CITING

    question = "Which works does WorldSim build on?"
    anchor = find_names(question, {uuid4(): ["WorldSim"]}, "paper")[0]
    assert citation_direction(question, anchor) is CitationDirection.CITED

    plain = Anchor("paper", uuid4(), "WorldSim", 0)
    assert citation_direction("What does WorldSim report?", plain) is None


# --------------------------------------------------------------- identifiers and merges
def test_merges_are_followed_to_the_end_of_the_chain_and_cycles_stop() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    assert final_entity(a, {a: b, b: c}) == c
    assert final_entity(c, {a: b}) == c
    assert final_entity(a, {a: b, b: a}) in {a, b}


def test_node_and_edge_ids_depend_only_on_what_they_stand_for() -> None:
    version, other, canonical = uuid4(), uuid4(), uuid4()
    assert node_id(version, RefType.PAPER, canonical) == node_id(version, RefType.PAPER, canonical)
    assert node_id(version, RefType.PAPER, canonical) != node_id(other, RefType.PAPER, canonical)
    assert node_id(version, RefType.PAPER, canonical) != node_id(version, RefType.ENTITY, canonical)
    source, target, record = uuid4(), uuid4(), uuid4()
    assert edge_id(version, Predicate.CITES, source, target, record) != edge_id(
        version, Predicate.CITES, target, source, record
    )
    assert graph_predicate("CITES") is Predicate.CITES
    assert graph_predicate("HAS_VERSION") is StructuralPredicate.HAS_VERSION


def _graph(
    version: UUID, paper: UUID, entity: UUID, label: str
) -> tuple[list[GraphNode], list[GraphEdge]]:
    tenant, workspace = UUID(int=1), UUID(int=2)
    nodes = [
        GraphNode(node_id(version, RefType.PAPER, paper), tenant, workspace, version,
                  RefType.PAPER, paper, label, paper),
        GraphNode(node_id(version, RefType.ENTITY, entity), tenant, workspace, version,
                  RefType.ENTITY, entity, "OurNet", None, {"entity_type": "method"}),
    ]  # fmt: skip
    relationship = UUID(int=3)
    edges = [
        GraphEdge(
            edge_id(version, Predicate.PROPOSES, nodes[0].id, nodes[1].id, relationship),
            tenant, workspace, version, nodes[0].id, nodes[1].id, Predicate.PROPOSES,
            relationship, None, None, None, RelationshipBasis.EVIDENCE, ReviewStatus.PROPOSED,
            paper, {"evidence_span_ids": [str(UUID(int=4))]},
        )
    ]  # fmt: skip
    return nodes, edges


def test_the_fingerprint_ignores_the_version_and_sees_the_content() -> None:
    paper, entity = uuid4(), uuid4()
    first = _graph(uuid4(), paper, entity, "WorldSim")
    second = _graph(uuid4(), paper, entity, "WorldSim")
    changed = _graph(uuid4(), paper, entity, "WorldSim 2")

    assert fingerprint(*first) == fingerprint(*second)
    assert fingerprint(*first) != fingerprint(*changed)
    assert fingerprint(first[0], []) != fingerprint(*first)
    nodes, edges = first
    assert nodes[1].entity_type is EntityType.METHOD
    assert edges[0].canonical_source == UUID(int=3)
    assert edges[0].evidence_span_ids == (UUID(int=4),)
    assert not edges[0].is_structural


@pytest.mark.parametrize(
    "bounds",
    [{"depth": 0}, {"depth": 4}, {"max_nodes": 0}, {"max_nodes": 501}, {"max_edges": 2001}],
)
def test_traversal_limits_are_bounded(bounds: dict[str, int]) -> None:
    with pytest.raises(InvalidInputError):
        TraversalLimits(**bounds)


def test_a_filter_scopes_papers_predicates_and_statuses() -> None:
    paper, other_paper = uuid4(), uuid4()
    nodes, edges = _graph(uuid4(), paper, uuid4(), "WorldSim")
    edge = edges[0]
    structural = GraphEdge(
        uuid4(), edge.tenant_id, edge.workspace_id, edge.projection_version_id,
        edge.source_node_id, edge.target_node_id, StructuralPredicate.MENTIONS,
        None, None, GraphRecordType.ENTITY_MENTION, uuid4(), None, None, paper,
    )  # fmt: skip

    everything = GraphFilter()
    assert everything.allows_node(nodes[0])
    assert everything.allows_edge(edge)

    elsewhere = GraphFilter(paper_ids=frozenset({other_paper}))
    assert not elsewhere.allows_node(nodes[0])
    assert elsewhere.allows_node(nodes[1])  # an entity belongs to no paper
    assert not elsewhere.allows_edge(edge)

    assert not GraphFilter(predicates=frozenset({"CITES"})).allows_edge(edge)
    accepted = GraphFilter(review_statuses=frozenset({ReviewStatus.HUMAN_VERIFIED}))
    assert not accepted.allows_edge(edge)
    assert accepted.allows_edge(structural)  # a structural edge has no status to filter on


def test_a_review_records_the_decision_and_the_transition() -> None:
    relationship = Relationship(
        id=uuid4(), tenant_id=uuid4(), workspace_id=uuid4(),
        subject_type=RefType.PAPER, subject_id=uuid4(), predicate=Predicate.PROPOSES,
        object_type=RefType.ENTITY, object_id=uuid4(), qualifiers={},
        basis=RelationshipBasis.EVIDENCE, inference_rule=None, inference_inputs=None,
        reviewer_id=None, extraction_run_id=None, origin=Origin.EXTRACTED,
        review_status=ReviewStatus.PROPOSED, superseded_by_id=None, paper_version_id=None,
        derivation="relations-1/introduces", created_at=NOW, created_by=None,
    )  # fmt: skip
    reviewer = uuid4()
    review = HumanReview.of_transition(
        relationship, reviewer, ReviewStatus.PROPOSED, ReviewStatus.REJECTED, "wrong paper", NOW
    )
    assert review.decision is ReviewDecision.REJECTED
    assert review.rationale == "proposed -> rejected: wrong paper"
    assert (review.object_id, review.reviewer_id) == (relationship.id, reviewer)


def _entity(entity_type: EntityType, name: str) -> Entity:
    return Entity(
        uuid4(), UUID(int=1), UUID(int=2), entity_type, name, None, EntityStatus.ACTIVE, None,
        NOW, None,
    )  # fmt: skip


def test_merge_candidates_share_a_name_an_alias_or_an_acronym() -> None:
    diffusion = _entity(EntityType.METHOD, "Video Diffusion")
    diffusion_again = _entity(EntityType.METHOD, "video-diffusion")
    fvd = _entity(EntityType.METRIC, "Frechet Video Distance")
    fvd_short = _entity(EntityType.METRIC, "FVD")
    worldsim = _entity(EntityType.MODEL, "WorldSim")
    world_simulator = _entity(EntityType.MODEL, "World Simulator")
    dataset_named_alike = _entity(EntityType.DATASET, "Video Diffusion")

    candidates = find_merge_candidates(
        [
            (diffusion, []),
            (diffusion_again, []),
            (fvd, []),
            (fvd_short, []),
            (worldsim, ["World-Sim"]),
            (world_simulator, ["WorldSim"]),
            (dataset_named_alike, []),
        ]
    )
    pairs = {
        (frozenset({c.entity.canonical_name, c.other.canonical_name}), c.reason.split(":")[0])
        for c in candidates
    }
    assert pairs == {
        (frozenset({"Video Diffusion", "video-diffusion"}), "same_name"),
        (frozenset({"Frechet Video Distance", "FVD"}), "acronym"),
        (frozenset({"WorldSim", "World Simulator"}), "shared_alias"),
    }


# --------------------------------------------------------------------------- worker
def test_fan_out_delivers_to_every_handler_and_reports_the_first_failure() -> None:
    delivered: list[str] = []

    def failing(_: OutboxMessage) -> None:
        delivered.append("failing")
        raise RuntimeError("index down")

    def working(_: OutboxMessage) -> None:
        delivered.append("working")

    with pytest.raises(RuntimeError, match="index down"):
        fan_out(failing, working)(cast(OutboxMessage, SimpleNamespace(id=uuid4())))
    assert delivered == ["failing", "working"]
