"""The parser, the quote locator, the verification plan and the rule-based extractor, run on
a generated paper whose content is known exactly."""

import pytest

from app.domain.documents.locate import QuoteLocator, check_geometry, check_text_locator
from app.domain.documents.parsed import ParsedDocument
from app.domain.extraction.schema import (
    ExtractedClaim,
    ExtractedResult,
    PaperExtraction,
    Quote,
    TableReference,
)
from app.domain.extraction.verification import Verifier, name_key
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass, SectionKind
from app.infrastructure.extraction.builtin import (
    BuiltinExtractor,
    _metric_in_header,
    experiment_name,
)
from app.infrastructure.parsing.pdf import ParserLimits, PdfLayoutParser
from tests.support.pdf import PdfBuilder, citing_papers, sample_paper


@pytest.fixture(scope="module")
def document() -> ParsedDocument:
    return PdfLayoutParser().parse(sample_paper())


# ---------------------------------------------------------------------------- parser
def test_sections_are_found_in_reading_order(document: ParsedDocument) -> None:
    headings = [(s.heading, s.kind) for s in document.sections if s.heading]
    assert headings == [
        ("Abstract", SectionKind.ABSTRACT),
        ("Introduction", SectionKind.INTRODUCTION),
        ("Method", SectionKind.METHOD),
        ("Experiments", SectionKind.EXPERIMENTS),
        ("Limitations", SectionKind.LIMITATIONS),
        ("Conclusion", SectionKind.CONCLUSION),
        ("References", SectionKind.REFERENCES),
    ]
    assert document.page_count == 2
    assert document.metadata.title == "WorldSim: Latent Video World Models"


def test_a_ruled_table_keeps_its_rows_columns_and_headers(document: ParsedDocument) -> None:
    [table] = document.tables
    assert table.label == "Table 1"
    assert table.page == 1
    cell = table.cell(2, 1)
    assert cell is not None
    assert cell.text == "94.1"
    # The column header, then the row's label.
    assert list(table.header_path(cell)) == ["FVD", "WorldSim"]
    assert [c.text for c in table.cells if c.is_header] == ["Method", "FVD", "PSNR"]


def test_parse_output_round_trips_byte_for_byte(document: ParsedDocument) -> None:
    encoded = document.encode()
    assert ParsedDocument.decode(encoded) == document
    # Deterministic: the same document always gives the same bytes (and so the same hash).
    assert ParsedDocument.decode(encoded).encode() == encoded


def test_parsing_is_deterministic() -> None:
    data = sample_paper()
    assert PdfLayoutParser().parse(data).encode() == PdfLayoutParser().parse(data).encode()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"hello world", "not a PDF"),
        (b"%PDF-1.7\n garbage that is not a document", "malformed"),
    ],
)
def test_bad_files_are_invalid_input(data: bytes, message: str) -> None:
    with pytest.raises(IngestionFailure, match=message) as raised:
        PdfLayoutParser().parse(data)
    assert raised.value.failure_class is FailureClass.INVALID_INPUT


def test_page_limit_is_enforced() -> None:
    with pytest.raises(IngestionFailure, match="pages") as raised:
        PdfLayoutParser(ParserLimits(max_pages=1)).parse(sample_paper())
    assert raised.value.failure_class is FailureClass.INVALID_INPUT


def test_a_pdf_without_text_is_refused() -> None:
    builder = PdfBuilder()
    builder.page().rule(72, 400, 100)
    with pytest.raises(IngestionFailure, match="text") as raised:
        PdfLayoutParser().parse(builder.build())
    assert raised.value.failure_class is FailureClass.INVALID_INPUT


def test_the_parser_identity_changes_with_its_settings() -> None:
    assert PdfLayoutParser().config_hash != PdfLayoutParser(ParserLimits(max_pages=5)).config_hash
    assert PdfLayoutParser().version.startswith("1.1+pdfminer.six-")


# ----------------------------------------------------------------------- locating
def test_a_quote_is_located_with_its_page_offsets_and_boxes(document: ParsedDocument) -> None:
    match = QuoteLocator(document).locate("WorldSim reaches an FVD of 94.1 on Kinetics-600.")
    assert match is not None
    assert match.page_start == match.page_end == 1
    assert document.text[match.char_start : match.char_end] == match.exact_text
    assert match.bounding_boxes
    assert check_geometry(document, tuple(match.bounding_boxes), 1, 1).passed


def test_typography_and_line_breaks_do_not_prevent_a_match(document: ParsedDocument) -> None:
    # Curly quotes, a different dash and an extra space: still the same text after §6.1.
    match = QuoteLocator(document).locate("WorldSim  reaches an FVD of 94.1 on Kinetics–600.")
    assert match is not None


def test_text_that_is_not_in_the_paper_is_not_located(document: ParsedDocument) -> None:
    assert QuoteLocator(document).locate("WorldSim reaches an FVD of 49.1 on UCF-101.") is None


def test_the_locator_rule_detects_a_changed_text(document: ParsedDocument) -> None:
    match = QuoteLocator(document).locate("PSNR improves from 24.1 to 26.3")
    assert match is not None
    ok = check_text_locator(
        document, char_start=match.char_start, char_end=match.char_end,
        page_start=1, page_end=1, normalized_text="PSNR improves from 24.1 to 26.3",
    )  # fmt: skip
    assert ok.passed
    wrong = check_text_locator(
        document, char_start=match.char_start, char_end=match.char_end,
        page_start=1, page_end=1, normalized_text="PSNR improves from 24.1 to 29.9",
    )  # fmt: skip
    assert not wrong.passed
    assert wrong.reason == "text_mismatch"


