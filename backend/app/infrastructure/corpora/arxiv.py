"""arXiv as a source of papers: its catalogue API for metadata, and its PDFs.

arXiv asks automated clients to wait three seconds between requests and to name themselves
(https://info.arxiv.org/help/api/tou.html). This client waits at least ``interval_seconds``
between any two requests it sends, backs off on 429 and 5xx answers (and honours Retry-After),
and sends a generic product name as its User-Agent, nothing that identifies the person running
it. Downloaded PDFs are kept in a local cache so a second run asks arXiv only for metadata.
"""

import http.client
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import date
from email.message import Message
from pathlib import Path
from typing import Protocol
from xml.etree import ElementTree

from app.core.logging import get_logger
from app.domain.common.errors import InvalidInputError, PayloadTooLargeError, UnavailableError
from app.domain.library.corpus import SourceRecord
from app.domain.library.identifiers import normalize_identifier
from app.domain.vocabulary import PaperIdentifierScheme

logger = get_logger(__name__)

API_URL = "https://export.arxiv.org/api/query"
USER_AGENT = "research-intelligence-seed/0.1"
_ATOM = "{http://www.w3.org/2005/Atom}"
_ENTRY_ID = re.compile(r"^https?://arxiv\.org/abs/(?P<id>.+?)(?P<version>v\d+)$")
_CHUNK = 64 * 1024
_MAX_FEED_BYTES = 10 * 1024 * 1024
_MAX_BACKOFF_SECONDS = 120.0


class TransportError(Exception):
    """No answer: the connection failed, timed out or broke off."""


class Response(Protocol):
    @property
    def status(self) -> int: ...
    def header(self, name: str) -> str | None: ...
    def read(self, size: int) -> bytes: ...


class Transport(Protocol):
    def open(self, url: str, *, timeout: float) -> AbstractContextManager[Response]: ...


class _Body(Protocol):
    def read(self, amt: int, /) -> bytes: ...


class _UrllibResponse:
    def __init__(self, status: int, headers: Message, body: _Body) -> None:
        self._status = status
        self._headers = headers
        self._body = body

    @property
    def status(self) -> int:
        return self._status

    def header(self, name: str) -> str | None:
        return self._headers.get(name)

    def read(self, size: int) -> bytes:
        try:
            return self._body.read(size)
        except (TimeoutError, OSError, http.client.HTTPException) as error:
            raise TransportError(f"the download broke off ({type(error).__name__})") from error


class UrllibTransport:
    def __init__(self, user_agent: str = USER_AGENT) -> None:
        self._user_agent = user_agent

    @contextmanager
    def open(self, url: str, *, timeout: float) -> Iterator[Response]:
        if not url.startswith("https://"):
            raise TransportError(f"only https addresses are fetched, not {url}")
        request = urllib.request.Request(  # noqa: S310 - https only, checked above
            url, headers={"User-Agent": self._user_agent}
        )
        try:
            answer = urllib.request.urlopen(request, timeout=timeout)  # noqa: S310
        except urllib.error.HTTPError as error:
            with error:
                yield _UrllibResponse(error.code, error.headers, error)
            return
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise TransportError(str(getattr(error, "reason", error))) from error
        with answer:
            yield _UrllibResponse(answer.status, answer.headers, answer)


def _day(text: str | None) -> date | None:
    """The calendar day of an Atom timestamp such as ``2018-03-27T17:59:58Z``."""
    try:
        return date.fromisoformat((text or "").strip()[:10])
    except ValueError:
        return None


def parse_feed(body: bytes) -> list[SourceRecord]:
    """The papers in an arXiv API answer (an Atom feed). Entries that are not papers, such as
    the error entry arXiv sends for an identifier it cannot read, are left out."""
    try:
        # The feed comes from arXiv over https. The standard parser resolves no external
        # entities, and expat limits entity expansion.
        root = ElementTree.fromstring(body)  # noqa: S314
    except ElementTree.ParseError as error:
        raise UnavailableError("arXiv answered with something that is not a feed") from error
    records: list[SourceRecord] = []
    for entry in root.iter(f"{_ATOM}entry"):
        match = _ENTRY_ID.match((entry.findtext(f"{_ATOM}id") or "").strip())
        title = " ".join((entry.findtext(f"{_ATOM}title") or "").split())
        if match is None or not title:
            continue
        try:
            arxiv_id = normalize_identifier(PaperIdentifierScheme.ARXIV_ID, match["id"]).value
        except InvalidInputError:
            continue
        versioned = f"{arxiv_id}{match['version']}"
        records.append(
            SourceRecord(
                arxiv_id=arxiv_id,
                version=match["version"],
                title=title,
                # Built from the identifier rather than taken from the feed: always https, and
                # always arXiv itself.
                pdf_url=f"https://arxiv.org/pdf/{versioned}",
                abstract_url=f"https://arxiv.org/abs/{versioned}",
                published=_day(entry.findtext(f"{_ATOM}published")),
                updated=_day(entry.findtext(f"{_ATOM}updated")),
            )
        )
    return records


