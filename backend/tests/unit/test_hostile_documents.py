"""Files that attack the parser, run through the real sandbox (tests/support/hostile_pdfs).

Every file must end one of two ways: it is parsed as if it were harmless, or the job fails with
the class and the message listed for it. Either way it ends in time, leaves no file behind, and
the next paper is parsed as before.
"""

import tempfile
import time
from pathlib import Path

import pytest

from app.domain.documents.parsed import HiddenReason, ParsedDocument
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.parsing.sandbox import SandboxedPdfParser
from tests.support import hostile_pdfs
from tests.support.hostile_pdfs import HIDDEN_TEXT, HOSTILE_FILES, SECRET, SEEN_TEXT, VISIBLE
from tests.support.pdf import sample_paper

MEBIBYTE = 1024 * 1024
TIME_LIMIT = 40.0


@pytest.fixture(autouse=True)
def workspaces(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path_factory.mktemp("workspaces")
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    return directory


@pytest.fixture(scope="module")
def parser() -> SandboxedPdfParser:
    # Less memory than in production: what fits here fits there.
    return SandboxedPdfParser(timeout_seconds=TIME_LIMIT, memory_bytes=512 * MEBIBYTE)


@pytest.mark.parametrize("name", HOSTILE_FILES)
def test_a_hostile_file_costs_at_most_its_own_job(
    name: str, parser: SandboxedPdfParser, workspaces: Path
) -> None:
    file = HOSTILE_FILES[name]
    data = file.build()
    assert len(data) < 2 * MEBIBYTE
    started = time.monotonic()
    if file.failure is None:
        document = parser.parse(data)
        assert file.says in document.text
        assert SECRET not in document.text
    else:
        with pytest.raises(IngestionFailure, match=file.says) as raised:
            parser.parse(data)
        assert raised.value.failure_class is file.failure
    assert time.monotonic() - started < TIME_LIMIT / 2
    assert list(workspaces.iterdir()) == []


def test_random_damage_ends_in_a_document_or_a_reason(parser: SandboxedPdfParser) -> None:
    failures = []
    for data in hostile_pdfs.damaged_papers(12):
        try:
            assert parser.parse(data).text
        except IngestionFailure as failure:
            failures.append((failure.failure_class, "PDF" in str(failure)))
    # Which files survive is chance; that none of them ends in another way is not.
    assert set(failures) <= {
        (FailureClass.INVALID_INPUT, True),
        (FailureClass.PARSER_ERROR, True),
    }


def test_the_next_paper_is_parsed_after_a_hostile_one(parser: SandboxedPdfParser) -> None:
    with pytest.raises(IngestionFailure):
        parser.parse(HOSTILE_FILES["font with a billion widths"].build())
    assert parser.parse(sample_paper()) == PdfLayoutParser().parse(sample_paper())


def test_work_without_an_end_is_stopped_by_the_clock(workspaces: Path) -> None:
    data = hostile_pdfs.endless_work()
    started = time.monotonic()
    with pytest.raises(IngestionFailure, match="longer than 3 seconds") as raised:
        SandboxedPdfParser(timeout_seconds=3).parse(data)
    assert raised.value.failure_class is FailureClass.TIMEOUT
    assert time.monotonic() - started < 15
    assert list(workspaces.iterdir()) == []


def test_a_message_to_the_user_names_neither_paths_nor_code(parser: SandboxedPdfParser) -> None:
    for name in ("page box of words", "tables in a circle", "encrypted", "page of zeros"):
        with pytest.raises(IngestionFailure) as raised:
            parser.parse(HOSTILE_FILES[name].build())
        message = str(raised.value)
        assert len(message) < 120
        assert not any(mark in message for mark in ("\\", "/", "Traceback", ".py", "\n"))


# ------------------------------------------------------------------- characters
def test_characters_that_nobody_sees_do_not_reach_the_text_layer() -> None:
    for characters in (
        hostile_pdfs.INVISIBLE_CHARACTERS,
        hostile_pdfs.MORE_INVISIBLE_CHARACTERS,
    ):
        document = PdfLayoutParser().parse(hostile_pdfs.with_characters(characters))
        assert document.text.strip() == VISIBLE
        document.text.encode("utf-8")


def test_the_metadata_loses_the_same_characters() -> None:
    title = "A title\u202e that\x00 hides\u200b nothing"
    data = hostile_pdfs.one_page(
        trailer=f"/Info << /Title <FEFF{title.encode('utf-16-be').hex()}> /Author (A\\000da B) >>"
    )
    metadata = PdfLayoutParser().parse(data).metadata
    assert metadata.title == "A title that hides nothing"
    assert metadata.authors == ("Ada B",)


def test_letters_that_only_look_alike_are_kept_as_they_are() -> None:
    """Not detected: a Cyrillic letter in a Latin word reads the same, and papers use both. The
    comparison of names treats the words as different, which errs on the side of not merging."""
    document = PdfLayoutParser().parse(hostile_pdfs.with_characters(["\u0430"], "p per"))
    assert document.text.strip() == "p\u0430 per"


# ------------------------------------------------------------------ hidden text
def parsed(data: bytes) -> ParsedDocument:
    return PdfLayoutParser().parse(data)


@pytest.mark.parametrize("name", HIDDEN_TEXT)
def test_text_that_a_reader_cannot_see_is_left_out_and_noted(name: str) -> None:
    reason, build = HIDDEN_TEXT[name]
    document = parsed(build())
    assert VISIBLE in document.text
    assert "99.9" not in document.text
    [note] = document.hidden_text
    assert (note.page, note.reason) == (1, reason)
    assert note.characters == len(SECRET.replace(" ", ""))


@pytest.mark.parametrize("name", SEEN_TEXT)
def test_text_that_a_reader_can_see_is_kept(name: str) -> None:
    document = parsed(SEEN_TEXT[name]())
    assert SECRET in document.text
    assert document.hidden_text == ()
    assert document.text_over_images == ()


def test_a_paper_of_hidden_text_only_is_refused() -> None:
    data = hostile_pdfs.one_page(hostile_pdfs.show(SECRET, setup="3 Tr").encode())
    with pytest.raises(IngestionFailure, match="no text that a reader can see") as raised:
        parsed(data)
    assert raised.value.failure_class is FailureClass.INVALID_INPUT


def test_recognized_text_on_a_scan_is_kept_and_marked() -> None:
    document = parsed(hostile_pdfs.scanned_page())
    start = document.text.index(SECRET)
    assert document.is_over_image(start, start + 5)
    assert not document.is_over_image(document.text.index(VISIBLE), 20)
    assert document.hidden_text == ()


def test_invisible_text_on_a_small_picture_is_not_a_scan() -> None:
    document = parsed(hostile_pdfs.scanned_page(image_share=0.3))
    assert SECRET not in document.text
    assert [note.reason for note in document.hidden_text] == [HiddenReason.INVISIBLE]


def test_notes_on_hidden_text_survive_storage() -> None:
    for data in (hostile_pdfs.scanned_page(), HIDDEN_TEXT["white on white"][1]()):
        document = parsed(data)
        assert document.hidden_text or document.text_over_images
        assert ParsedDocument.decode(document.encode()) == document


def test_an_ordinary_paper_has_no_hidden_text() -> None:
    document = parsed(sample_paper())
    assert (document.hidden_text, document.text_over_images) == ((), ())
    assert "hidden_text" not in document.to_json()
