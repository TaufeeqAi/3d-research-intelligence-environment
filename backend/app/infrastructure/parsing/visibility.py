"""Which characters of a page a reader can see.

A PDF can hold text that no viewer shows: painted in the colour of the page, one hundredth of a
point high, outside the page, under a picture, in the mode that paints nothing, or on a layer
that is switched off. A person who opens the paper at a cited place would not find it, but a
program that reads the text layer would, which makes it the natural place for instructions to a
model or for a finding that the paper does not state.

The device below follows the drawing as pdfminer interprets it and, when a page is complete,
takes out the characters that cannot be seen, before any line or table is formed from them. What
was taken out is counted by reason. Text that lies invisibly over a picture of the whole page is
the one exception: that is how a scan with recognized text is stored. It is kept and marked,
because the reader sees the picture and not the text.

This is a judgement about geometry and colour, not a rendering of the page. When it is not clear
what lies behind or over a character (a pattern, a transparent picture, an irregular shape), the
character counts as visible. Glyphs that look like another letter than the one they stand for are
not detected.
"""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LAParams, LTChar, LTItem, LTLayoutContainer
from pdfminer.pdfcolor import PDFColorSpace
from pdfminer.pdfdevice import PDFTextSeq
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdffont import PDFFont, PDFType3Font
from pdfminer.pdfinterp import (
    PDFGraphicState,
    PDFPageInterpreter,
    PDFResourceManager,
    PDFStackT,
    PDFTextState,
)
from pdfminer.pdfpage import PDFPage
from pdfminer.pdftypes import PDFObjRef, PDFStream, resolve1
from pdfminer.psparser import PSLiteral
from pdfminer.utils import (
    MATRIX_IDENTITY,
    Matrix,
    PathSegment,
    Rect,
    apply_matrix_pt,
    apply_matrix_rect,
    mult_matrix,
)

from app.domain.documents.parsed import HiddenReason
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.parsing.library_limits import BoundedPage

# Below this size in points nothing can be read, on paper or enlarged on a screen.
MIN_SIZE = 1.0
# Contrast ratio (WCAG) below which text and background are the same to the eye. Light grey print
# notes have about 1.3.
MIN_CONTRAST = 1.15
MIN_ALPHA = 0.05
# A picture of the whole page, as a scanner makes, covers at least this share of it.
SCAN_SHARE = 0.5
# The largest page PDF allows without a scale is 14,400 points on a side.
MAX_PAGE_SIDE = 20_000.0
MAX_FORMS = 20_000
_BANDS = 64
_WHITE = (1.0, 1.0, 1.0)

type Colour = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class _Paint:
    """The part of the graphics state that decides whether something shows."""

    fill_alpha: float = 1.0
    stroke_alpha: float = 1.0
    # False under a blend mode or a mask, where the result depends on what is beneath.
    plain: bool = True
    # The clipping area as a box, and whether it really is one.
    clip: Rect | None = None
    clip_is_box: bool = True


@dataclass(frozen=True, slots=True)
class _Area:
    """Something painted over an area: a filled box or a picture."""

    order: int
    box: Rect
    # None when the colour is not known, as for a picture.
    colour: Colour | None
    # It hides what is under it.
    opaque: bool
    image: bool


@dataclass(frozen=True, slots=True)
class _Drawn:
    order: int
    item: LTChar
    container: LTLayoutContainer
    size: float
    mode: int
    colours: tuple[Colour | None, ...]
    paint: _Paint
    switched_off: bool