# --------------------------------------------------------------------- extraction
def test_the_rule_based_extractor_proposes_located_items(document: ParsedDocument) -> None:
    outcome = BuiltinExtractor().extract(document, token_budget=1)
    extraction = outcome.extraction
    claims = {claim.claim_type for claim in extraction.claims}
    assert {"empirical_finding", "contribution", "limitation"} <= claims
    assert {(e.name, e.entity_type) for e in extraction.entities} >= {
        ("WorldSim", "method"), ("FVD", "metric"), ("Kinetics-600", "dataset"),
    }  # fmt: skip
    ours = [r for r in extraction.results if r.method == "WorldSim"]
    assert {(r.metric, r.value_text, r.value_origin) for r in ours} == {
        ("FVD", "94.1", "own_measurement"), ("PSNR", "26.3", "own_measurement"),
    }  # fmt: skip
    # The baseline row could be copied from another paper: its origin is not assumed.
    assert all(r.value_origin == "unclear" for r in extraction.results if r.method == "Baseline")
    assert outcome.cost_estimate_usd is None

    plan = Verifier(document).plan(extraction)
    assert plan.located_share == 1.0


def test_a_cue_broken_across_two_lines_is_still_read() -> None:
    """In "We / propose TerraNav" the line break falls inside the cue; the quotation keeps it."""
    document = PdfLayoutParser().parse(citing_papers()["terranav"])
    proposing = next(
        sentence for sentence in document.text.split(". ") if "propose TerraNav" in sentence
    )
    assert "We\npropose" in proposing

    extraction = BuiltinExtractor().extract(document, token_budget=1).extraction

    terranav = next(e for e in extraction.entities if e.name == "TerraNav")
    assert (terranav.entity_type, terranav.introduced_by_paper) == ("method", True)
    assert terranav.quote is not None
    assert "We\npropose TerraNav" in terranav.quote.text
    assert "contribution" in {claim.claim_type for claim in extraction.claims}
    assert Verifier(document).plan(extraction).located_share == 1.0


def test_the_extractor_identity_is_stable() -> None:
    assert BuiltinExtractor().identity.config_hash == BuiltinExtractor().identity.config_hash


def test_verification_rejects_a_wrong_number_and_a_made_up_quote(
    document: ParsedDocument,
) -> None:
    extraction = PaperExtraction(
        title=None,
        research_questions=[],
        claims=[
            ExtractedClaim(
                claim_type="empirical_finding",
                proposition="WorldSim reaches an FVD of 49.1 on Kinetics-600.",
                epistemic_status="measured",
                quotes=[Quote(text="WorldSim reaches an FVD of 94.1 on Kinetics-600.", page=1)],
            ),
            ExtractedClaim(
                claim_type="empirical_finding",
                proposition="WorldSim runs in real time.",
                epistemic_status="measured",
                quotes=[Quote(text="WorldSim runs at 30 frames per second on one GPU.", page=1)],
            ),
        ],
        entities=[],
        results=[
            ExtractedResult(
                experiment="Kinetics-600 prediction",
                metric="FVD",
                value_text="94.1",
                direction="lower_is_better",
                value_origin="own_measurement",
                method="WorldSim",
                table=TableReference(
                    table_label="Table 1", row_label="WorldSim", column_label="FVD"
                ),
            )
        ],
    )
    plan = Verifier(document).plan(extraction)
    wrong_number = plan.item("claim", 0)
    assert wrong_number is not None
    [check] = wrong_number.checks
    assert check.evidence.match is not None  # V1: the quote is there ...
    assert not check.numeric.passed  # ... V2: but 49.1 is not what it says
    made_up = plan.item("claim", 1)
    assert made_up is not None
    assert not made_up.checks
    assert made_up.unlocated
    cell = plan.item("result", 0)
    assert cell is not None
    [cell_check] = cell.checks
    assert cell_check.evidence.cell is not None
    assert (cell_check.evidence.cell.row, cell_check.evidence.cell.column) == (2, 1)
    assert cell_check.passed


def test_entity_names_compare_by_letters_and_digits() -> None:
    assert name_key("Kinetics-600") == name_key("kinetics 600") == "kinetics600"


@pytest.mark.parametrize(
    ("header", "metric"),
    [("FVD (↓)", "FVD"), ("PSNR↑", "PSNR"), ("Δ𝑡PSNR(↑)", None), ("Memory", None)],
)
def test_a_metric_column_is_recognised_only_by_its_own_name(
    header: str, metric: str | None
) -> None:
    term = _metric_in_header(header)
    assert (term.name if term else None) == metric


@pytest.mark.parametrize(
    ("caption", "name"),
    [
        ("Table 1: Video prediction on BAIR.", "Table 1: Video prediction on BAIR."),
        ("Video prediction on BAIR.", "Table 1: Video prediction on BAIR."),
        ("TABLE 1. Video prediction", "Table 1: Video prediction"),
        ("Table 1:", "Table 1"),
        ("", "Table 1"),
        (
            "Table 1: The empirical comparison between FitVid (with 302M parameters), GHVAE [12] "
            "and SVG",
            "Table 1: The empirical comparison between FitVid (with 302M parameters), GHVAE [12] "
            "and\u2026",
        ),
    ],
)
def test_an_experiment_is_named_by_its_table_once(caption: str, name: str) -> None:
    assert experiment_name("Table 1", caption) == name
