/**
 * Graph data transfer objects consumed by the scene.
 *
 * These are a view of canonical records prepared by the API (a bounded neighbourhood, never the
 * whole corpus). Every node and edge keeps the ID of the canonical record it represents so the
 * interface can always open its evidence. Position in the scene carries no scientific meaning.
 */

export type SceneNodeKind = "paper" | "method" | "dataset" | "metric";

export interface SceneNode {
  /** ID of the canonical record, e.g. a paper or entity ID. */
  id: string;
  label: string;
  kind: SceneNodeKind;
}

export interface SceneEdge {
  /** ID of the canonical relationship or citation. */
  id: string;
  source: string;
  target: string;
  predicate: string;
}

export interface SceneGraph {
  nodes: readonly SceneNode[];
  edges: readonly SceneEdge[];
}

export type Vec3 = readonly [number, number, number];
