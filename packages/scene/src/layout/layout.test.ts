import { describe, expect, it } from "vitest";

import { generateSyntheticGraph } from "../synthetic";
import type { SceneGraph, SceneNode, Vec3 } from "../types";
import { computeLayout, galaxyLayout, relationsLayout, semanticLayout, timelineLayout } from ".";
import { boundingRadius, targetRadius } from "./common";
import { toLayoutGraph } from "./graph";
import { hopDistances } from "./relations";

function chain(length: number, extra: SceneNode[] = []): SceneGraph {
  const nodes: SceneNode[] = Array.from({ length }, (_, i) => ({
    id: `n${i}`,
    label: `Node ${i}`,
    kind: i % 2 === 0 ? "paper" : "method",
    year: 2015 + (i % 5),
  }));
  const edges = nodes.slice(1).map((node, i) => ({
    id: `e${i}`,
    source: nodes[i]!.id,
    target: node.id,
    predicate: "CITES",
  }));
  return { nodes: [...nodes, ...extra], edges };
}

function point(positions: Float32Array, index: number): Vec3 {
  return [positions[index * 3]!, positions[index * 3 + 1]!, positions[index * 3 + 2]!];
}

function allFinite(positions: Float32Array): boolean {
  return Array.from(positions).every((value) => Number.isFinite(value));
}

const synthetic = toLayoutGraph(generateSyntheticGraph({ nodes: 400, groups: 6, seed: 3 }));
const MODES = ["galaxy", "relations", "timeline", "semantic"] as const;

describe("every layout", () => {
  it.each(MODES)("%s places every node once, at a finite position", (mode) => {
    const result = computeLayout(mode, synthetic, {});

    expect(result.positions).toHaveLength(synthetic.ids.length * 3);
    expect(allFinite(result.positions)).toBe(true);
    expect(result.radius).toBeCloseTo(boundingRadius(result.positions), 4);
  });

  it.each(MODES)("%s is deterministic", (mode) => {
    const a = computeLayout(mode, synthetic, { seed: 5 });
    const b = computeLayout(mode, synthetic, { seed: 5 });

    expect(Array.from(a.positions)).toEqual(Array.from(b.positions));
  });

  it.each(MODES)("%s lays everything on the y = 0 plane in 2D", (mode) => {
    const result = computeLayout(mode, synthetic, { dimensions: 2 });

    for (let i = 0; i < synthetic.ids.length; i += 1) expect(result.positions[i * 3 + 1]).toBe(0);
  });

  it.each(MODES)("%s handles an empty graph", (mode) => {
    const result = computeLayout(mode, toLayoutGraph({ nodes: [], edges: [] }), {});

    expect(result.positions).toHaveLength(0);
    expect(result.radius).toBe(0);
  });
});

describe("toLayoutGraph", () => {
  it("drops edges to unknown nodes and loops, and counts degrees it was not given", () => {
    const graph = toLayoutGraph({
      nodes: [
        { id: "a", label: "A", kind: "paper" },
        { id: "b", label: "B", kind: "method", degree: 40 },
      ],
      edges: [
        { id: "1", source: "a", target: "b", predicate: "PROPOSES" },
        { id: "2", source: "a", target: "a", predicate: "CITES" },
        { id: "3", source: "a", target: "ghost", predicate: "CITES" },
      ],
    });

    expect(Array.from(graph.edgeSource)).toEqual([0]);
    expect(graph.degrees[0]).toBe(1);
    expect(graph.degrees[1]).toBe(40);
  });
});

describe("targetRadius", () => {
  it("spreads a flat map wider than a volume of the same size", () => {
    expect(targetRadius(5000, 2)).toBeGreaterThan(targetRadius(5000, 3));
    expect(targetRadius(5000)).toBe(targetRadius(5000, 3));
  });
});

