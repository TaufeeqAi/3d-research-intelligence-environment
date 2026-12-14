import { Matrix4, PerspectiveCamera } from "three";
import { describe, expect, it } from "vitest";

import type { SceneGraph } from "../types";
import {
  DIM_EDGE as DIM_EDGE_VALUE,
  DIM_NODE as DIM_NODE_VALUE,
  computeEmphasis,
  pickLabels,
} from "./emphasis";
import { buildSceneModel, nodeRadius, rankByDegree } from "./model";
import { pickEdge, pickNode } from "./picking";
import { SceneRuntime } from "./runtime";

const graph: SceneGraph = {
  nodes: [
    { id: "p1", label: "Paper one", kind: "paper", year: 2020, degree: 12 },
    { id: "p2", label: "Paper two", kind: "paper", year: 2021 },
    { id: "m", label: "Method", kind: "method" },
    { id: "d", label: "Dataset", kind: "dataset", flagged: true },
  ],
  edges: [
    { id: "e1", source: "p1", target: "m", predicate: "PROPOSES", review: "accepted" },
    { id: "e2", source: "p2", target: "m", predicate: "EXTENDS" },
    { id: "e3", source: "p2", target: "d", predicate: "USES_DATASET", review: "disputed" },
    { id: "bad", source: "p2", target: "ghost", predicate: "CITES" },
    { id: "loop", source: "m", target: "m", predicate: "RELATED_TO" },
  ],
};

const model = buildSceneModel(graph);
// Levels are stored as 32-bit floats.
const DIM_NODE = Math.fround(DIM_NODE_VALUE);
const DIM_EDGE = Math.fround(DIM_EDGE_VALUE);

describe("buildSceneModel", () => {
  it("keeps only drawable edges and indexes them", () => {
    expect(model.edgeIds).toEqual(["e1", "e2", "e3"]);
    expect(model.edgeIndex.get("e3")).toBe(2);
    expect(model.treatments).toEqual(["accepted", "proposed", "disputed"]);
  });

  it("uses the given degree, else counts it, and sizes nodes by it", () => {
    expect(model.degrees[0]).toBe(12);
    expect(model.degrees[2]).toBe(2);
    expect(model.radii[0]).toBeCloseTo(nodeRadius("paper", 12));
    expect(nodeRadius("paper", 100)).toBeGreaterThan(nodeRadius("paper", 1));
  });

  it("lists the edges at each node", () => {
    const at = (i: number) =>
      Array.from(model.incident.subarray(model.incidentOffsets[i], model.incidentOffsets[i + 1]));
    expect(at(2).sort()).toEqual([0, 1]);
    expect(at(3)).toEqual([2]);
  });

  it("ranks nodes by degree, ties by id", () => {
    expect(Array.from(rankByDegree(model))[0]).toBe(0);
  });
});

describe("computeEmphasis", () => {
  it("lights nothing in particular when nothing is selected", () => {
    const targets = computeEmphasis(model, {});

    expect(targets.focused).toBe(false);
    expect(Array.from(targets.nodeLevel)).toEqual([1, 1, 1, 1]);
    expect(targets.visibleNodes).toBe(4);
    expect(targets.visibleEdges).toBe(3);
  });

  it("lights a selected node, its edges and its neighbours, and dims the rest", () => {
    const targets = computeEmphasis(model, { selectedNodeId: "m" });

    expect(Array.from(targets.nodeLevel)).toEqual([1, 1, 1, DIM_NODE]);
    expect(Array.from(targets.edgeLevel)).toEqual([1, 1, DIM_EDGE]);
    expect(targets.nodeGlow[2]).toBe(1);
  });

  it("hides edges whose ends are hidden, and never lights hidden elements", () => {
    const targets = computeEmphasis(model, {
      visibleNodeIds: new Set(["p1", "p2", "m"]),
      selectedNodeId: "p2",
    });

    expect(targets.nodeVisible[3]).toBe(0);
    expect(targets.edgeVisible[2]).toBe(0);
    expect(targets.visibleEdges).toBe(2);
    expect(targets.nodeLevel[2]).toBe(1);
  });

  it("lets a highlighted path take precedence over the selection", () => {
    const targets = computeEmphasis(model, {
      selectedNodeId: "d",
      highlight: { nodeIds: new Set(["p1", "m"]), edgeIds: new Set(["e1"]) },
    });

    expect(targets.edgeLevel[0]).toBe(1);
    expect(targets.edgeLevel[2]).toBe(DIM_EDGE);
    // The selection itself stays visible under a highlight.
    expect(targets.nodeLevel[3]).toBe(1);
  });

  it("lights both ends of a selected edge", () => {
    const targets = computeEmphasis(model, { selectedEdgeId: "e3" });

    expect(Array.from(targets.nodeLevel)).toEqual([DIM_NODE, 1, DIM_NODE, 1]);
  });

  it("lights a link chosen from a selected node, as the inspector shows it", () => {
    // Method is selected and the link Paper two -> Dataset, not one of its own, is chosen.
    const targets = computeEmphasis(model, { selectedNodeId: "m", selectedEdgeId: "e3" });

    expect(Array.from(targets.edgeLevel)).toEqual([DIM_EDGE, DIM_EDGE, 1]);
    // The selected node keeps its place, lit beside the chosen link.
    expect(Array.from(targets.nodeLevel)).toEqual([DIM_NODE, 1, 1, 1]);
  });
});

