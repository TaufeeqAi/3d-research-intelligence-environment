import { describe, expect, it } from "vitest";

import { ringLayout } from "./layout";
import type { SceneNode } from "./types";

const nodes: SceneNode[] = [
  { id: "a", label: "A", kind: "paper" },
  { id: "b", label: "B", kind: "method" },
  { id: "c", label: "C", kind: "dataset" },
  { id: "d", label: "D", kind: "metric" },
];

describe("ringLayout", () => {
  it("places every node exactly once", () => {
    const positions = ringLayout(nodes);

    expect([...positions.keys()]).toEqual(["a", "b", "c", "d"]);
  });

  it("is deterministic", () => {
    expect(ringLayout(nodes)).toEqual(ringLayout(nodes));
  });

  it("puts nodes on the requested radius and separates kinds by height", () => {
    const positions = ringLayout(nodes, 2);

    for (const [x, , z] of positions.values()) {
      expect(Math.hypot(x, z)).toBeCloseTo(2, 5);
    }
    expect(positions.get("b")?.[1]).toBeGreaterThan(positions.get("a")?.[1] ?? 0);
    expect(positions.get("c")?.[1]).toBeLessThan(positions.get("a")?.[1] ?? 0);
  });

  it("handles an empty graph", () => {
    expect(ringLayout([]).size).toBe(0);
  });
});
