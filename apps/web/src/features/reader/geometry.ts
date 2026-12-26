import type { BoundingBox } from "@research/api-client";

/** A page's visible area in PDF user space: [x0, y0, x1, y1] (pdf.js `page.view`). */
export type PageView = readonly [number, number, number, number];

export interface CssRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

/**
 * A span box in PDF user space. The parser records boxes in points from the page's top-left
 * corner ("pdf_points_origin_top_left"); PDF user space grows upwards from the bottom-left.
 * The page's visible area is taken as the parser's page (true when the crop box and media box
 * coincide, as in nearly every published paper).
 */
export function userSpaceRect(box: BoundingBox, view: PageView): [number, number, number, number] {
  const [left, , , top] = view;
  return [left + box.x0, top - box.y1, left + box.x1, top - box.y0];
}

/** Maps a point of PDF user space onto the rendered page (pdf.js `convertToViewportPoint`). */
export type PointConverter = (x: number, y: number) => readonly number[];

/** A user-space rectangle as the two corners it covers on the rendered page. */
export function viewportRect(
  [x0, y0, x1, y1]: readonly [number, number, number, number],
  toViewport: PointConverter,
): [number, number, number, number] {
  const [ax = 0, ay = 0] = toViewport(x0, y0);
  const [bx = 0, by = 0] = toViewport(x1, y1);
  return [ax, ay, bx, by];
}

/** A rectangle given by two corners, in any order, as CSS position and size. */
export function cssRect([ax, ay, bx, by]: readonly number[]): CssRect {
  const x0 = Math.min(ax ?? 0, bx ?? 0);
  const y0 = Math.min(ay ?? 0, by ?? 0);
  return {
    left: x0,
    top: y0,
    width: Math.abs((bx ?? 0) - (ax ?? 0)),
    height: Math.abs((by ?? 0) - (ay ?? 0)),
  };
}

/** Browsers stop drawing above roughly these sizes; a page of a paper is far below them. */
const MAX_SIDE = 16_384;
const MAX_AREA = 64_000_000;

export interface PageScale {
  /** CSS pixels per PDF point. */
  scale: number;
  /** Canvas pixels per CSS pixel. */
  ratio: number;
}

/**
 * How large to draw a page: as wide as the pane times the zoom, unless the page is so tall or
 * the result so large that the browser would run out of memory. The file decides the size of
 * its pages, and one point by two hundred inches is a valid one. Null if there is nothing to draw.
 */
export function pageScale(
  page: { width: number; height: number },
  width: number,
  zoom: number,
  deviceRatio: number,
): PageScale | null {
  if (!(page.width > 0 && page.height > 0)) return null;
  const scale = Math.min(
    (width / page.width) * zoom,
    MAX_SIDE / page.height,
    MAX_SIDE / page.width,
  );
  if (!(scale > 0)) return null;
  const shown = { width: page.width * scale, height: page.height * scale };
  const ratio = Math.min(
    deviceRatio,
    MAX_SIDE / Math.max(shown.width, shown.height),
    Math.sqrt(MAX_AREA / (shown.width * shown.height)),
  );
  return { scale, ratio };
}

/** The boxes of the given spans that lie on one page. */
export function boxesOnPage(
  spans: readonly { bounding_boxes: readonly BoundingBox[] }[],
  page: number,
): BoundingBox[] {
  return spans.flatMap((span) => span.bounding_boxes.filter((box) => box.page === page));
}