def _retry_after(value: str | None) -> float | None:
    if value is None or not value.strip().isdigit():
        return None
    return min(float(value.strip()), _MAX_BACKOFF_SECONDS)


def _read_limited(response: Response, max_bytes: int, what: str) -> bytes:
    length = (response.header("Content-Length") or "").strip()
    if length.isdigit() and int(length) > max_bytes:
        raise PayloadTooLargeError(
            f"{what} is {int(length)} bytes, more than the limit of {max_bytes} bytes"
        )
    chunks: list[bytes] = []
    total = 0
    while chunk := response.read(_CHUNK):
        total += len(chunk)
        if total > max_bytes:
            raise PayloadTooLargeError(f"{what} is larger than the limit of {max_bytes} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


class ArxivSource:
    def __init__(
        self,
        cache_dir: Path | None = None,
        *,
        transport: Transport | None = None,
        interval_seconds: float = 3.0,
        timeout_seconds: float = 60.0,
        attempts: int = 4,
        batch_size: int = 50,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if attempts < 1 or batch_size < 1 or interval_seconds < 0:
            raise ValueError("attempts and batch_size must be positive, the interval not negative")
        self._cache_dir = cache_dir
        self._transport: Transport = transport or UrllibTransport()
        self._interval = interval_seconds
        self._timeout = timeout_seconds
        self._attempts = attempts
        self._batch_size = batch_size
        self._clock = clock
        self._sleep = sleep
        self._last_request: float | None = None

    def describe(self, arxiv_ids: Sequence[str]) -> dict[str, SourceRecord]:
        identifiers = list(dict.fromkeys(arxiv_ids))
        records: dict[str, SourceRecord] = {}
        for start in range(0, len(identifiers), self._batch_size):
            batch = identifiers[start : start + self._batch_size]
            query = urllib.parse.urlencode({"id_list": ",".join(batch), "max_results": len(batch)})
            body = self._get(
                f"{API_URL}?{query}", max_bytes=_MAX_FEED_BYTES, what="the arXiv catalogue"
            )
            requested = set(batch)
            for record in parse_feed(body):
                if record.arxiv_id in requested:
                    records[record.arxiv_id] = record
        return records

    def fetch(self, record: SourceRecord, max_bytes: int) -> bytes:
        what = f"the PDF of {record.versioned_id}"
        cached = self._cached(record, max_bytes, what)
        if cached is not None:
            return cached
        data = self._get(record.pdf_url, max_bytes=max_bytes, what=what)
        if b"%PDF-" not in data[:1024]:
            raise UnavailableError(f"arXiv did not return a PDF for {record.versioned_id}")
        self._store(record, data)
        return data

    # ------------------------------------------------------------------ http
    def _get(self, url: str, *, max_bytes: int, what: str) -> bytes:
        failure = "no answer"
        delay = 0.0
        for attempt in range(self._attempts):
            if attempt:
                self._sleep(delay)
            self._wait_turn()
            backoff = min(self._interval * 2 ** (attempt + 1), _MAX_BACKOFF_SECONDS)
            try:
                with self._transport.open(url, timeout=self._timeout) as response:
                    if response.status == 200:
                        return _read_limited(response, max_bytes, what)
                    failure = f"HTTP {response.status}"
                    if response.status != 429 and response.status < 500:
                        break
                    delay = _retry_after(response.header("Retry-After")) or backoff
            except TransportError as error:
                failure = str(error) or type(error).__name__
                delay = backoff
        raise UnavailableError(f"{what} could not be downloaded from arXiv ({failure})")

    def _wait_turn(self) -> None:
        if self._last_request is not None:
            wait = self._last_request + self._interval - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    # ------------------------------------------------------------------ cache
    def _cache_path(self, record: SourceRecord) -> Path | None:
        if self._cache_dir is None:
            return None
        return self._cache_dir / "arxiv" / f"{record.versioned_id.replace('/', '_')}.pdf"

    def _cached(self, record: SourceRecord, max_bytes: int, what: str) -> bytes | None:
        path = self._cache_path(record)
        if path is None or not path.is_file():
            return None
        size = path.stat().st_size
        if size > max_bytes:
            raise PayloadTooLargeError(
                f"{what} is {size} bytes, more than the limit of {max_bytes} bytes"
            )
        data = path.read_bytes()
        if b"%PDF-" not in data[:1024]:
            path.unlink(missing_ok=True)
            return None
        return data

    def _store(self, record: SourceRecord, data: bytes) -> None:
        path = self._cache_path(record)
        if path is None:
            return
        partial = path.with_name(f"{path.name}.part")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            partial.write_bytes(data)
            partial.replace(path)
        except OSError as error:
            # The cache only saves a later download; the paper is loaded either way.
            partial.unlink(missing_ok=True)
            logger.warning(
                "corpus.cache_unwritable", path=str(path), error_type=type(error).__name__
            )
