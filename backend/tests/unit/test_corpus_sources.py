"""The arXiv source: reading the catalogue feed, waiting between requests, retrying, refusing
large files and caching PDFs. A fake transport stands in for the network."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from app.domain.common.errors import PayloadTooLargeError, UnavailableError
from app.domain.library.corpus import SourceRecord
from app.infrastructure.corpora.arxiv import (
    ArxivSource,
    Response,
    TransportError,
    UrllibTransport,
    parse_feed,
)

PDF = b"%PDF-1.7\n" + b"x" * 200


def feed(*entries: tuple[str, ...]) -> bytes:
    """An arXiv answer. Each entry is (id, title) or (id, title, published, updated)."""

    def dates(entry: tuple[str, ...]) -> str:
        if len(entry) < 4:
            return ""
        return f"<published>{entry[2]}</published><updated>{entry[3]}</updated>"

    body = "".join(
        f"<entry><id>{entry[0]}</id><title>{entry[1]}</title>{dates(entry)}"
        '<link title="pdf" href="http://arxiv.org/pdf/elsewhere" rel="related"/></entry>'
        for entry in entries
    )
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{body}</feed>'.encode()


@dataclass
class Answer:
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    # Raise instead of answering: the connection failed.
    error: bool = False


class FakeResponse:
    def __init__(self, answer: Answer) -> None:
        self._answer = answer
        self._offset = 0

    @property
    def status(self) -> int:
        return self._answer.status

    def header(self, name: str) -> str | None:
        return self._answer.headers.get(name)

    def read(self, size: int) -> bytes:
        chunk = self._answer.body[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk


class FakeTransport:
    def __init__(self, *answers: Answer) -> None:
        self._answers = list(answers)
        self.urls: list[str] = []

    def open(self, url: str, *, timeout: float) -> AbstractContextManager[Response]:
        self.urls.append(url)
        return self._open(self._answers.pop(0))

    @contextmanager
    def _open(self, answer: Answer) -> Iterator[Response]:
        if answer.error:
            raise TransportError("connection reset")
        yield FakeResponse(answer)


class FakeTime:
    """A clock that only moves when the source sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def source(
    transport: FakeTransport, time: FakeTime, cache: Path | None = None, **options: int
) -> ArxivSource:
    return ArxivSource(cache, transport=transport, clock=time.clock, sleep=time.sleep, **options)


RECORD = SourceRecord(
    arxiv_id="1803.10122",
    version="v4",
    title="World Models",
    pdf_url="https://arxiv.org/pdf/1803.10122v4",
    abstract_url="https://arxiv.org/abs/1803.10122v4",
    published=date(2018, 3, 27),
    updated=date(2018, 5, 9),
)


def test_the_feed_gives_the_newest_version_and_builds_https_addresses() -> None:
    records = parse_feed(
        feed(
            (
                "http://arxiv.org/abs/1803.10122v4",
                "World\n  Models",
                "2018-03-27T17:59:58Z",
                "2018-05-09T12:14:11Z",
            ),
            # No dates, or dates it cannot read: the record is kept without them.
            ("http://arxiv.org/abs/hep-th/9901001v2", "An Old Paper", "", "last spring"),
            ("http://arxiv.org/api/errors#incorrect_id_format_for_x", "Error"),
            ("http://arxiv.org/abs/2301.04104v2", ""),
        )
    )
    assert records == [
        RECORD,
        SourceRecord(
            "hep-th/9901001",
            "v2",
            "An Old Paper",
            "https://arxiv.org/pdf/hep-th/9901001v2",
            "https://arxiv.org/abs/hep-th/9901001v2",
        ),
    ]


def test_an_answer_that_is_not_a_feed_is_unavailable() -> None:
    with pytest.raises(UnavailableError, match="not a feed"):
        parse_feed(b"<html>Rate exceeded")


def test_describe_asks_in_batches_and_waits_between_requests() -> None:
    time = FakeTime()
    transport = FakeTransport(
        Answer(body=feed(("http://arxiv.org/abs/1803.10122v4", "World Models"))),
        Answer(body=feed(("http://arxiv.org/abs/2301.04104v2", "Mastering Diverse Domains"))),
    )
    records = source(transport, time, batch_size=1).describe(
        ["1803.10122", "2301.04104", "1803.10122"]
    )
    assert sorted(records) == ["1803.10122", "2301.04104"]
    assert records["2301.04104"].version == "v2"
    queries = [parse_qs(urlparse(url).query) for url in transport.urls]
    assert [query["id_list"] for query in queries] == [["1803.10122"], ["2301.04104"]]
    assert [query["max_results"] for query in queries] == [["1"], ["1"]]
    assert all(url.startswith("https://export.arxiv.org/api/query?") for url in transport.urls)
    assert time.sleeps == [3.0]  # the first request goes at once, the second waits its turn