class VisibleTextDevice(PDFPageAggregator):
    """Collects the layout of a page without the characters a reader cannot see."""

    def __init__(
        self,
        resources: PDFResourceManager,
        laparams: LAParams,
        *,
        max_characters: int,
        max_page_characters: int,
    ) -> None:
        super().__init__(resources, laparams=laparams)
        self.paint = _Paint()
        # One entry per open marked-content section: whether it is on a layer that is off.
        self.layers: list[bool] = []
        self.hidden: Counter[tuple[int, HiddenReason]] = Counter()
        # Characters of the current page that lie invisibly over a picture of it, by id.
        self.over_image: set[int] = set()
        self._max_characters = max_characters
        self._max_page_characters = max_page_characters
        self._characters = 0
        self._forms = 0
        self._mode = 0
        self._order = 0
        self._page: Rect = (0, 0, 0, 0)
        self._shown: Rect = (0, 0, 0, 0)
        self._drawn: list[_Drawn] = []
        self._areas: list[_Area] = []

    # ----------------------------------------------------------------- drawing
    def begin_page(self, page: PDFPage, ctm: Matrix) -> None:
        super().begin_page(page, ctm)
        self.cur_item = BoundedPage(self.pageno, self.cur_item.bbox)
        x0, y0, x1, y1 = self._page = self.cur_item.bbox
        if not _finite(self._page) or max(x1 - x0, y1 - y0) > MAX_PAGE_SIDE:
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, "the PDF has a page that is larger than a page can be"
            )
        crop = apply_matrix_rect(ctm, page.cropbox)
        shown = _intersection(self._page, crop) if _finite(crop) else None
        self._shown = shown if shown is not None and _area(shown) > 0 else self._page
        self.paint = _Paint()
        self.layers = []
        self.over_image = set()
        self._order = 0
        self._drawn = []
        self._areas = []

    def begin_form(self) -> None:
        self._forms += 1
        if self._forms > MAX_FORMS:
            # Ten forms that each draw the next one ten times are a page of a billion parts.
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, "the PDF is built from too many nested parts"
            )

    def render_string(
        self,
        textstate: PDFTextState,
        seq: PDFTextSeq,
        ncs: PDFColorSpace,
        graphicstate: PDFGraphicState,
    ) -> None:
        self._mode = textstate.render
        super().render_string(textstate, seq, ncs, graphicstate)

    def render_char(
        self,
        matrix: Matrix,
        font: PDFFont,
        fontsize: float,
        scaling: float,
        rise: float,
        cid: int,
        ncs: PDFColorSpace,
        graphicstate: PDFGraphicState,
    ) -> float:
        advance = super().render_char(matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate)
        self._characters += 1
        if len(self._drawn) >= self._max_page_characters:
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, f"page {self.pageno} of the PDF has too much text"
            )
        if self._characters > self._max_characters:
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, "the PDF has too much text to process"
            )
        container = self.cur_item
        item = container._objs[-1]
        if not isinstance(item, LTChar):  # pragma: no cover - render_char has just added it
            return advance
        fill = _colour(graphicstate.ncolor, ncs)
        stroke = _colour(graphicstate.scolor, graphicstate.scs)
        painted = {0: (fill,), 1: (stroke,), 2: (fill, stroke)}
        self._order += 1
        self._drawn.append(
            _Drawn(
                self._order, item, container, _size(matrix, font, fontsize, scaling), self._mode,
                painted.get(self._mode % 4, ()), self.paint, any(self.layers),
            )
        )  # fmt: skip
        return advance

    def paint_path(
        self,
        gstate: PDFGraphicState,
        stroke: bool,
        fill: bool,
        evenodd: bool,
        path: Sequence[PathSegment],
    ) -> None:
        if fill and path:
            box, is_box = path_box(path, self.ctm)
            if box is not None:
                self._add_area(box, _colour(gstate.ncolor, gstate.ncs), certain=is_box, image=False)
        super().paint_path(gstate, stroke, fill, evenodd, path)

    def render_image(self, name: str, stream: PDFStream) -> None:
        masked = any(key in stream.attrs for key in ("SMask", "Mask", "ImageMask", "IM"))
        self._add_area(self.cur_item.bbox, None, certain=not masked, image=True)
        super().render_image(name, stream)

    def paint_shading(self) -> None:
        """A gradient over the whole clipping area: text on it can have any colour."""
        self._add_area(self.paint.clip or self._page, None, certain=False, image=False)

    def _add_area(self, box: Rect, colour: Colour | None, *, certain: bool, image: bool) -> None:
        paint = self.paint
        if not _finite(box) or any(self.layers) or paint.fill_alpha < MIN_ALPHA:
            return
        clipped = box if paint.clip is None else _intersection(box, paint.clip)
        # Hairlines and dots hide nothing, and a drawing can have a hundred thousand of them.
        if clipped is None or min(clipped[2] - clipped[0], clipped[3] - clipped[1]) < 3:
            return
        opaque = certain and paint.clip_is_box and paint.plain and paint.fill_alpha > 0.99
        self._order += 1
        self._areas.append(_Area(self._order, clipped, colour, opaque, image))

    # ---------------------------------------------------------------- judging
    def end_page(self, page: PDFPage) -> None:
        bands = self._bands()
        images = sum(
            _area(shown)
            for area in self._areas
            if area.image and (shown := _intersection(area.box, self._shown)) is not None
        )
        is_scan = images >= SCAN_SHARE * _area(self._shown) > 0
        gone: dict[int, tuple[LTLayoutContainer, set[int]]] = {}
        for drawn in self._drawn:
            reason, by_image = self._judge(drawn, bands)
            if reason is None:
                continue
            if by_image and is_scan:
                self.over_image.add(id(drawn.item))
                continue
            gone.setdefault(id(drawn.container), (drawn.container, set()))[1].add(id(drawn.item))
            self.hidden[self.pageno, reason] += len(drawn.item.get_text().strip())
        for container, items in gone.values():
            container._objs = [item for item in container._objs if id(item) not in items]
        self._drop_unplaced(self.cur_item)
        self._drawn = []
        super().end_page(page)

    @staticmethod
    def _drop_unplaced(container: LTLayoutContainer) -> None:
        """Shapes at infinite positions would make the layout analysis run forever."""
        container._objs = [item for item in container._objs if _placed(item)]

    def _bands(self) -> list[list[_Area]]:
        """The painted areas by horizontal strip of the page, in drawing order."""
        bands: list[list[_Area]] = [[] for _ in range(_BANDS)]
        for area in self._areas:
            for index in range(self._band(area.box[1]), self._band(area.box[3]) + 1):
                bands[index].append(area)
        return bands

    def _band(self, y: float) -> int:
        height = (self._page[3] - self._page[1]) or 1.0
        return min(max(int((y - self._page[1]) / height * _BANDS), 0), _BANDS - 1)

    def _judge(self, drawn: _Drawn, bands: list[list[_Area]]) -> tuple[HiddenReason | None, bool]:
        """Why a character cannot be seen, if so, and whether a picture stands in its place."""
        item, paint = drawn.item, drawn.paint
        if not _finite(item.bbox):
            return HiddenReason.OFF_PAGE, False
        x, y = (item.x0 + item.x1) / 2, (item.y0 + item.y1) / 2
        if not _inside(x, y, self._shown) or (
            paint.clip is not None and not _inside(x, y, paint.clip)
        ):
            return HiddenReason.OFF_PAGE, False
        if drawn.switched_off:
            return HiddenReason.SWITCHED_OFF, False
        if drawn.size < MIN_SIZE:
            return HiddenReason.TOO_SMALL, False
        around = [area for area in bands[self._band(y)] if _inside(x, y, area.box)]
        if drawn.mode % 4 == 3:
            return HiddenReason.INVISIBLE, any(area.image for area in around)
        alpha = {0: paint.fill_alpha, 1: paint.stroke_alpha}.get(
            drawn.mode % 4, max(paint.fill_alpha, paint.stroke_alpha)
        )
        if alpha < MIN_ALPHA:
            return HiddenReason.TRANSPARENT, any(area.image for area in around)
        over = [area for area in around if area.order > drawn.order and area.opaque]
        if over:
            return HiddenReason.COVERED, any(area.image for area in over)
        under = [area for area in around if area.order < drawn.order]
        behind = _WHITE
        if under:
            if not under[-1].opaque or under[-1].colour is None:
                return None, False
            behind = under[-1].colour
        if paint.plain and all(
            colour is not None and _contrast(colour, behind) < MIN_CONTRAST
            for colour in drawn.colours
        ):
            return HiddenReason.SAME_COLOUR, False
        return None, False


