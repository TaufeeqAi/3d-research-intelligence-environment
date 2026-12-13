import { describe, expect, it } from "vitest";

import { boxesOnPage, cssRect, userSpaceRect, viewportRect } from "./geometry";

const box = (page: number, x0: number, y0: number, x1: number, y1: number) => ({
  page,
  x0,
  y0,
  x1,
  y1,
});

describe("span geometry", () => {
  it("turns a top-left box into PDF user space", () => {
    // US Letter: 612 × 792 points.
    expect(userSpaceRect(box(1, 72, 100, 300, 120), [0, 0, 612, 792])).toEqual([72, 672, 300, 692]);
  });

  it("respects a page whose visible area does not start at the origin", () => {
    expect(userSpaceRect(box(1, 10, 10, 20, 30), [5, 8, 617, 800])).toEqual([15, 770, 25, 790]);
  });

  it("maps both corners onto the rendered page and back to CSS", () => {
    // pdf.js flips the y axis: a scale-2 viewport of a 792-point-high page.
    const toViewport = (x: number, y: number) => [x * 2, (792 - y) * 2];
    const corners = viewportRect([72, 672, 300, 692], toViewport);
    expect(cssRect(corners)).toEqual({ left: 144, top: 200, width: 456, height: 40 });
  });

  it("keeps only the boxes on the page shown", () => {
    const spans = [
      { bounding_boxes: [box(1, 0, 0, 1, 1), box(2, 0, 0, 1, 1)] },
      { bounding_boxes: [box(2, 1, 1, 2, 2)] },
    ];
    expect(boxesOnPage(spans, 2)).toHaveLength(2);
    expect(boxesOnPage(spans, 3)).toHaveLength(0);
  });
});