def test_papers_the_catalogue_was_not_asked_for_are_ignored() -> None:
    transport = FakeTransport(Answer(body=feed(("http://arxiv.org/abs/2301.04104v2", "Other"))))
    assert source(transport, FakeTime()).describe(["1803.10122"]) == {}


def test_a_busy_server_is_asked_again_after_the_time_it_names() -> None:
    time = FakeTime()
    transport = FakeTransport(
        Answer(status=503, headers={"Retry-After": "7"}),
        Answer(status=429),
        Answer(body=PDF),
    )
    assert source(transport, time).fetch(RECORD, max_bytes=10_000) == PDF
    # 7 s as asked, then the doubling backoff (2 x 3 s x 2 = 12 s) for the 429 without a header.
    assert time.sleeps == [7.0, 12.0]
    assert len(transport.urls) == 3


def test_a_broken_connection_is_retried_and_then_reported() -> None:
    time = FakeTime()
    transport = FakeTransport(*(Answer(error=True) for _ in range(3)))
    with pytest.raises(UnavailableError, match=r"PDF of 1803\.10122v4 .*connection reset"):
        source(transport, time, attempts=3).fetch(RECORD, max_bytes=10_000)
    assert time.sleeps == [6.0, 12.0]


def test_an_answer_that_will_not_change_is_not_asked_again() -> None:
    transport = FakeTransport(Answer(status=404))
    with pytest.raises(UnavailableError, match="HTTP 404"):
        source(transport, FakeTime()).fetch(RECORD, max_bytes=10_000)
    assert len(transport.urls) == 1


def test_a_file_larger_than_the_limit_is_refused_by_its_announced_length() -> None:
    transport = FakeTransport(Answer(body=PDF, headers={"Content-Length": "999999"}))
    with pytest.raises(PayloadTooLargeError, match="999999 bytes, more than the limit of 100"):
        source(transport, FakeTime()).fetch(RECORD, max_bytes=100)


def test_a_file_larger_than_the_limit_is_refused_while_it_streams() -> None:
    transport = FakeTransport(Answer(body=PDF * 1000))
    with pytest.raises(PayloadTooLargeError, match="larger than the limit of 100000 bytes"):
        source(transport, FakeTime()).fetch(RECORD, max_bytes=100_000)


def test_a_page_instead_of_a_pdf_is_unavailable_and_not_cached(tmp_path: Path) -> None:
    transport = FakeTransport(Answer(body=b"<html>PDF is being generated</html>"))
    with pytest.raises(UnavailableError, match=r"did not return a PDF for 1803\.10122v4"):
        source(transport, FakeTime(), tmp_path).fetch(RECORD, max_bytes=10_000)
    assert not any(tmp_path.rglob("*.pdf"))


def test_a_downloaded_pdf_is_cached_and_not_downloaded_again(tmp_path: Path) -> None:
    transport = FakeTransport(Answer(body=PDF))
    first = source(transport, FakeTime(), tmp_path)
    assert first.fetch(RECORD, max_bytes=10_000) == PDF
    assert [path.name for path in tmp_path.rglob("*")] == ["arxiv", "1803.10122v4.pdf"]

    again = FakeTransport()  # no answers: any request would fail the test
    assert source(again, FakeTime(), tmp_path).fetch(RECORD, max_bytes=10_000) == PDF
    assert again.urls == []
    with pytest.raises(PayloadTooLargeError):
        source(again, FakeTime(), tmp_path).fetch(RECORD, max_bytes=10)


def test_a_damaged_cache_entry_is_downloaded_again(tmp_path: Path) -> None:
    damaged = tmp_path / "arxiv" / "1803.10122v4.pdf"
    damaged.parent.mkdir()
    damaged.write_bytes(b"truncated")
    transport = FakeTransport(Answer(body=PDF))
    assert source(transport, FakeTime(), tmp_path).fetch(RECORD, max_bytes=10_000) == PDF
    assert damaged.read_bytes() == PDF


def test_only_https_addresses_are_opened() -> None:
    with (
        pytest.raises(TransportError, match="only https"),
        UrllibTransport().open("http://arxiv.org/pdf/1803.10122v4", timeout=1),
    ):
        pass