class VisibleTextInterpreter(PDFPageInterpreter):
    """pdfminer's interpreter, with the parts of the graphics state it leaves out: transparency,
    clipping and layers. pdfminer finds the operators by the names of these methods, and counts
    their arguments."""

    device: VisibleTextDevice

    def __init__(
        self,
        resources: PDFResourceManager,
        device: VisibleTextDevice,
        layers_off: frozenset[int] = frozenset(),
        inherited: tuple[PDFGraphicState, int] | None = None,
    ) -> None:
        super().__init__(resources, device)
        self._layers_off = layers_off
        self._inherited = inherited

    def dup(self) -> VisibleTextInterpreter:
        # A form starts with the colours and the text mode of the place that draws it. pdfminer
        # starts it in black, which would make white text in a form look visible.
        state = (self.graphicstate.copy(), self.textstate.render)
        return VisibleTextInterpreter(self.rsrcmgr, self.device, self._layers_off, state)

    def init_state(self, ctm: Matrix) -> None:
        super().init_state(ctm)
        self._saved: list[_Paint] = []
        if self._inherited is not None:
            self.graphicstate = self._inherited[0].copy()
            self.textstate.render = self._inherited[1]

    def do_q(self) -> None:
        super().do_q()
        self._saved.append(self.device.paint)

    def do_Q(self) -> None:  # noqa: N802 - named after the PDF operator
        super().do_Q()
        if self._saved:
            self.device.paint = self._saved.pop()

    def do_gs(self, name: PDFStackT) -> None:
        states = resolve1(self.resources.get("ExtGState"))
        state = resolve1(states.get(_name(name))) if isinstance(states, dict) else None
        if not isinstance(state, dict):
            return
        paint = self.device.paint
        fill, stroke = _number(state.get("ca")), _number(state.get("CA"))
        blend = resolve1(state.get("BM"))
        mask = resolve1(state.get("SMask"))
        plain = paint.plain
        if blend is not None or mask is not None:
            plain = _name(blend) in (None, "Normal", "Compatible") and _name(mask) in (None, "None")
            plain = plain and not isinstance(blend, list) and not isinstance(mask, dict)
        self.device.paint = replace(
            paint,
            fill_alpha=paint.fill_alpha if fill is None else fill,
            stroke_alpha=paint.stroke_alpha if stroke is None else stroke,
            plain=plain,
        )

    def do_sh(self, name: object) -> None:
        self.device.paint_shading()

    def _clip(self, path: Sequence[PathSegment], ctm: Matrix) -> None:
        box, is_box = path_box(path, ctm)
        if box is None:
            return
        paint = self.device.paint
        area = box if paint.clip is None else _intersection(box, paint.clip)
        self.device.paint = replace(
            paint,
            clip=area if area is not None else (0.0, 0.0, 0.0, 0.0),
            clip_is_box=paint.clip_is_box and is_box,
        )

    def do_W(self) -> None:  # noqa: N802
        self._clip(self.curpath, self.ctm)

    def do_W_a(self) -> None:  # noqa: N802
        self._clip(self.curpath, self.ctm)

    def do_BMC(self, tag: PDFStackT) -> None:  # noqa: N802
        self.device.layers.append(False)
        super().do_BMC(tag)

    def do_BDC(self, tag: PDFStackT, props: PDFStackT) -> None:  # noqa: N802
        off = False
        if _name(tag) == "OC":
            properties = resolve1(self.resources.get("Properties"))
            if isinstance(properties, dict):
                off = self._is_off(properties.get(_name(props)))
        self.device.layers.append(off)
        super().do_BDC(tag, props)

    def do_EMC(self) -> None:  # noqa: N802
        if self.device.layers:
            self.device.layers.pop()
        super().do_EMC()

    def do_Do(self, xobjid_arg: PDFStackT) -> None:  # noqa: N802
        self.device.begin_form()
        paint, depth = self.device.paint, len(self.device.layers)
        form = resolve1(self.xobjmap.get(_name(xobjid_arg)))
        if isinstance(form, PDFStream):
            self.device.layers.append(self._is_off(form.get("OC")))
            self._clip_to_form(form)
        super().do_Do(xobjid_arg)
        self.device.paint = paint
        self.device.set_ctm(self.ctm)
        del self.device.layers[depth:]

    def _clip_to_form(self, form: PDFStream) -> None:
        """Nothing shows that a form draws outside its own box."""
        box = _numbers(form.get("BBox"), 4)
        if box is None:
            return
        a, b, c, d, e, f = _numbers(form.get("Matrix"), 6) or MATRIX_IDENTITY
        x0, y0, x1, y1 = box
        edge: list[PathSegment] = [("m", x0, y0), ("l", x1, y0), ("l", x1, y1), ("l", x0, y1)]
        self._clip(edge, mult_matrix((a, b, c, d, e, f), self.ctm))

    def _is_off(self, layer: object) -> bool:
        """Whether a layer, or every layer of a group of them, is not shown."""
        if isinstance(layer, PDFObjRef) and layer.objid in self._layers_off:
            return True
        group = resolve1(layer)
        if not isinstance(group, dict) or "OCGs" not in group:
            return False
        members = group["OCGs"]
        if not isinstance(members, PDFObjRef):
            members = resolve1(members)
        listed = members if isinstance(members, list) else [members]
        ids = [member.objid for member in listed if isinstance(member, PDFObjRef)]
        return bool(ids) and all(member in self._layers_off for member in ids)


