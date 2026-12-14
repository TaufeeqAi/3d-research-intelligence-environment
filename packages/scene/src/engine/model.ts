import { Color } from "three";

import type { LayoutGraph } from "../layout/graph";
import {
  edgeFamily,
  edgeFamilyStyle,
  edgeTreatment,
  kindStyle,
  treatmentStyle,
  type EdgeTreatment,
  type SceneShape,
} from "../styles";
import type { SceneGraph, SceneNodeKind } from "../types";

/**
 * A scene graph indexed for drawing: flat arrays per node and per edge, colours converted to
 * the linear working space, and edges grouped by how they are drawn. Built once per graph; the
 * renderers only ever read it.
 */
export interface SceneModel {
  nodeCount: number;
  ids: readonly string[];
  index: ReadonlyMap<string, number>;
  labels: readonly string[];
  kinds: readonly SceneNodeKind[];
  years: readonly (number | null)[];
  shapes: readonly SceneShape[];
  /** Linear RGB, three per node. */
  colors: Float32Array;
  /** World-space radius of each node. */
  radii: Float32Array;
  degrees: Float32Array;
  flagged: Uint8Array;

  edgeCount: number;
  edgeIds: readonly string[];
  edgeIndex: ReadonlyMap<string, number>;
  edgeSource: Uint32Array;
  edgeTarget: Uint32Array;
  treatments: readonly EdgeTreatment[];
  /** Linear RGB, three per edge: family colour with the review tint and intensity applied. */
  edgeColors: Float32Array;
  edgeWeights: Float32Array;
  /** 1 when the edge makes a statement (not structural); only statements carry flow. */
  statements: Uint8Array;

  /** Edges at each node, compressed rows: incident[offsets[i]..offsets[i+1]). */
  incidentOffsets: Uint32Array;
  incident: Uint32Array;

  layoutGraph: LayoutGraph;
}

const scratch = new Color();
const tint = new Color();

function writeLinear(target: Float32Array, offset: number, hex: string) {
  scratch.set(hex);
  target[offset] = scratch.r;
  target[offset + 1] = scratch.g;
  target[offset + 2] = scratch.b;
}

/** Node radius: grows with the log of the degree, so hubs stand out without swallowing space. */
export function nodeRadius(kind: SceneNodeKind, degree: number): number {
  const base = 0.8 * kindStyle(kind).size;
  return base * Math.min(2.5, 0.85 + 0.38 * Math.log2(1 + Math.max(0, degree)));
}

