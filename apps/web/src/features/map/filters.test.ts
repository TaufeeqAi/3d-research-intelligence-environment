import { describe, expect, it } from "vitest";

import {
  ALPHA,
  BETA,
  CITES,
  COMPARES,
  DELTA,
  GAMMA,
  MENTIONS,
  OMEGA,
  PROPOSES,
  USES,
  testScene,
} from "../../test/mapScene";
import { NO_FILTERS, facets, toggleInSet, visibleSets, type MapFilters } from "./filters";
import { toMapGraph } from "./model";

const graph = toMapGraph(testScene(), 1);

function visible(filters: Partial<MapFilters>) {
  const sets = visibleSets(graph, { ...NO_FILTERS, ...filters });
  return {
    nodes: sets.nodeIds ? [...sets.nodeIds].sort() : null,
    edges: sets.edgeIds ? [...sets.edgeIds].sort() : null,
    nodeCount: sets.nodeCount,
    edgeCount: sets.edgeCount,
  };
}

describe("visibleSets", () => {
  it("returns no sets when nothing is hidden, so the engine skips the work", () => {
    expect(visible({})).toEqual({ nodes: null, edges: null, nodeCount: 5, edgeCount: 5 });
  });

  it("hides nodes of unchecked kinds, and the edges that touch them", () => {
    const result = visible({ kinds: new Set(["paper"]) });
    expect(result.nodes).toEqual([ALPHA, BETA, OMEGA].sort());
    expect(result.edges).toEqual([CITES]);
  });

  it("never hides an undated node with a year range", () => {
    const result = visible({ yearFrom: 2021, yearTo: 2022 });
    // Alpha (2020) and Omega (2019) fall outside; Gamma has no year and stays.
    expect(result.nodes).toEqual([BETA, DELTA, GAMMA].sort());
    expect(result.edges).toEqual([USES, COMPARES].sort());
  });

  it("keeps nodes with at least the minimum number of links", () => {
    expect(visible({ minDegree: 3 }).nodes).toEqual([ALPHA, DELTA].sort());
  });

  it("matches label text case-insensitively", () => {
    expect(visible({ text: "  WORLD " }).nodes).toEqual([ALPHA]);
  });

  it("hides edges of unchecked families", () => {
    // The rail never puts "structural" in the set: structural links have their own switch.
    const result = visible({ families: new Set(["citation"] as const) });
    expect(result.edges).toEqual([CITES, MENTIONS].sort());
    expect(result.nodeCount).toBe(5);
  });

  it("keeps structural links when a family is unchecked, and hides them by their switch", () => {
    const families = new Set(["lineage", "evaluation"] as const);
    expect(visible({ families }).edges).toContain(MENTIONS);
    expect(visible({ families, structural: false }).edges).not.toContain(MENTIONS);
  });

  it("shows structural edges by the toggle alone", () => {
    expect(visible({ structural: false }).edges).not.toContain(MENTIONS);
    // A review filter says nothing about structural edges, which are never reviewed.
    expect(visible({ review: new Set(["accepted"] as const) }).edges).toEqual(
      [CITES, MENTIONS].sort(),
    );
  });

  it("hides rejected statements whenever a review filter is set", () => {
    const result = visible({ review: new Set(["proposed", "mixed", "disputed"] as const) });
    expect(result.edges).toEqual([PROPOSES, USES, MENTIONS].sort());
    expect(result.edges).not.toContain(COMPARES);
  });
});

describe("facets", () => {
  it("counts what the loaded graph holds, kinds in legend order", () => {
    const result = facets(graph);
    expect(result.kinds).toEqual([
      { kind: "paper", count: 3 },
      { kind: "method", count: 1 },
      { kind: "dataset", count: 1 },
    ]);
    expect(result.families).toEqual([
      { id: "citation", count: 1 },
      { id: "lineage", count: 2 },
      { id: "evaluation", count: 1 },
      { id: "structural", count: 1 },
    ]);
    expect(result.review).toEqual({ accepted: 1, proposed: 1, disputed: 0, mixed: 1 });
    expect(result.structural).toBe(1);
    expect(result.years).toEqual({ min: 2019, max: 2022 });
    expect(result.maxDegree).toBe(3);
  });
});

describe("toggleInSet", () => {
  const all = ["a", "b", "c"] as const;

  it("starts from everything when nothing was chosen", () => {
    expect([...(toggleInSet(null, "b", all) ?? [])]).toEqual(["a", "c"]);
  });

  it("goes back to null once every value is chosen again", () => {
    expect(toggleInSet(new Set(["a", "c"]), "b", all)).toBeNull();
  });
});
