"""Deterministic verification of extracted items: layers V1 and V2 of the evidence policy.

For each proposed item this module finds where its quotations are in the parsed document (V1),
and checks that every number it states is printed in that evidence (V2). It never calls a model
and never trusts the extractor's locations: page numbers from the extractor are only hints for
choosing between identical passages.

The result is a plan. The pipeline turns located evidence into immutable spans, asks the
independent support check (V3) where one is configured, and persists items with the outcome.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from app.domain.common.numbers import NumericCheck, check_numbers
from app.domain.common.text import normalize_text
from app.domain.documents.locate import QuoteLocator, TextMatch, with_page_notes
from app.domain.documents.parsed import ParsedCell, ParsedDocument, ParsedTable
from app.domain.extraction.schema import (
    ExtractedClaim,
    ExtractedQuestion,
    ExtractedResult,
    PaperExtraction,
    Quote,
)
from app.domain.vocabulary import SpanKind

ItemKind = Literal["research_question", "claim", "result", "entity"]

# Below this share of located quotations the extraction is probably not about this document
# (a wrong file, a failed parse, or an extractor that paraphrased). A person decides.
MIN_LOCATED_SHARE = 0.5


def name_key(value: str) -> str:
    """A comparison key for names: case and punctuation do not distinguish two names."""
    return re.sub(r"[^0-9a-z]", "", normalize_text(value).lower())


@dataclass(frozen=True, slots=True)
class LocatedEvidence:
    """One place in the document that an item cites, found by code."""

    span_kind: SpanKind
    text: str
    page_start: int
    page_end: int
    match: TextMatch | None = None
    table_ordinal: int | None = None
    cell: ParsedCell | None = None
    rules: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        """Identifies the location, so two items citing the same text share one span."""
        if self.match is not None:
            return f"text:{self.match.char_start}:{self.match.char_end}"
        assert self.cell is not None  # noqa: S101 - a located piece is text or a cell
        return f"cell:{self.table_ordinal}:{self.cell.row}:{self.cell.column}"


@dataclass(slots=True)
class EvidenceCheck:
    evidence: LocatedEvidence
    numeric: NumericCheck

    @property
    def passed(self) -> bool:
        """V1 passed by construction (it was located); V2 passed or did not apply."""
        return self.numeric.passed

    def details(self) -> dict[str, object]:
        return {
            "V1": {"outcome": "passed", "rules": list(self.evidence.rules)},
            "V2": self.numeric.as_json(),
        }


@dataclass(slots=True)
class PlannedItem:
    kind: ItemKind
    index: int
    statement: str
    checks: list[EvidenceCheck] = field(default_factory=list)
    unlocated: list[dict[str, object]] = field(default_factory=list)

    @property
    def located(self) -> bool:
        return bool(self.checks)

    @property
    def deterministic_pass(self) -> bool:
        return any(check.passed for check in self.checks)


@dataclass(slots=True)
class VerificationPlan:
    items: list[PlannedItem]

    def of(self, kind: ItemKind) -> list[PlannedItem]:
        return [item for item in self.items if item.kind == kind]

    def item(self, kind: ItemKind, index: int) -> PlannedItem:
        return next(i for i in self.items if i.kind == kind and i.index == index)

    @property
    def located_share(self) -> float:
        cited = [item for item in self.items if item.kind != "entity"]
        if not cited:
            return 1.0
        return sum(1 for item in cited if item.located) / len(cited)

    def summary(self) -> dict[str, object]:
        by_kind: dict[str, dict[str, int]] = {}
        for item in self.items:
            counts = by_kind.setdefault(item.kind, {"proposed": 0, "located": 0, "numeric_ok": 0})
            counts["proposed"] += 1
            counts["located"] += int(item.located)
            counts["numeric_ok"] += int(item.deterministic_pass)
        return {"located_share": round(self.located_share, 4), "items": by_kind}


def result_statement(result: ExtractedResult) -> str:
    """A sentence a reader or a verifier can check a result against."""
    subject = result.method or "The evaluated system"
    value = f"{result.value_text}{' ' + result.unit if result.unit else ''}"
    where = f" on {result.dataset}" if result.dataset else ""
    split = f" ({result.split} split)" if result.split else ""
    return f"{subject} obtains {result.metric} = {value}{where}{split}."


class Verifier:
    """Runs V1 and V2 over one extraction against one parsed document."""

    def __init__(self, document: ParsedDocument) -> None:
        self._document = document
        self._locator = QuoteLocator(document)

    def plan(self, extraction: PaperExtraction) -> VerificationPlan:
        items: list[PlannedItem] = []
        for index, question in enumerate(extraction.research_questions):
            items.append(self._quoted("research_question", index, question))
        for index, claim in enumerate(extraction.claims):
            items.append(self._quoted("claim", index, claim))
        for index, result in enumerate(extraction.results):
            items.append(self._result(index, result))
        for index, entity in enumerate(extraction.entities):
            item = PlannedItem("entity", index, entity.name)
            quotes = [entity.quote] if entity.quote else []
            self._attach(item, quotes, check_numeric=False)
            if not item.located:
                # The name itself, where it first appears, is evidence that the paper mentions it.
                match = self._locator.locate(entity.name, min_length=3)
                if match is not None:
                    item.checks.append(self._text_check(match, entity.name, numeric=False))
            items.append(item)
        return VerificationPlan(items)

    # ------------------------------------------------------------------ text items
    def _quoted(
        self, kind: ItemKind, index: int, item: ExtractedQuestion | ExtractedClaim
    ) -> PlannedItem:
        statement = item.text if isinstance(item, ExtractedQuestion) else item.proposition
        planned = PlannedItem(kind, index, statement)
        self._attach(planned, item.quotes, check_numeric=kind == "claim")
        return planned

    def _attach(self, item: PlannedItem, quotes: Iterable[Quote], *, check_numeric: bool) -> None:
        seen: set[str] = set()
        for quote in quotes:
            match = self._locator.locate(quote.text, page_hint=quote.page)
            if match is None:
                item.unlocated.append({"quote": quote.text[:300], "reason": "not_found"})
                continue
            check = self._text_check(match, item.statement, numeric=check_numeric)
            if check.evidence.key not in seen:
                seen.add(check.evidence.key)
                item.checks.append(check)

    def _text_check(self, match: TextMatch, statement: str, *, numeric: bool) -> EvidenceCheck:
        evidence = LocatedEvidence(
            span_kind=SpanKind.TEXT,
            text=match.exact_text,
            page_start=match.page_start,
            page_end=match.page_end,
            match=match,
            rules=match.rules,
        )
        numbers = (
            check_numbers(statement, match.exact_text)
            if numeric
            else NumericCheck(applicable=False, passed=True)
        )
        return EvidenceCheck(evidence, numbers)

    # --------------------------------------------------------------------- results
    def _result(self, index: int, result: ExtractedResult) -> PlannedItem:
        item = PlannedItem("result", index, result_statement(result))
        if result.table is not None:
            located = self._table_cell(result)
            if located is None:
                item.unlocated.append(
                    {"table": result.table.table_label, "row": result.table.row_label,
                     "column": result.table.column_label, "reason": "cell_not_found"}
                )  # fmt: skip
            else:
                table, cell, rule = located
                evidence = LocatedEvidence(
                    span_kind=SpanKind.TABLE_CELL,
                    text=cell.text,
                    page_start=table.page,
                    page_end=table.page,
                    table_ordinal=table.ordinal,
                    cell=cell,
                    rules=with_page_notes(self._document, table.page, (rule,)),
                )
                item.checks.append(
                    EvidenceCheck(evidence, check_numbers(result.value_text, cell.text))
                )
        if result.quote is not None:
            match = self._locator.locate(result.quote.text, page_hint=result.quote.page)
            if match is None:
                item.unlocated.append({"quote": result.quote.text[:300], "reason": "not_found"})
            else:
                evidence = LocatedEvidence(
                    span_kind=SpanKind.TEXT,
                    text=match.exact_text,
                    page_start=match.page_start,
                    page_end=match.page_end,
                    match=match,
                    rules=match.rules,
                )
                item.checks.append(
                    EvidenceCheck(evidence, check_numbers(result.value_text, match.exact_text))
                )
        return item

    def _table_cell(self, result: ExtractedResult) -> tuple[ParsedTable, ParsedCell, str] | None:
        assert result.table is not None  # noqa: S101
        table = self._find_table(result.table.table_label)
        if table is None:
            return None
        row_key = name_key(result.table.row_label)
        column_key = name_key(result.table.column_label)
        rows = {
            c.row for c in table.cells if c.column == 0 and not c.is_header
            and name_key(c.text) == row_key
        }  # fmt: skip
        columns = {
            column
            for c in table.cells
            if c.is_header and column_key and column_key in name_key(c.text)
            for column in range(c.column, c.column + c.col_span)
        }
        for row in sorted(rows):
            for column in sorted(columns):
                cell = table.cell(row, column)
                if cell is not None and check_numbers(result.value_text, cell.text).passed:
                    return table, cell, "row_and_column_labels"
        # The labels did not single out a cell. Accept a cell only if it is the one cell in the
        # row whose number matches; otherwise the attribution is a guess and is not made.
        for row in sorted(rows):
            candidates = [
                c for c in table.cells
                if c.row == row and c.column > 0 and not c.is_header
                and check_numbers(result.value_text, c.text).passed
            ]  # fmt: skip
            if len(candidates) == 1:
                return table, candidates[0], "row_label_and_value"
        return None

    def _find_table(self, label: str) -> ParsedTable | None:
        wanted = _label_number(label)
        if wanted is None:
            return None
        return next(
            (t for t in self._document.tables if t.label and _label_number(t.label) == wanted),
            None,
        )


_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50}


def _label_number(label: str) -> str | None:
    """'Table 2', 'Tab. 2' and 'TABLE II' all name table 2."""
    match = re.search(r"([0-9]+|[IVXL]+)\s*[:.]?\s*$", label.strip()) or re.search(
        r"(?:table|tab\.?)\s*([0-9]+|[IVXL]+)", label, re.IGNORECASE
    )
    if match is None:
        return None
    token = match.group(1)
    if token.isdigit():
        return token
    total = 0
    for current, following in zip(token, [*token[1:], ""], strict=True):
        value = _ROMAN[current]
        total += -value if following and _ROMAN[following] > value else value
    return str(total)