export function buildSceneModel(graph: SceneGraph): SceneModel {
  const nodeCount = graph.nodes.length;
  const index = new Map<string, number>();
  const ids: string[] = [];
  const labels: string[] = [];
  const kinds: SceneNodeKind[] = [];
  const years: (number | null)[] = [];
  const shapes: SceneShape[] = [];
  const colors = new Float32Array(nodeCount * 3);
  const radii = new Float32Array(nodeCount);
  const degrees = new Float32Array(nodeCount);
  const flagged = new Uint8Array(nodeCount);
  const yearValues = new Float64Array(nodeCount);
  const groupsRaw: (string | null)[] = [];

  graph.nodes.forEach((node, i) => {
    index.set(node.id, i);
    ids.push(node.id);
    labels.push(node.label);
    kinds.push(node.kind);
    const year = typeof node.year === "number" && Number.isFinite(node.year) ? node.year : null;
    years.push(year);
    yearValues[i] = year ?? NaN;
    groupsRaw.push(node.group ?? null);
    const style = kindStyle(node.kind);
    shapes.push(style.shape);
    writeLinear(colors, i * 3, style.color);
    flagged[i] = node.flagged ? 1 : 0;
  });

  const edgeIds: string[] = [];
  const edgeIndex = new Map<string, number>();
  const sources: number[] = [];
  const targets: number[] = [];
  const treatments: EdgeTreatment[] = [];
  const weights: number[] = [];
  const statementFlags: number[] = [];
  for (const edge of graph.edges) {
    const s = index.get(edge.source);
    const t = index.get(edge.target);
    if (s === undefined || t === undefined || s === t) continue;
    edgeIndex.set(edge.id, edgeIds.length);
    edgeIds.push(edge.id);
    sources.push(s);
    targets.push(t);
    treatments.push(edgeTreatment(edge.structural, edge.review));
    weights.push(Math.max(1, edge.weight ?? 1));
    statementFlags.push(edge.structural ? 0 : 1);
  }
  const edgeCount = edgeIds.length;
  const edgeSource = Uint32Array.from(sources);
  const edgeTarget = Uint32Array.from(targets);

  const edgeColors = new Float32Array(edgeCount * 3);
  graph.edges.forEach((edge) => {
    const e = edgeIndex.get(edge.id);
    if (e === undefined) return;
    const family = edgeFamilyStyle(edgeFamily(edge.predicate));
    const style = treatmentStyle(treatments[e]!);
    scratch.set(family.color);
    if (style.tint) scratch.lerp(tint.set(style.tint), style.tintAmount);
    scratch.multiplyScalar(style.intensity);
    edgeColors[e * 3] = scratch.r;
    edgeColors[e * 3 + 1] = scratch.g;
    edgeColors[e * 3 + 2] = scratch.b;
  });

  // Degrees: the caller's (whole-graph) degree when given, else counted here.
  const counted = new Float32Array(nodeCount);
  const incidentCounts = new Uint32Array(nodeCount + 1);
  for (let e = 0; e < edgeCount; e += 1) {
    counted[edgeSource[e]!]! += 1;
    counted[edgeTarget[e]!]! += 1;
    incidentCounts[edgeSource[e]! + 1]! += 1;
    incidentCounts[edgeTarget[e]! + 1]! += 1;
  }
  for (let i = 0; i < nodeCount; i += 1) incidentCounts[i + 1]! += incidentCounts[i]!;
  const incidentOffsets = incidentCounts.slice();
  const cursor = incidentCounts.slice(0, nodeCount);
  const incident = new Uint32Array(edgeCount * 2);
  for (let e = 0; e < edgeCount; e += 1) {
    incident[cursor[edgeSource[e]!]!++] = e;
    incident[cursor[edgeTarget[e]!]!++] = e;
  }

  graph.nodes.forEach((node, i) => {
    degrees[i] = node.degree ?? counted[i]!;
    radii[i] = nodeRadius(node.kind, degrees[i]!);
  });

  const groupIds = [...new Set(groupsRaw.filter((g): g is string => !!g))].sort();
  const groupIndex = new Map(groupIds.map((id, i) => [id, i]));
  const groups = Int32Array.from(groupsRaw.map((g) => (g ? (groupIndex.get(g) ?? -1) : -1)));

  return {
    nodeCount,
    ids,
    index,
    labels,
    kinds,
    years,
    shapes,
    colors,
    radii,
    degrees,
    flagged,
    edgeCount,
    edgeIds,
    edgeIndex,
    edgeSource,
    edgeTarget,
    treatments,
    edgeColors,
    edgeWeights: Float32Array.from(weights),
    statements: Uint8Array.from(statementFlags),
    incidentOffsets,
    incident,
    layoutGraph: {
      ids,
      kinds,
      years: yearValues,
      groups,
      groupIds,
      degrees,
      edgeSource,
      edgeTarget,
    },
  };
}

/** Node indices ordered by degree, highest first; ties by id so the order is stable. */
export function rankByDegree(model: SceneModel): Uint32Array {
  const order = Array.from({ length: model.nodeCount }, (_, i) => i);
  order.sort(
    (a, b) => model.degrees[b]! - model.degrees[a]! || (model.ids[a]! < model.ids[b]! ? -1 : 1),
  );
  return Uint32Array.from(order);
}