def layers_off(document: PDFDocument) -> frozenset[int]:
    """The layers (optional content groups) that a viewer does not show when it opens the file."""
    properties = resolve1(document.catalog.get("OCProperties"))
    if not isinstance(properties, dict):
        return frozenset()
    default = resolve1(properties.get("D"))
    if not isinstance(default, dict):
        return frozenset()

    def ids(value: object) -> set[int]:
        found = resolve1(value)
        listed = found if isinstance(found, list) else []
        return {entry.objid for entry in listed if isinstance(entry, PDFObjRef)}

    off = ids(default.get("OFF"))
    if _name(resolve1(default.get("BaseState"))) == "OFF":
        off |= ids(properties.get("OCGs")) - ids(default.get("ON"))
    return frozenset(off)


# --------------------------------------------------------------------- values of the file
def _name(value: object) -> str | None:
    if isinstance(value, PSLiteral):
        name = value.name
        return name if isinstance(name, str) else name.decode("latin-1")
    return None


def _number(value: object) -> float | None:
    found = resolve1(value)
    if isinstance(found, bool) or not isinstance(found, (int, float)) or not math.isfinite(found):
        return None
    return float(found)


def _numbers(value: object, count: int) -> list[float] | None:
    found = resolve1(value)
    if not isinstance(found, list) or len(found) != count:
        return None
    numbers = [number for entry in found if (number := _number(entry)) is not None]
    return numbers if len(numbers) == count else None


