import { describe, expect, it } from "vitest";

import { labelBox, placeBoxes, type ScreenBox } from "./declutter";

const box = (left: number, top: number, width: number, height: number): ScreenBox => ({
  left,
  top,
  right: left + width,
  bottom: top + height,
});

const overlap = (a: ScreenBox, b: ScreenBox) =>
  a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

/** A small deterministic generator, so the property checks are reproducible. */
function random(seed: number) {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 2 ** 32;
  };
}

/** The obvious quadratic placement, to check the grid against. */
function bruteForce(boxes: readonly (ScreenBox | null)[], forced: readonly boolean[]) {
  const kept: ScreenBox[] = [];
  const result = new Uint8Array(boxes.length);
  boxes.forEach((b, k) => {
    if (b && forced[k]) {
      result[k] = 1;
      kept.push(b);
    }
  });
  boxes.forEach((b, k) => {
    if (!b || forced[k]) return;
    if (kept.every((other) => !overlap(b, other))) {
      result[k] = 1;
      kept.push(b);
    }
  });
  return result;
}

describe("placeBoxes", () => {
  it("keeps boxes that do not overlap", () => {
    expect([...placeBoxes([box(0, 0, 50, 20), box(60, 0, 50, 20), box(0, 30, 50, 20)])]).toEqual([
      1, 1, 1,
    ]);
  });

  it("hides the later of two overlapping boxes: earlier means more important", () => {
    expect([...placeBoxes([box(0, 0, 50, 20), box(40, 10, 50, 20)])]).toEqual([1, 0]);
    expect([...placeBoxes([box(40, 10, 50, 20), box(0, 0, 50, 20)])]).toEqual([1, 0]);
  });

  it("always keeps a forced box, and others step aside for it", () => {
    const kept = placeBoxes([box(0, 0, 50, 20), box(10, 5, 50, 20)], [false, true]);
    expect([...kept]).toEqual([0, 1]);
  });

  it("never keeps a box that is off screen", () => {
    expect([...placeBoxes([null, box(0, 0, 10, 10)], [true, false])]).toEqual([0, 1]);
  });

  it("treats boxes that only touch as apart", () => {
    expect([...placeBoxes([box(0, 0, 50, 20), box(50, 0, 50, 20)])]).toEqual([1, 1]);
  });

  it("finds overlaps across grid cells, including at negative coordinates", () => {
    expect([...placeBoxes([box(-130, -40, 300, 30), box(150, -20, 20, 20)], [], 32)]).toEqual([
      1, 0,
    ]);
  });

  it("matches the quadratic placement and never keeps two overlapping boxes", () => {
    for (let seed = 1; seed <= 20; seed += 1) {
      const next = random(seed);
      const boxes = Array.from({ length: 120 }, () =>
        next() < 0.05
          ? null
          : box(next() * 1400 - 100, next() * 900 - 50, 20 + next() * 260, 14 + next() * 24),
      );
      const forced = boxes.map(() => next() < 0.03);
      const kept = placeBoxes(boxes, forced, 64);
      expect([...kept]).toEqual([...bruteForce(boxes, forced)]);
      const shown = boxes.filter((b, k) => b && kept[k] && !forced[k]) as ScreenBox[];
      for (let a = 0; a < shown.length; a += 1) {
        for (let b = a + 1; b < shown.length; b += 1) {
          expect(overlap(shown[a]!, shown[b]!)).toBe(false);
        }
      }
    }
  });
});

describe("labelBox", () => {
  it("centres the text over its anchor and grows with the number of characters", () => {
    const short = labelBox(500, 300, 10, 14, false);
    const long = labelBox(500, 300, 30, 14, false);
    expect((short.left + short.right) / 2).toBeCloseTo(500);
    expect(long.right - long.left).toBeGreaterThan(short.right - short.left);
    expect(short.bottom).toBeGreaterThan(300);
    expect(short.top).toBeLessThan(300 - 14);
  });

  it("separates two titles stacked one line apart", () => {
    const upper = labelBox(500, 300, 30, 14, false);
    const lower = labelBox(510, 300 + 14 * 1.4, 30, 14, false);
    expect(overlap(upper, lower)).toBe(true);
    expect([...placeBoxes([upper, lower])]).toEqual([1, 0]);
  });

  it("makes room below for the detail line of a tall label", () => {
    const plain = labelBox(500, 300, 20, 14, false);
    const tall = labelBox(500, 300, 20, 14, true);
    expect(tall.bottom).toBeGreaterThan(plain.bottom);
    expect(tall.top).toBe(plain.top);
  });
});
