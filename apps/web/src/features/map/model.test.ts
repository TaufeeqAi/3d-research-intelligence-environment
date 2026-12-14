import { describe, expect, it } from "vitest";

import { graphScene, sceneEdge, sceneNode } from "../../test/fixtures";
import {
  ALPHA,
  BETA,
  BROAD,
  CITES,
  COMPARES,
  DELTA,
  FINE_A,
  FINE_B,
  GAMMA,
  MENTIONS,
  OMEGA,
  PROPOSES,
  USES,
  testScene,
} from "../../test/mapScene";
import {
  communityLevels,
  defaultLevel,
  mergeScenes,
  otherEnd,
  reviewState,
  toMapGraph,
} from "./model";

describe("reviewState", () => {
  it("reads verified statements as accepted", () => {
    expect(reviewState(sceneEdge({ review_statuses: { machine_verified: 2 } }))).toBe("accepted");
    expect(
      reviewState(sceneEdge({ review_statuses: { machine_verified: 1, human_verified: 3 } })),
    ).toBe("accepted");
  });

  it("is mixed when the statements behind an edge disagree", () => {
    expect(reviewState(sceneEdge({ review_statuses: { proposed: 1, disputed: 1 } }))).toBe("mixed");
  });

  it("keeps a single state as it is", () => {
    expect(reviewState(sceneEdge({ review_statuses: { proposed: 3 } }))).toBe("proposed");
    expect(reviewState(sceneEdge({ review_statuses: { disputed: 1 } }))).toBe("disputed");
    expect(reviewState(sceneEdge({ review_statuses: { rejected: 1 } }))).toBe("rejected");
  });

  it("ignores statuses counted zero times", () => {
    expect(reviewState(sceneEdge({ review_statuses: { proposed: 2, disputed: 0 } }))).toBe(
      "proposed",
    );
    expect(reviewState(sceneEdge({ review_statuses: {} }))).toBeNull();
  });

  it("gives a structural edge no review state: it restates a record", () => {
    expect(
      reviewState(sceneEdge({ structural: true, review_statuses: { proposed: 1 } })),
    ).toBeNull();
  });
});

describe("community levels", () => {
  it("lists the levels present, broadest first, and defaults to the finest", () => {
    const { communities } = testScene();
    expect(communityLevels(communities)).toEqual([0, 1]);
    expect(defaultLevel(communities)).toBe(1);
    expect(defaultLevel([])).toBeNull();
  });
});

describe("toMapGraph", () => {
  it("draws each node with its first year, degree, retraction flag and group", () => {
    const graph = toMapGraph(testScene(), 1);
    expect(graph.sceneNodes.get(ALPHA)).toEqual({
      id: ALPHA,
      label: "Alpha world model",
      kind: "paper",
      year: 2020,
      group: FINE_A,
      degree: 3,
      flagged: false,
    });
    expect(graph.sceneNodes.get(BETA)?.flagged).toBe(true);
    // The dataset has no year of its own; it is placed by the first paper that names it.
    expect(graph.sceneNodes.get(DELTA)?.year).toBe(2021);
    expect(graph.sceneNodes.get(GAMMA)?.group).toBe(FINE_B);
    expect(graph.sceneNodes.get(OMEGA)?.group).toBeNull();
  });

  it("groups by the chosen level, and only by communities with members", () => {
    const fine = toMapGraph(testScene(), 1);
    expect(fine.scene.groups).toEqual([
      { id: FINE_A, label: "Video", size: 2 },
      { id: FINE_B, label: "Methods", size: 2 },
    ]);
    const broad = toMapGraph(testScene(), 0);
    expect(broad.scene.groups).toEqual([{ id: BROAD, label: "World models", size: 4 }]);
    expect(broad.sceneNodes.get(ALPHA)?.group).toBe(BROAD);
    const none = toMapGraph(testScene(), null);
    expect(none.scene.groups).toEqual([]);
    expect(none.sceneNodes.get(ALPHA)?.group).toBeNull();
  });

  it("carries each edge's review state and evidence count", () => {
    const graph = toMapGraph(testScene(), 1);
    expect(graph.sceneEdges.get(CITES)).toMatchObject({ review: "accepted", evidenceCount: 1 });
    expect(graph.sceneEdges.get(USES)?.review).toBe("mixed");
    expect(graph.sceneEdges.get(MENTIONS)).toMatchObject({ structural: true, review: null });
    expect(graph.sceneEdges.get(COMPARES)?.review).toBe("rejected");
  });

  it("indexes the edges at each node in the order the API sent them", () => {
    const graph = toMapGraph(testScene(), 1);
    expect(graph.incident.get(ALPHA)).toEqual([CITES, PROPOSES, MENTIONS]);
    expect(graph.incident.get(DELTA)).toEqual([USES, MENTIONS, COMPARES]);
    expect(graph.incident.get(OMEGA)).toBeUndefined();
  });

  it("drops an edge whose end is not in the slice", () => {
    const scene = graphScene({
      nodes: [sceneNode({ id: ALPHA })],
      edges: [sceneEdge({ id: CITES, source: ALPHA, target: BETA })],
    });
    const graph = toMapGraph(scene, null);
    expect(graph.scene.edges).toEqual([]);
    expect(graph.edges.size).toBe(0);
  });
});

describe("mergeScenes", () => {
  it("returns the base unchanged when nothing was added", () => {
    const base = testScene();
    expect(mergeScenes(base, [])).toBe(base);
  });

  it("adds the nodes, edges and communities of a neighbourhood once each", () => {
    const base = graphScene({
      nodes: [sceneNode({ id: ALPHA, label: "Alpha" })],
      truncated: true,
      total_nodes: 40,
    });
    const extra = graphScene({
      nodes: [sceneNode({ id: ALPHA, label: "Alpha (again)" }), sceneNode({ id: BETA })],
      edges: [sceneEdge({ id: CITES, source: ALPHA, target: BETA })],
      focus_node_id: ALPHA,
      total_nodes: 2,
    });
    const merged = mergeScenes(base, [extra, extra]);
    expect(merged.nodes.map((node) => node.id)).toEqual([ALPHA, BETA]);
    expect(merged.nodes[0]?.label).toBe("Alpha");
    expect(merged.edges.map((edge) => edge.id)).toEqual([CITES]);
    // The base decides how large the graph is and whether the map is cut short.
    expect(merged.truncated).toBe(true);
    expect(merged.total_nodes).toBe(40);
    expect(merged.focus_node_id).toBeNull();
  });
});

describe("otherEnd", () => {
  it("returns the end that is not the given node", () => {
    expect(otherEnd({ source: ALPHA, target: BETA }, ALPHA)).toBe(BETA);
    expect(otherEnd({ source: ALPHA, target: BETA }, BETA)).toBe(ALPHA);
  });
});