describe("galaxyLayout", () => {
  it("keeps a community closer together than the graph as a whole", () => {
    const result = galaxyLayout(synthetic, { seed: 1 });
    const members = synthetic.ids.map((_, i) => i).filter((i) => synthetic.groups[i] === 0);
    const centre = [0, 0, 0];
    for (const i of members)
      for (let a = 0; a < 3; a += 1) centre[a]! += result.positions[i * 3 + a]!;
    const c = centre.map((v) => v / members.length);
    const spread =
      members.reduce((sum, i) => {
        const [x, y, z] = point(result.positions, i);
        return sum + Math.hypot(x - c[0]!, y - c[1]!, z - c[2]!);
      }, 0) / members.length;

    expect(spread).toBeLessThan(targetRadius(synthetic.ids.length) * 0.6);
  });

  it("lays out 5,000 nodes in reasonable time", () => {
    const big = toLayoutGraph(generateSyntheticGraph({ nodes: 5000, edgesPerNode: 3, seed: 9 }));
    const started = performance.now();
    const result = galaxyLayout(big);
    const elapsed = performance.now() - started;
    console.info(
      `galaxy layout, 5,000 nodes / ${big.edgeSource.length} edges: ${elapsed.toFixed(0)} ms`,
    );

    expect(allFinite(result.positions)).toBe(true);
    expect(elapsed).toBeLessThan(30_000);
  }, 60_000);
});

describe("relationsLayout", () => {
  it("puts the focus at the centre and each hop on a wider shell", () => {
    const graph = toLayoutGraph(chain(6));
    const result = relationsLayout(graph, { focusId: "n0" });
    const distances = graph.ids.map((_, i) => Math.hypot(...point(result.positions, i)));

    expect(distances[0]).toBe(0);
    for (let i = 1; i < distances.length; i += 1) {
      expect(distances[i]).toBeGreaterThan(distances[i - 1]!);
    }
  });

  it("counts hops in either direction", () => {
    const graph = toLayoutGraph(chain(4));

    expect(Array.from(hopDistances(graph, 2))).toEqual([2, 1, 0, 1]);
  });

  it("puts unreachable nodes on a halo outside every shell", () => {
    const loner: SceneNode = { id: "loner", label: "Loner", kind: "dataset" };
    const graph = toLayoutGraph(chain(4, [loner]));
    const result = relationsLayout(graph, { focusId: "n0" });
    const shellMax = Math.max(...[1, 2, 3].map((i) => Math.hypot(...point(result.positions, i))));
    const [x, , z] = point(result.positions, 4);

    expect(Math.hypot(x, z)).toBeGreaterThan(shellMax);
    expect(result.guides.some((g) => g.type === "ring" && g.label === "Not connected")).toBe(true);
  });

  it("keeps every shell in a flat belt, so nested shells read as separate orbits", () => {
    const result = relationsLayout(synthetic, {});
    const distances = synthetic.ids.map((_, i) => Math.hypot(...point(result.positions, i)));
    const hops = hopDistances(synthetic, distances.indexOf(0));
    const placed = synthetic.ids.map((_, i) => i).filter((i) => hops[i]! > 0);

    expect(placed.length).toBeGreaterThan(synthetic.ids.length / 2);
    for (const i of placed) {
      // Within about 7 degrees of the equator of its shell.
      expect(Math.abs(result.positions[i * 3 + 1]!)).toBeLessThanOrEqual(distances[i]! * 0.121);
    }
  });

  it("falls back to the best connected node when the focus is unknown", () => {
    const graph = toLayoutGraph({
      nodes: [
        { id: "a", label: "A", kind: "paper" },
        { id: "hub", label: "Hub", kind: "method" },
        { id: "c", label: "C", kind: "paper" },
      ],
      edges: [
        { id: "1", source: "a", target: "hub", predicate: "PROPOSES" },
        { id: "2", source: "c", target: "hub", predicate: "PROPOSES" },
      ],
    });
    const result = relationsLayout(graph, { focusId: "missing" });

    expect(point(result.positions, 1)).toEqual([0, 0, 0]);
  });
});

