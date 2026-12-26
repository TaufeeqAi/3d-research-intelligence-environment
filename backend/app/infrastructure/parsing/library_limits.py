"""Bounds on the work a file can make the PDF library do.

pdfminer trusts what a file says about itself: it decompresses each stream in one call however
large it becomes, fills in every character of a range that a font names, follows references
wherever they lead, and compares every pair of text blocks on a page. A few kilobytes can
therefore cost gigabytes and hours. While a file is parsed, the parts below stand in for the
library's own and stop at sizes that no paper reaches, so that such a file is refused at once
and with a reason. The limits on memory and time of the whole process remain behind them.
"""

import zlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from pdfminer import pdffont, pdftypes
from pdfminer.cmapdb import FileUnicodeMap
from pdfminer.layout import LAParams, LTPage, LTTextBox, LTTextGroup, LTTextGroupLRTB
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfexceptions import PDFObjectNotFound
from pdfminer.pdftypes import PDFObjRef

from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass

MAX_STREAM_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
# A font has at most 65,536 glyphs.
MAX_MAPPED_CHARACTERS = 200_000
MAX_REFERENCES = 32
# The grouping of text blocks takes memory in proportion to the square of their number.
MAX_GROUPED_BLOCKS = 1_000


class _BoundedZlib:
    """The part of the zlib module that pdfminer uses, with a limit per stream and in all."""

    error = zlib.error

    def __init__(self, stream_limit: int, total_limit: int) -> None:
        self._stream_limit = stream_limit
        self._left = total_limit

    def decompress(self, data: bytes) -> bytes:
        inflater = zlib.decompressobj()
        result = self._inflate(inflater, data)
        if not inflater.eof:
            raise zlib.error("incomplete or truncated stream")
        return result

    def decompress_corrupted(self, data: bytes) -> bytes:
        """What can be read of a stream that is cut off or has a wrong checksum. Reading it
        without its header leaves the checksum out."""
        return self._inflate(zlib.decompressobj(wbits=-zlib.MAX_WBITS), data[2:])

    def _inflate(self, inflater: zlib._Decompress, data: bytes) -> bytes:
        limit = min(self._stream_limit, self._left)
        result = inflater.decompress(data, limit + 1)
        if len(result) > limit:
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, "a part of the PDF is too large when decompressed"
            )
        self._left -= len(result)
        return result


class _BoundedUnicodeMap(FileUnicodeMap):
    """The table of a font that says which text its codes stand for."""

    _entries = 0

    def add_cid2unichr(self, cid: int, code: object) -> None:
        self._entries += 1
        if self._entries > MAX_MAPPED_CHARACTERS:
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, "a font of the PDF claims too many characters"
            )
        super().add_cid2unichr(cid, code)  # type: ignore[arg-type]


class BoundedDocument(PDFDocument):
    """A document in which a chain of references has an end."""

    def getobj(self, objid: int) -> object:
        found = super().getobj(objid)
        for _ in range(MAX_REFERENCES):
            if not isinstance(found, PDFObjRef):
                return found
            found = super().getobj(found.objid)
        raise PDFObjectNotFound(objid)


class BoundedPage(LTPage):
    """A page whose text blocks are only grouped by nearness when there are not too many. With
    more, they are read from top to bottom, as a page of loose labels or cells is anyway."""

    def group_textboxes(self, laparams: LAParams, boxes: Sequence[LTTextBox]) -> list[LTTextGroup]:
        if len(boxes) > MAX_GROUPED_BLOCKS:
            return [LTTextGroupLRTB(boxes)]
        return super().group_textboxes(laparams, boxes)


@contextmanager
def bounded_library(
    stream_limit: int = MAX_STREAM_BYTES, total_limit: int = MAX_TOTAL_BYTES
) -> Iterator[None]:
    """Put the limits in place while a file is parsed. Not for use in several threads at once:
    the library's functions belong to the whole process."""
    bounded = _BoundedZlib(stream_limit, total_limit)
    replacements = (
        (pdftypes, "zlib", bounded),
        (pdftypes, "decompress_corrupted", bounded.decompress_corrupted),
        (pdffont, "FileUnicodeMap", _BoundedUnicodeMap),
    )
    originals = [(module, name, getattr(module, name)) for module, name, _ in replacements]
    try:
        for module, name, replacement in replacements:
            setattr(module, name, replacement)
        yield
    finally:
        for module, name, original in originals:
            setattr(module, name, original)
