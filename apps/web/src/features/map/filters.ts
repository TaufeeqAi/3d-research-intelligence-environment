import type { SceneNodeKind } from "@research/scene";
import { EDGE_FAMILIES, KIND_ORDER, edgeFamily, type EdgeFamilyId } from "@research/scene/styles";

import type { MapGraph } from "./model";

/** Review states a person can filter by; rejected statements are not loaded by default. */
export const REVIEW_FILTERS = ["accepted", "proposed", "disputed", "mixed"] as const;
export type ReviewFilter = (typeof REVIEW_FILTERS)[number];

/**
 * What the map shows. Filters never move anything: they produce the sets of visible nodes and
 * edges, and the engine fades the rest out where it stands, so a person keeps their bearings.
 */
export interface MapFilters {
  /** Kinds shown; null shows every kind. */
  kinds: ReadonlySet<string> | null;
  /** Edge families shown; null shows every family. */
  families: ReadonlySet<EdgeFamilyId> | null;
  /** Review states of statements shown; null shows every state. */
  review: ReadonlySet<ReviewFilter> | null;
  /** Show edges that restate a record (mentions, results) rather than make a statement. */
  structural: boolean;
  yearFrom: number | null;
  yearTo: number | null;
  minDegree: number;
  /** Shows only nodes whose label contains this text (case-insensitive); empty shows all. */
  text: string;
}

export const NO_FILTERS: MapFilters = {
  kinds: null,
  families: null,
  review: null,
  structural: true,
  yearFrom: null,
  yearTo: null,
  minDegree: 0,
  text: "",
};

export interface VisibleSets {
  /** Null when everything is visible, so the engine can skip the work. */
  nodeIds: ReadonlySet<string> | null;
  edgeIds: ReadonlySet<string> | null;
  nodeCount: number;
  edgeCount: number;
}

export function visibleSets(graph: MapGraph, filters: MapFilters): VisibleSets {
  const text = filters.text.trim().toLowerCase();
  const nodeIds = new Set<string>();
  for (const node of graph.scene.nodes) {
    if (filters.kinds && !filters.kinds.has(node.kind)) continue;
    if ((node.degree ?? 0) < filters.minDegree) continue;
    // A node without a year is never hidden by a year range: the range says nothing about it.
    const year = node.year ?? null;
    if (year !== null && filters.yearFrom !== null && year < filters.yearFrom) continue;
    if (year !== null && filters.yearTo !== null && year > filters.yearTo) continue;
    if (text && !node.label.toLowerCase().includes(text)) continue;
    nodeIds.add(node.id);
  }

  const edgeIds = new Set<string>();
  for (const edge of graph.scene.edges) {
    if (!nodeIds.has(edge.source) || !nodeIds.has(edge.target)) continue;
    if (edge.structural) {
      // Links that restate a record have their own switch; families and review states speak
      // of statements only.
      if (!filters.structural) continue;
    } else {
      if (filters.families && !filters.families.has(edgeFamily(edge.predicate))) continue;
      if (filters.review) {
        const state = edge.review ?? "proposed";
        if (state === "rejected" || !filters.review.has(state)) continue;
      }
    }
    edgeIds.add(edge.id);
  }

  const all =
    nodeIds.size === graph.scene.nodes.length && edgeIds.size === graph.scene.edges.length;
  return {
    nodeIds: all ? null : nodeIds,
    edgeIds: all ? null : edgeIds,
    nodeCount: nodeIds.size,
    edgeCount: edgeIds.size,
  };
}

export interface Facets {
  /** Kinds present, in legend order, with how many nodes each has. */
  kinds: { kind: SceneNodeKind; count: number }[];
  families: { id: EdgeFamilyId; count: number }[];
  review: Record<ReviewFilter, number>;
  structural: number;
  years: { min: number; max: number } | null;
  maxDegree: number;
}

/** What the loaded graph contains, for the filter controls and their counts. */
export function facets(graph: MapGraph): Facets {
  const kinds = new Map<string, number>();
  let min = Infinity;
  let max = -Infinity;
  let maxDegree = 0;
  for (const node of graph.scene.nodes) {
    kinds.set(node.kind, (kinds.get(node.kind) ?? 0) + 1);
    if (node.year !== null && node.year !== undefined) {
      min = Math.min(min, node.year);
      max = Math.max(max, node.year);
    }
    maxDegree = Math.max(maxDegree, node.degree ?? 0);
  }
  const order = (kind: string) => {
    const index = KIND_ORDER.indexOf(kind as SceneNodeKind);
    return index === -1 ? KIND_ORDER.length : index;
  };

  const families = new Map<EdgeFamilyId, number>();
  const review: Record<ReviewFilter, number> = { accepted: 0, proposed: 0, disputed: 0, mixed: 0 };
  let structural = 0;
  for (const edge of graph.scene.edges) {
    const family = edgeFamily(edge.predicate);
    families.set(family, (families.get(family) ?? 0) + 1);
    if (edge.structural) structural += 1;
    else {
      const state = edge.review ?? "proposed";
      if (state !== "rejected") review[state] += 1;
    }
  }

  return {
    kinds: [...kinds.entries()]
      .sort(([a], [b]) => order(a) - order(b) || a.localeCompare(b))
      .map(([kind, count]) => ({ kind: kind as SceneNodeKind, count })),
    families: EDGE_FAMILIES.filter((family) => families.has(family.id)).map((family) => ({
      id: family.id,
      count: families.get(family.id) ?? 0,
    })),
    review,
    structural,
    years: Number.isFinite(min) ? { min, max } : null,
    maxDegree,
  };
}

/** Flips one value of a set filter, where null means "all of these". */
export function toggleInSet<T>(
  current: ReadonlySet<T> | null,
  value: T,
  all: readonly T[],
): ReadonlySet<T> | null {
  const next = new Set(current ?? all);
  if (next.has(value)) next.delete(value);
  else next.add(value);
  return all.every((item) => next.has(item)) ? null : next;
}