describe("timelineLayout", () => {
  it("orders years along the x axis and puts undated nodes before the first year", () => {
    const graph = toLayoutGraph({
      nodes: [
        { id: "late", label: "Late", kind: "paper", year: 2022 },
        { id: "early", label: "Early", kind: "paper", year: 2016 },
        { id: "middle", label: "Middle", kind: "method", year: 2019 },
        { id: "undated", label: "Undated", kind: "dataset", year: null },
      ],
      edges: [],
    });
    const result = timelineLayout(graph);
    const x = (i: number) => result.positions[i * 3]!;

    expect(x(1)).toBeLessThan(x(2));
    expect(x(2)).toBeLessThan(x(0));
    expect(x(3)).toBeLessThan(x(1));
    const labels = result.guides.flatMap((g) => (g.type === "ring" && g.label ? [g.label] : []));
    expect(labels).toContain("2016");
    expect(labels).toContain("2022");
    expect(labels).toContain("Undated");
  });

  it("frames its length and its breadth separately", () => {
    const result = timelineLayout(synthetic, {});
    let length = 0;
    let breadth = 0;
    for (let i = 0; i < synthetic.ids.length; i += 1) {
      const [x, y, z] = point(result.positions, i);
      length = Math.max(length, Math.abs(x));
      breadth = Math.max(breadth, Math.hypot(y, z));
    }

    expect(result.framing).toBeGreaterThanOrEqual(length);
    expect(result.breadth).toBeGreaterThanOrEqual(breadth);
  });

  it("keeps each kind family at its own angle", () => {
    const graph = toLayoutGraph({
      nodes: [
        { id: "p", label: "P", kind: "paper", year: 2020 },
        { id: "m", label: "M", kind: "method", year: 2020 },
      ],
      edges: [],
    });
    const result = timelineLayout(graph);
    const angle = (i: number) =>
      Math.atan2(result.positions[i * 3 + 2]!, result.positions[i * 3 + 1]!);

    expect(Math.abs(angle(0) - angle(1))).toBeGreaterThan(0.5);
  });
});

describe("semanticLayout", () => {
  const graph = toLayoutGraph({
    nodes: [
      { id: "a", label: "A", kind: "paper" },
      { id: "b", label: "B", kind: "paper" },
      { id: "c", label: "C", kind: "paper" },
      { id: "m", label: "M", kind: "method" },
      { id: "lost", label: "Lost", kind: "task" },
    ],
    edges: [
      { id: "1", source: "a", target: "m", predicate: "PROPOSES" },
      { id: "2", source: "b", target: "m", predicate: "PROPOSES" },
    ],
  });
  const anchors = new Map<string, Vec3>([
    ["a", [100, 0, 0]],
    ["b", [300, 0, 0]],
    ["c", [200, 600, 0]],
  ]);

  it("centres and scales the given positions, keeping their arrangement", () => {
    const result = semanticLayout(graph, { anchors });
    const [ax] = point(result.positions, 0);
    const [bx] = point(result.positions, 1);
    const [, cy] = point(result.positions, 2);

    expect(ax).toBeLessThan(bx);
    expect(cy).toBeGreaterThan(0);
    const anchoredMax = Math.max(
      ...[0, 1, 2].map((i) => Math.hypot(...point(result.positions, i))),
    );
    expect(anchoredMax).toBeLessThan(targetRadius(5) * 1.2);
  });

  it("places an unpositioned node at the mean of its positioned neighbours", () => {
    const result = semanticLayout(graph, { anchors });
    const [ax, ay] = point(result.positions, 0);
    const [bx, by] = point(result.positions, 1);
    const [mx, my] = point(result.positions, 3);

    expect(mx).toBeCloseTo((ax + bx) / 2, 0);
    expect(my).toBeCloseTo((ay + by) / 2, 0);
  });

  it("puts a node with no positioned neighbour on the outer ring", () => {
    const result = semanticLayout(graph, { anchors });
    const anchoredMax = Math.max(
      ...[0, 1, 2].map((i) => Math.hypot(...point(result.positions, i))),
    );
    const [x, , z] = point(result.positions, 4);

    expect(Math.hypot(x, z)).toBeGreaterThan(anchoredMax);
  });

  it("uses the two strongest components in 2D", () => {
    const result = semanticLayout(graph, { anchors, dimensions: 2 });
    const [, , cz] = point(result.positions, 2);

    expect(cz).toBeGreaterThan(0);
  });
});
