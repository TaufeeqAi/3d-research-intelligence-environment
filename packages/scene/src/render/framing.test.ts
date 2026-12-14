import { describe, expect, it } from "vitest";

import { neighbourhoodRadius } from "./framing";

/** Node 0 at the origin, the others along the x axis at the given distances. */
function line(...distances: number[]): Float32Array {
  const positions = new Float32Array((distances.length + 1) * 3);
  distances.forEach((d, k) => {
    positions[(k + 1) * 3] = d;
  });
  return positions;
}

describe("neighbourhoodRadius", () => {
  it("reaches the neighbours, with room for the node itself", () => {
    const radius = neighbourhoodRadius(line(10, 20, 30), 0, [1, 2, 3], 1);
    expect(radius).toBeCloseTo(32);
  });

  it("is not pulled out to a lone far neighbour", () => {
    const near = Array.from({ length: 19 }, (_, k) => 10 + k * 0.1);
    const positions = line(...near, 500);
    const neighbours = Array.from({ length: 20 }, (_, k) => k + 1);
    expect(neighbourhoodRadius(positions, 0, neighbours, 1)).toBeLessThan(20);
  });

  it("keeps a few node radii around a node without neighbours", () => {
    expect(neighbourhoodRadius(line(10), 0, [], 2)).toBe(12);
    expect(neighbourhoodRadius(line(10), 0, [], 0.2)).toBe(4);
  });

  it("never frames more than the whole layout", () => {
    expect(neighbourhoodRadius(line(300), 0, [1], 1, 80)).toBe(80);
  });

  it("ignores the node itself and indices outside the positions", () => {
    expect(neighbourhoodRadius(line(10), 0, [0, 1, 7], 1)).toBeCloseTo(12);
  });
});
