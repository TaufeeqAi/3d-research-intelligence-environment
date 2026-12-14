import type { SceneLayoutMode } from "../types";
import type { LayoutOptions, LayoutResult } from "./common";
import type { LayoutGraph } from "./graph";

/** A layout to compute: everything is structured-cloneable, so it can cross into a worker. */
export interface LayoutJob {
  mode: SceneLayoutMode;
  graph: LayoutGraph;
  options: LayoutOptions;
}

export interface LayoutRequestMessage {
  id: number;
  job: LayoutJob;
}

export type LayoutResponseMessage =
  | { id: number; ok: true; result: LayoutResult; durationMs: number }
  | { id: number; ok: false; error: string };