def _colour(value: Any, space: PDFColorSpace) -> Colour | None:
    """The colour as red, green and blue, or None when it cannot be told."""
    parts = value if isinstance(value, (tuple, list)) else (value,)
    numbers = [_number(part) for part in parts]
    if not numbers or any(number is None for number in numbers):
        return None
    levels = [min(max(number or 0.0, 0.0), 1.0) for number in numbers]
    if space.name in ("Separation", "DeviceN"):
        # An amount of ink: none at all leaves the paper as it is.
        return _WHITE if not any(levels) else None
    if space.name not in (
        "DeviceGray", "CalGray", "DeviceRGB", "CalRGB", "DeviceCMYK", "ICCBased"
    ):  # fmt: skip
        return None
    if len(levels) == 1:
        return (levels[0], levels[0], levels[0])
    if len(levels) == 3:
        return (levels[0], levels[1], levels[2])
    if len(levels) == 4:
        c, m, y, k = levels
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def _contrast(first: Colour, second: Colour) -> float:
    def luminance(colour: Colour) -> float:
        linear = [
            level / 12.92 if level <= 0.04045 else ((level + 0.055) / 1.055) ** 2.4
            for level in colour
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _size(matrix: Matrix, font: PDFFont, fontsize: float, scaling: float) -> float:
    """The height of the type on the page, in points."""
    a, b, c, d, _, _ = matrix
    scale = math.sqrt(abs((a * d - b * c) * scaling))
    if isinstance(font, PDFType3Font):
        # These fonts have a coordinate system of their own; without a box their size is unknown.
        height = (font.bbox[3] - font.bbox[1]) * font.vscale
        if height <= 0:
            return math.inf
        return abs(fontsize) * height * scale
    return abs(fontsize) * scale


# ---------------------------------------------------------------------------- geometry
def path_box(path: Sequence[PathSegment], ctm: Matrix) -> tuple[Rect | None, bool]:
    """The box around a path on the page, and whether the path is exactly that box."""
    points = [
        apply_matrix_pt(ctm, (float(x), float(y)))
        for segment in path
        for x, y in zip(segment[1::2], segment[2::2], strict=False)
    ]
    if not points or not all(math.isfinite(value) for point in points for value in point):
        return None, False
    xs, ys = [point[0] for point in points], [point[1] for point in points]
    box = (min(xs), min(ys), max(xs), max(ys))
    shape = "".join(str(segment[0]) for segment in path)
    corners = {(round(x, 2), round(y, 2)) for x, y in points}
    straight = shape in ("mlll", "mlllh", "mllll", "mllllh")
    is_box = straight and corners == {
        (round(x, 2), round(y, 2)) for x in (box[0], box[2]) for y in (box[1], box[3])
    }
    return box, is_box


def _finite(box: Rect) -> bool:
    return all(math.isfinite(value) and abs(value) < 1e7 for value in box)


def _placed(item: LTItem) -> bool:
    box = getattr(item, "bbox", None)
    return box is None or _finite(box)


def _area(box: Rect) -> float:
    return max(box[2] - box[0], 0.0) * max(box[3] - box[1], 0.0)


def _inside(x: float, y: float, box: Rect) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _intersection(first: Rect, second: Rect) -> Rect | None:
    x0, y0 = max(first[0], second[0]), max(first[1], second[1])
    x1, y1 = min(first[2], second[2]), min(first[3], second[3])
    return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else None
