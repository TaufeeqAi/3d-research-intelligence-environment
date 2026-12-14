import { describe, expect, it } from "vitest";

import { generateSyntheticGraph } from "./synthetic";

describe("generateSyntheticGraph", () => {
  const graph = generateSyntheticGraph({ nodes: 1000, edgesPerNode: 3, groups: 8, seed: 4 });

  it("makes the requested number of nodes and about the requested number of edges", () => {
    expect(graph.nodes).toHaveLength(1000);
    expect(graph.edges.length).toBeGreaterThan(2500);
    expect(graph.edges.length).toBeLessThanOrEqual(3000);
    expect(graph.groups).toHaveLength(8);
  });

  it("is deterministic for a seed and differs across seeds", () => {
    const again = generateSyntheticGraph({ nodes: 1000, edgesPerNode: 3, groups: 8, seed: 4 });
    const other = generateSyntheticGraph({ nodes: 1000, edgesPerNode: 3, groups: 8, seed: 5 });

    expect(again).toEqual(graph);
    expect(other.edges).not.toEqual(graph.edges);
  });

  it("produces a valid graph: unique ids, known endpoints, no loops or duplicates", () => {
    const ids = new Set(graph.nodes.map((n) => n.id));
    expect(ids.size).toBe(graph.nodes.length);
    expect(new Set(graph.edges.map((e) => e.id)).size).toBe(graph.edges.length);
    const pairs = new Set<string>();
    for (const edge of graph.edges) {
      expect(ids.has(edge.source) && ids.has(edge.target)).toBe(true);
      expect(edge.source).not.toBe(edge.target);
      const key = [edge.source, edge.target].sort().join("|");
      expect(pairs.has(key)).toBe(false);
      pairs.add(key);
    }
  });

  it("reports degrees and group sizes that match the graph", () => {
    const degree = new Map<string, number>();
    for (const edge of graph.edges) {
      degree.set(edge.source, (degree.get(edge.source) ?? 0) + 1);
      degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
    }
    for (const node of graph.nodes) expect(node.degree).toBe(degree.get(node.id) ?? 0);
    for (const group of graph.groups ?? []) {
      expect(group.size).toBe(graph.nodes.filter((n) => n.group === group.id).length);
    }
  });

  it("says it is synthetic in every label", () => {
    expect(graph.nodes.every((n) => n.label.startsWith("Synthetic"))).toBe(true);
  });

  it("handles tiny graphs", () => {
    expect(generateSyntheticGraph({ nodes: 0 }).nodes).toHaveLength(0);
    expect(generateSyntheticGraph({ nodes: 1 }).edges).toHaveLength(0);
  });
});
