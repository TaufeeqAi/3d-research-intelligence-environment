from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from app.domain.common.errors import InvalidInputError
from app.domain.common.text import content_hash
from app.domain.library.models import BoundingBox, CellRef, EvidenceSpan, ParseRun
from app.domain.vocabulary import ParseStatus, SpanKind

NOW = datetime(2026, 12, 8, tzinfo=UTC)


def parse_run(status: ParseStatus = ParseStatus.SUCCEEDED) -> ParseRun:
    return ParseRun(
        id=uuid4(),
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        paper_version_id=uuid4(),
        asset_id=uuid4(),
        parser_name="manual",
        parser_version="1",
        parser_config_hash=None,
        output_storage_key=None,
        output_hash=None,
        status=status,
        page_coordinate_system="pdf_points_origin_top_left",
        created_at=NOW,
        created_by=None,
    )


def text_span(**overrides: Any) -> EvidenceSpan:
    arguments: dict[str, Any] = {
        "parse_run": parse_run(),
        "span_kind": SpanKind.TEXT,
        "page_start": 6,
        "page_end": 6,
        "exact_text": "we predict 28 frames given 2 context\nframes at 64×64",
        "char_start": 120,
        "char_end": 172,
        "created_at": NOW,
        "created_by": None,
    }
    arguments.update(overrides)
    return EvidenceSpan.create(**arguments)


def test_a_span_is_anchored_to_the_parse_run_it_came_from() -> None:
    run = parse_run()
    span = text_span(parse_run=run)

    assert (span.tenant_id, span.workspace_id) == (run.tenant_id, run.workspace_id)
    assert (span.paper_version_id, span.asset_id, span.parse_run_id) == (
        run.paper_version_id,
        run.asset_id,
        run.id,
    )


def test_exact_text_is_kept_and_the_comparison_text_is_computed() -> None:
    span = text_span()

    assert span.exact_text == "we predict 28 frames given 2 context\nframes at 64×64"
    assert span.normalized_text == "we predict 28 frames given 2 context frames at 64×64"
    assert span.content_hash == content_hash(span.normalized_text)


def test_a_table_cell_span_references_exactly_one_cell() -> None:
    span = text_span(
        span_kind=SpanKind.TABLE_CELL,
        exact_text="87.5",
        char_start=None,
        char_end=None,
        table_id=uuid4(),
        cell_refs=[CellRef(4, 2)],
        bounding_boxes=[BoundingBox(6, 100.0, 200.0, 130.0, 212.0)],
    )
    assert span.cell_refs == (CellRef(4, 2),)

    with pytest.raises(InvalidInputError, match="exactly one cell"):
        text_span(
            span_kind=SpanKind.TABLE_CELL,
            char_start=None,
            char_end=None,
            table_id=uuid4(),
            cell_refs=[CellRef(4, 2), CellRef(4, 3)],
        )


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"page_start": 0}, "1-based"),
        ({"page_start": 7, "page_end": 6}, "page_end"),
        ({"page_count": 5}, "beyond"),
        ({"char_end": None}, "together"),
        ({"char_start": 200, "char_end": 100}, "offsets"),
        ({"char_start": None, "char_end": None}, "character offsets"),
        ({"span_kind": SpanKind.TABLE_REGION, "char_start": None, "char_end": None}, "table"),
        ({"exact_text": " \n\t "}, "visible"),
        ({"bounding_boxes": [BoundingBox(9, 0, 0, 10, 10)]}, "page of the span"),
        ({"bounding_boxes": [BoundingBox(6, 10, 0, 5, 10)]}, "x0 < x1"),
        ({"parse_run": parse_run(ParseStatus.FAILED)}, "failed parse run"),
    ],
)
def test_locators_that_cannot_resolve_are_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(InvalidInputError, match=message):
        text_span(**overrides)
