import { describe, expect, it } from "vitest";

import { clearArea } from "./viewport";

describe("clearArea", () => {
  it("uses the whole canvas when nothing covers it", () => {
    expect(clearArea(null, 1000, 800)).toEqual({ offsetX: 0, offsetY: 0, width: 1, height: 1 });
    expect(clearArea({}, 1000, 800)).toEqual({ offsetX: 0, offsetY: 0, width: 1, height: 1 });
  });

  it("ignores a canvas with no size yet", () => {
    expect(clearArea({ left: 200 }, 0, 0)).toEqual({ offsetX: 0, offsetY: 0, width: 1, height: 1 });
  });

  it("moves the view right when a panel covers the left", () => {
    const area = clearArea({ left: 200 }, 1000, 800);
    expect(area.width).toBeCloseTo(0.8);
    expect(area.height).toBe(1);
    // The clear area's centre is 100 px right of the canvas centre: the view window moves left.
    expect(area.offsetX).toBeCloseTo(-100);
    expect(area.offsetY).toBeCloseTo(0);
  });

  it("moves the view down when the top bar is taller than the bottom bar", () => {
    const area = clearArea({ top: 120, bottom: 40 }, 1000, 800);
    expect(area.height).toBeCloseTo(0.8);
    expect(area.offsetY).toBeCloseTo(-40);
  });

  it("stays centred when both sides are covered equally", () => {
    const area = clearArea({ left: 150, right: 150 }, 1000, 800);
    expect(area.width).toBeCloseTo(0.7);
    expect(area.offsetX).toBeCloseTo(0);
  });

  it("always keeps a quarter of the canvas, however wide the panels", () => {
    const area = clearArea({ left: 900, right: 300 }, 1000, 800);
    expect(area.width).toBe(0.25);
    // 750 px are treated as covered, split 3:1 between the sides.
    expect(area.offsetX).toBeCloseTo(-187.5);
  });

  it("treats negative insets as none", () => {
    expect(clearArea({ left: -50, top: -10 }, 1000, 800)).toEqual({
      offsetX: 0,
      offsetY: 0,
      width: 1,
      height: 1,
    });
  });
});
