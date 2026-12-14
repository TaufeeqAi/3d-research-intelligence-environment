"""A rule-based extractor that needs no model.

It is the baseline the platform always has: offline, deterministic, free, and good enough to
exercise every later stage (verification, persistence, review) on real papers. It quotes whole
sentences from the parsed text, so its quotations always resolve. What it cannot do is judge:
its propositions are the sentences themselves, its claim types come from cue phrases, and it
attributes results only from table structure. Its items therefore stay ``proposed`` until a
person or the model-based support check (V3) accepts them.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from app.domain.common.text import normalize_text
from app.domain.documents.parsed import ParsedDocument, ParsedSection, ParsedTable
from app.domain.extraction.contracts import ExtractionOutcome, ExtractorIdentity
from app.domain.extraction.schema import (
    ClaimKind,
    EntityKind,
    EntityMention,
    ExtractedClaim,
    ExtractedCondition,
    ExtractedEntity,
    ExtractedQuestion,
    ExtractedResult,
    PaperExtraction,
    Quote,
    TableReference,
)
from app.domain.vocabulary import SectionKind
from app.infrastructure.extraction.lexicon import BY_NAME, TERMS, Term
from app.infrastructure.parsing.pdf import is_numeric

PROMPT = """Rule set builtin-rules/1.1:
research questions: sentences with an explicit question or aim cue in the abstract or introduction
contribution: "we propose / introduce / present / develop"
comparative_finding: "outperform / surpass / better than / improves over / state of the art"
empirical_finding: a number with a result verb in the experiments or results sections
limitation: sentences in a limitations section, or with a failure cue
future_work: "future work"
entities: the domain lexicon, and names introduced after "we propose"
results: numeric cells of tables whose headers name a known metric
"""

_SKIPPED_SECTIONS = frozenset(
    {SectionKind.REFERENCES, SectionKind.ACKNOWLEDGEMENTS, SectionKind.APPENDIX}
)
_ABBREVIATIONS = re.compile(
    r"(?:\bet al|\be\.g|\bi\.e|\bFig|\bFigs|\bEq|\bEqs|\bSec|\bvs|\bcf|\bapprox|\bresp|\bTab|"
    r"\bNo|\bal)\.$"
)
_SENTENCE_END = re.compile(r"[.!?](?=\s+[A-Z(\[\"'])")
_QUESTION = re.compile(
    r"\b(we (ask|investigate|study|explore|examine|address)\b|this (paper|work) "
    r"(asks|investigates|studies|addresses|explores)|our (goal|aim|objective) is|"
    r"research question|whether)\b",
    re.IGNORECASE,
)
_CUES: tuple[tuple[re.Pattern[str], ClaimKind], ...] = (
    (re.compile(r"\bfuture work\b", re.IGNORECASE), "future_work"),
    (re.compile(r"\b(limitation|fails? to|cannot|can not|struggles?|does not generalize)\b",
                re.IGNORECASE), "limitation"),
    (re.compile(r"\b(outperform\w*|surpass\w*|better than|improv\w+ (over|upon)|"
                r"state[- ]of[- ]the[- ]art)\b", re.IGNORECASE), "comparative_finding"),
    (re.compile(r"\bwe (propose|introduce|present|develop)\b", re.IGNORECASE), "contribution"),
)  # fmt: skip
_RESULT_VERB = re.compile(
    r"\b(achiev\w*|obtain\w*|reach\w*|reduc\w*|increas\w*|improv\w*|scor\w*)\b", re.IGNORECASE
)
_HAS_NUMBER = re.compile(r"\d")
_PARAGRAPH = re.compile(r"(?:[^\n]|\n(?!\n))+")
_HEDGES = re.compile(
    r"\b(on average|in most \w+|typically|generally|often|may|might|up to|approximately|"
    r"roughly|in some cases|largely)\b",
    re.IGNORECASE,
)
_PROPOSED_NAME = re.compile(
    r"\b[Ww]e (?:propose|introduce|present|develop)\s+(?:a\s+\w+\s+called\s+)?"
    r"([A-Z][A-Za-z0-9]*(?:[-‐][A-Za-z0-9]+)*)"
)
_COMMON_WORDS = frozenset({"A", "An", "The", "This", "Our", "We", "In", "To"})
_MAX_CLAIMS = 40
_MAX_RESULTS = 60


@dataclass(frozen=True, slots=True)
class _Sentence:
    text: str
    page: int
    section: ParsedSection | None

    @property
    def flat(self) -> str:
        """The sentence on one line, for the rules: a cue such as "we propose" may be broken
        across two lines of the PDF. Quotations keep ``text``, the exact characters."""
        return " ".join(self.text.split())


def experiment_name(label: str, caption: str, limit: int = 80) -> str:
    """A table's label and the start of its caption, e.g. "Table 1: Video prediction on BAIR".

    Captions usually begin with the label themselves ("Table 1: ..."); it is said once. A long
    caption is cut at a word, not inside one.
    """
    text = " ".join(caption.split())
    if text.casefold().startswith(label.casefold()):
        text = text[len(label) :].lstrip(" .:-\u2013\u2014")
    if not text:
        return label
    if len(text) > limit:
        head = text[:limit].rsplit(" ", 1)[0] if " " in text[:limit] else text[:limit]
        text = head.rstrip(" ,;:([{") + "\u2026"
    return f"{label}: {text}"


class BuiltinExtractor:
    """Deterministic, rule-based extraction (provider ``builtin``)."""

    @property
    def identity(self) -> ExtractorIdentity:
        return ExtractorIdentity(
            provider="builtin",
            model_name="builtin-rules",
            model_version="1.2",
            prompt_name="builtin-rules",
            prompt_version="1.2",
            prompt_template=PROMPT,
        )

    def extract(self, document: ParsedDocument, *, token_budget: int) -> ExtractionOutcome:
        sentences = list(_sentences(document))
        proposed_names = self._proposed_names(sentences)
        extraction = PaperExtraction(
            title=document.metadata.title,
            research_questions=self._questions(sentences),
            claims=self._claims(sentences),
            entities=self._entities(sentences, proposed_names),
            results=self._results(document, proposed_names),
        )
        return ExtractionOutcome(extraction=extraction, notes={"sentences": len(sentences)})

    # ---------------------------------------------------------------- questions
    @staticmethod
    def _questions(sentences: list[_Sentence]) -> list[ExtractedQuestion]:
        questions: list[ExtractedQuestion] = []
        for sentence in sentences:
            kind = sentence.section.kind if sentence.section else SectionKind.OTHER
            if kind not in {SectionKind.ABSTRACT, SectionKind.INTRODUCTION, SectionKind.OTHER}:
                continue
            if _QUESTION.search(sentence.flat) and len(questions) < 3:
                questions.append(
                    ExtractedQuestion(
                        text=normalize_text(sentence.text),
                        kind="primary" if not questions else "secondary",
                        quotes=[Quote(text=sentence.text, page=sentence.page)],
                    )
                )
        return questions

    # ------------------------------------------------------------------- claims
    def _claims(self, sentences: list[_Sentence]) -> list[ExtractedClaim]:
        claims: list[ExtractedClaim] = []
        seen: set[str] = set()
        for sentence in sentences:
            kind = self._claim_kind(sentence)
            if kind is None or sentence.text in seen:
                continue
            seen.add(sentence.text)
            measured = _HAS_NUMBER.search(sentence.flat) is not None
            claims.append(
                ExtractedClaim(
                    claim_type=kind,
                    proposition=normalize_text(sentence.text),
                    epistemic_status="author_reported"
                    if measured or kind in {"contribution", "limitation", "future_work"}
                    else "author_interpreted",
                    qualifiers=list(
                        dict.fromkeys(m.group(0) for m in _HEDGES.finditer(sentence.flat))
                    ),
                    quotes=[Quote(text=sentence.text, page=sentence.page)],
                    conditions=[
                        ExtractedCondition(
                            key="dataset",
                            value=term.name,
                            quote=Quote(text=sentence.text, page=sentence.page),
                        )
                        for term in _terms_in(sentence.flat, kinds={"dataset"})[:1]
                    ],
                    entities=[
                        EntityMention(name=t.name, entity_type=t.kind)
                        for t in _terms_in(sentence.flat)
                    ],
                )
            )
            if len(claims) >= _MAX_CLAIMS:
                break
        return claims

    @staticmethod
    def _claim_kind(sentence: _Sentence) -> ClaimKind | None:
        section = sentence.section.kind if sentence.section else SectionKind.OTHER
        if section is SectionKind.LIMITATIONS:
            return "limitation"
        for pattern, kind in _CUES:
            if pattern.search(sentence.flat):
                return kind
        if (
            section in {SectionKind.EXPERIMENTS, SectionKind.RESULTS, SectionKind.ABSTRACT}
            and _HAS_NUMBER.search(sentence.flat)
            and _RESULT_VERB.search(sentence.flat)
        ):
            return "empirical_finding"
        return None

    # ----------------------------------------------------------------- entities
    @staticmethod
    def _proposed_names(sentences: list[_Sentence]) -> dict[str, _Sentence]:
        names: dict[str, _Sentence] = {}
        for sentence in sentences:
            for match in _PROPOSED_NAME.finditer(sentence.flat):
                name = match.group(1)
                if name not in _COMMON_WORDS and len(name) > 2:
                    names.setdefault(name, sentence)
        return names

    @staticmethod
    def _entities(
        sentences: list[_Sentence], proposed: dict[str, _Sentence]
    ) -> list[ExtractedEntity]:
        entities: dict[str, ExtractedEntity] = {}
        for name, sentence in proposed.items():
            entities[name.lower()] = ExtractedEntity(
                name=name, entity_type="method", introduced_by_paper=True,
                quote=Quote(text=sentence.text, page=sentence.page),
            )  # fmt: skip
        for sentence in sentences:
            for term in _terms_in(sentence.flat):
                if term.name.lower() not in entities:
                    entities[term.name.lower()] = ExtractedEntity(
                        name=term.name, entity_type=term.kind, aliases=list(term.aliases),
                        quote=Quote(text=sentence.text, page=sentence.page),
                    )  # fmt: skip
        return list(entities.values())

    # ------------------------------------------------------------------ results
    @staticmethod
    def _results(document: ParsedDocument, proposed: dict[str, _Sentence]) -> list[ExtractedResult]:
        results: list[ExtractedResult] = []
        for table in document.tables:
            results.extend(_table_results(table, proposed))
            if len(results) >= _MAX_RESULTS:
                return results[:_MAX_RESULTS]
        return results


def _table_results(table: ParsedTable, proposed: dict[str, _Sentence]) -> Iterator[ExtractedResult]:
    if not table.label or table.header_rows == 0:
        return
    caption = table.caption or ""
    datasets = _terms_in(caption, kinds={"dataset", "benchmark"})
    dataset = datasets[0].name if datasets else None
    metric_columns: dict[int, tuple[Term, str]] = {}
    for cell in table.cells:
        if not cell.is_header:
            continue
        term = _metric_in_header(cell.text)
        if term is not None:
            for column in range(cell.column, cell.column + cell.col_span):
                metric_columns[column] = (term, cell.text)
    if not metric_columns:
        return
    for cell in table.cells:
        if cell.is_header or cell.column not in metric_columns or not is_numeric(cell.text):
            continue
        label = table.cell(cell.row, 0)
        if label is None or label.column != 0 or not label.text.strip():
            continue
        term, header = metric_columns[cell.column]
        direction = term.direction
        if "↓" in header:
            direction = "lower_is_better"
        elif "↑" in header:
            direction = "higher_is_better"
        ours = "ours" in label.text.lower() or any(
            name.lower() in label.text.lower() for name in proposed
        )
        yield ExtractedResult(
            experiment=experiment_name(table.label, caption),
            method=label.text,
            metric=term.name,
            dataset=dataset,
            value_text=cell.text.strip(),
            direction=direction,
            value_origin="own_measurement" if ours else "unclear",
            table=TableReference(table_label=table.label, row_label=label.text,
                                 column_label=header),
        )  # fmt: skip


_HEADER_TOKEN = re.compile(r"[A-Za-z][A-Za-z\- ]*[A-Za-z]|[A-Za-z]{2,}")
# A metric name in a header stands alone: "FVD (↓)" names FVD, "ΔtPSNR" does not name PSNR.
_HEADER_BEFORE = frozenset(" ([/")
_HEADER_AFTER = frozenset(" )]/(,:↓↑")


def _metric_in_header(text: str) -> Term | None:
    for match in _HEADER_TOKEN.finditer(text):
        start, end = match.span()
        if start > 0 and text[start - 1] not in _HEADER_BEFORE:
            continue
        if end < len(text) and text[end] not in _HEADER_AFTER:
            continue
        term = BY_NAME.get(match.group(0).strip().lower())
        if term is not None and term.kind == "metric":
            return term
    return None


def _terms_in(text: str, kinds: set[EntityKind] | None = None) -> list[Term]:
    """Lexicon terms named in prose. Short or generic names are matched only as written."""
    found: list[Term] = []
    for term in TERMS:
        if kinds is not None and term.kind not in kinds:
            continue
        for name in (term.name, *term.aliases):
            if len(name) <= 2 or (name.islower() and term.kind == "metric"):
                continue
            flags = 0 if any(c.isupper() for c in name) else re.IGNORECASE
            if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", text, flags):
                found.append(term)
                break
    return found


def _sentences(document: ParsedDocument) -> Iterator[_Sentence]:
    """Sentences of the body text, as exact substrings of the document text."""
    ranges: list[tuple[int, int, ParsedSection | None]] = []
    if document.sections:
        for part in document.sections:
            if part.kind in _SKIPPED_SECTIONS:
                continue
            children = [s for s in document.sections if s.parent_ordinal == part.ordinal]
            end = min([c.text_start for c in children] + [part.text_end])
            start = part.text_start
            if part.heading is not None:
                # A section starts with its heading line, often in the same text block as the
                # first paragraph; the heading is not part of any sentence.
                line_end = document.text.find("\n", start, end)
                start = end if line_end < 0 else line_end + 1
            ranges.append((start, end, part))
    else:
        ranges.append((0, len(document.text), None))
    captions = [
        (start, end)
        for start, end in [(t.caption_start, t.caption_end) for t in document.tables]
        + [(f.caption_start, f.caption_end) for f in document.figures]
        if start is not None and end is not None
    ]
    for start, end, section in ranges:
        # Text blocks are separated by a blank line; a sentence never spans two blocks.
        for block in _PARAGRAPH.finditer(document.text, start, end):
            text = block.group(0)
            base = block.start()
            position = 0
            for match in _SENTENCE_END.finditer(text):
                candidate = text[position : match.end()]
                if _ABBREVIATIONS.search(candidate):
                    continue
                yield from _accept(document, base + position, candidate, section, captions)
                position = match.end()
            yield from _accept(document, base + position, text[position:], section, captions)


def _accept(
    document: ParsedDocument,
    offset: int,
    raw: str,
    section: ParsedSection | None,
    captions: list[tuple[int, int]],
) -> Iterator[_Sentence]:
    stripped = raw.strip()
    if not 40 <= len(stripped) <= 600 or "\n\n" in stripped:
        return
    begin = offset + raw.index(stripped)
    if any(a <= begin < b for a, b in captions):
        return
    words = stripped.split()
    if len(words) < 6 or not stripped[0].isupper() or sum(w.isalpha() for w in words) < 4:
        return
    yield _Sentence(stripped, document.page_at(begin), section)