describe("pickLabels", () => {
  it("labels the selection and hover first, then hubs, within the budget", () => {
    const emphasis = computeEmphasis(model, {});
    const labels = pickLabels({
      emphasis,
      ranking: rankByDegree(model),
      selected: 3,
      hovered: 1,
      highlighted: [],
      limit: 3,
    });

    expect(labels).toEqual([3, 1, 0]);
  });

  it("never labels a hidden node", () => {
    const emphasis = computeEmphasis(model, { visibleNodeIds: new Set(["p1"]) });
    const labels = pickLabels({
      emphasis,
      ranking: rankByDegree(model),
      selected: 2,
      hovered: -1,
      highlighted: [],
      limit: 10,
    });

    expect(labels).toEqual([0]);
  });
});

describe("SceneRuntime", () => {
  it("tweens to a new layout and reports when it settles", () => {
    const runtime = new SceneRuntime();
    runtime.reset(model, new Float32Array(12));
    const target = Float32Array.from({ length: 12 }, (_, i) => i);
    runtime.setLayout(target, true);
    const settled = runtime.settledVersion;
    for (let i = 0; i < 40; i += 1) runtime.step(0.05);

    expect(Array.from(runtime.positions)).toEqual(Array.from(target));
    expect(runtime.settledVersion).toBeGreaterThan(settled);
    expect(runtime.moving).toBe(false);
  });

  it("fades emphasis in over time, or at once when not animated", () => {
    const runtime = new SceneRuntime();
    runtime.reset(model, new Float32Array(12));
    runtime.setEmphasis(computeEmphasis(model, {}), true);
    runtime.step(0.016);
    expect(runtime.nodeVisible[0]).toBeGreaterThan(0);
    expect(runtime.nodeVisible[0]).toBeLessThan(1);
    for (let i = 0; i < 60; i += 1) runtime.step(0.05);
    expect(runtime.nodeVisible[0]).toBe(1);

    runtime.setEmphasis(computeEmphasis(model, { visibleNodeIds: new Set() }), false);
    expect(runtime.nodeVisible[0]).toBe(0);
  });

  it("keeps nodes in place across a graph refresh", () => {
    const runtime = new SceneRuntime();
    runtime.reset(model, new Float32Array(12));
    runtime.setLayout(
      Float32Array.from({ length: 12 }, (_, i) => i + 1),
      false,
    );
    const next = buildSceneModel({ ...graph, nodes: [graph.nodes[2]!, graph.nodes[0]!] });
    runtime.reset(next, new Float32Array(6), model);

    expect(Array.from(runtime.positions)).toEqual([7, 8, 9, 1, 2, 3]);
  });
});

describe("picking", () => {
  const camera = new PerspectiveCamera(50, 1, 0.1, 1000);
  camera.position.set(0, 0, 50);
  camera.lookAt(0, 0, 0);
  camera.updateMatrixWorld();
  camera.updateProjectionMatrix();
  const viewProjection = new Matrix4().multiplyMatrices(
    camera.projectionMatrix,
    camera.matrixWorldInverse,
  );
  const viewport = { width: 800, height: 800 };
  const runtime = new SceneRuntime();
  runtime.reset(model, Float32Array.from([-10, 0, 0, 10, 0, 0, 0, 10, 0, 0, -10, 0]));
  runtime.setEmphasis(computeEmphasis(model, {}), false);
  const scale = camera.projectionMatrix.elements[5]!;

  it("picks the node under the pointer, within a tolerance", () => {
    // Node 0 sits at x = -10: left of centre on screen.
    const centre = 400 - (10 / 50) * scale * 400;
    expect(pickNode(model, runtime, viewProjection, scale, viewport, centre, 400)).toBe(0);
    expect(pickNode(model, runtime, viewProjection, scale, viewport, centre + 12, 400)).toBe(0);
    expect(pickNode(model, runtime, viewProjection, scale, viewport, 400, 400)).toBe(-1);
  });

  it("skips hidden nodes", () => {
    const hidden = new SceneRuntime();
    hidden.reset(model, runtime.positions);
    hidden.setEmphasis(computeEmphasis(model, { visibleNodeIds: new Set(["p2"]) }), false);
    const centre = 400 - (10 / 50) * scale * 400;
    expect(pickNode(model, hidden, viewProjection, scale, viewport, centre, 400)).toBe(-1);
  });

  it("picks the edge nearest the pointer", () => {
    // e3 runs from p2 (10, 0, 0) to d (0, -10, 0): its midpoint is at (5, -5, 0).
    const x = 400 + (5 / 50) * scale * 400;
    const y = 400 + (5 / 50) * scale * 400;
    expect(pickEdge(model, runtime, viewProjection, viewport, x, y)).toBe(2);
    expect(pickEdge(model, runtime, viewProjection, viewport, 20, 20)).toBe(-1);
  });
});
