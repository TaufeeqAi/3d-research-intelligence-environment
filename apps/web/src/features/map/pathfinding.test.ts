import { describe, expect, it } from "vitest";

import { shortestPath } from "./pathfinding";

//   a — b — c — d
//    \_______/      (a–c also joined, through e)
//   a — e — c
//   f            (alone)
const edges = [
  { id: "ab", source: "a", target: "b" },
  { id: "bc", source: "b", target: "c" },
  { id: "cd", source: "d", target: "c" },
  { id: "ae", source: "e", target: "a" },
  { id: "ec", source: "e", target: "c" },
];

describe("shortestPath", () => {
  it("follows edges in either direction", () => {
    expect(shortestPath(edges, null, null, "a", "d")).toEqual({
      nodeIds: ["a", "b", "c", "d"],
      edgeIds: ["ab", "bc", "cd"],
    });
    expect(shortestPath(edges, null, null, "d", "a")).toEqual({
      nodeIds: ["d", "c", "b", "a"],
      edgeIds: ["cd", "bc", "ab"],
    });
  });

  it("takes the first of equally short paths in edge order, every time", () => {
    const first = shortestPath(edges, null, null, "a", "c");
    expect(first?.nodeIds).toEqual(["a", "b", "c"]);
    expect(shortestPath([...edges], null, null, "a", "c")).toEqual(first);
  });

  it("goes around a hidden node", () => {
    const shown = new Set(["a", "c", "d", "e"]);
    expect(shortestPath(edges, shown, null, "a", "d")).toEqual({
      nodeIds: ["a", "e", "c", "d"],
      edgeIds: ["ae", "ec", "cd"],
    });
  });

  it("does not follow a hidden edge", () => {
    const shownEdges = new Set(["ab", "cd", "ae", "ec"]);
    expect(shortestPath(edges, null, shownEdges, "a", "c")?.edgeIds).toEqual(["ae", "ec"]);
  });

  it("finds nothing when an end is hidden or nothing joins them", () => {
    expect(shortestPath(edges, new Set(["a", "b"]), null, "a", "d")).toBeNull();
    expect(shortestPath(edges, null, null, "a", "f")).toBeNull();
    expect(shortestPath(edges, new Set(["a", "b", "d"]), null, "a", "d")).toBeNull();
  });

  it("is a single stop from a node to itself", () => {
    expect(shortestPath(edges, null, null, "b", "b")).toEqual({ nodeIds: ["b"], edgeIds: [] });
  });
});
