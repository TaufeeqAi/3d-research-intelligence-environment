import type { SceneLayoutMode } from "../types";
import type { LayoutOptions, LayoutResult } from "./common";
import { galaxyLayout } from "./galaxy";
import type { LayoutGraph } from "./graph";
import { relationsLayout } from "./relations";
import { semanticLayout } from "./semantic";
import { timelineLayout } from "./timeline";

export type { LayoutGuide, LayoutOptions, LayoutResult } from "./common";
export { fibonacciDirection, normalisePositions, targetRadius } from "./common";
export { galaxyIterations, galaxyLayout, seedLayout } from "./galaxy";
export { buildAdjacency, toLayoutGraph, type Adjacency, type LayoutGraph } from "./graph";
export { hopDistances, relationsLayout } from "./relations";
export { semanticLayout } from "./semantic";
export { timelineLayout, timelineSector } from "./timeline";

/** Runs the layout of a mode. Pure: the same graph and options always give the same result. */
export function computeLayout(
  mode: SceneLayoutMode,
  graph: LayoutGraph,
  options: LayoutOptions = {},
): LayoutResult {
  switch (mode) {
    case "galaxy":
      return galaxyLayout(graph, options);
    case "relations":
      return relationsLayout(graph, options);
    case "timeline":
      return timelineLayout(graph, options);
    case "semantic":
      return semanticLayout(graph, options);
  }
}
