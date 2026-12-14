import type { SceneGraph, SceneNodeKind } from "../types";

/**
 * The part of a scene graph a layout needs, in flat arrays: cheap to copy into a worker and
 * free of labels and other text the layout has no business reading.
 */
export interface LayoutGraph {
  ids: readonly string[];
  kinds: readonly SceneNodeKind[];
  /** NaN when the node has no year. */
  years: Float64Array;
  /** Index into `groupIds`, or -1 for an ungrouped node. */
  groups: Int32Array;
  groupIds: readonly string[];
  degrees: Float32Array;
  /** Endpoints of each usable edge (both ends present, not a loop), as node indices. */
  edgeSource: Uint32Array;
  edgeTarget: Uint32Array;
}

export function toLayoutGraph(graph: SceneGraph): LayoutGraph {
  const count = graph.nodes.length;
  const index = new Map<string, number>();
  const ids: string[] = new Array<string>(count);
  const kinds: SceneNodeKind[] = new Array<SceneNodeKind>(count);
  const years = new Float64Array(count);
  const groups = new Int32Array(count);
  const degrees = new Float32Array(count);

  // Group indices follow sorted ids, so the same communities land in the same places whatever
  // order the API lists the nodes in.
  const groupIds = [
    ...new Set(graph.nodes.map((n) => n.group).filter((g): g is string => !!g)),
  ].sort();
  const groupIndex = new Map(groupIds.map((id, i) => [id, i]));

  graph.nodes.forEach((node, i) => {
    index.set(node.id, i);
    ids[i] = node.id;
    kinds[i] = node.kind;
    years[i] = typeof node.year === "number" && Number.isFinite(node.year) ? node.year : NaN;
    groups[i] = node.group ? (groupIndex.get(node.group) ?? -1) : -1;
    degrees[i] = node.degree ?? 0;
  });

  const sources: number[] = [];
  const targets: number[] = [];
  for (const edge of graph.edges) {
    const s = index.get(edge.source);
    const t = index.get(edge.target);
    if (s === undefined || t === undefined || s === t) continue;
    sources.push(s);
    targets.push(t);
  }

  // A degree the caller did not give is counted from the edges at hand.
  const counted = new Float32Array(count);
  for (let e = 0; e < sources.length; e += 1) {
    counted[sources[e]!]! += 1;
    counted[targets[e]!]! += 1;
  }
  graph.nodes.forEach((node, i) => {
    if (node.degree === undefined) degrees[i] = counted[i]!;
  });

  return {
    ids,
    kinds,
    years,
    groups,
    groupIds,
    degrees,
    edgeSource: Uint32Array.from(sources),
    edgeTarget: Uint32Array.from(targets),
  };
}

/** Undirected adjacency in compressed rows: neighbours of i are list[offsets[i]..offsets[i+1]). */
export interface Adjacency {
  offsets: Uint32Array;
  neighbours: Uint32Array;
}

export function buildAdjacency(
  nodeCount: number,
  edgeSource: Uint32Array,
  edgeTarget: Uint32Array,
): Adjacency {
  const counts = new Uint32Array(nodeCount + 1);
  for (let e = 0; e < edgeSource.length; e += 1) {
    counts[edgeSource[e]! + 1]! += 1;
    counts[edgeTarget[e]! + 1]! += 1;
  }
  for (let i = 0; i < nodeCount; i += 1) counts[i + 1]! += counts[i]!;
  const offsets = counts.slice();
  const cursor = counts.slice(0, nodeCount);
  const neighbours = new Uint32Array(edgeSource.length * 2);
  for (let e = 0; e < edgeSource.length; e += 1) {
    const s = edgeSource[e]!;
    const t = edgeTarget[e]!;
    neighbours[cursor[s]!++] = t;
    neighbours[cursor[t]!++] = s;
  }
  return { offsets, neighbours };
}
