/**
 * The contract of the scene (ADR-003, ADR-028).
 *
 * The scene receives graph DTOs, emits interaction events and owns no scientific state: what
 * is shown, what is selected and what is filtered out are decided by the caller. Positions are
 * the one thing the scene computes, and they carry no meaning beyond the layout that made them
 * (nearness in the semantic layout is a projection of text vectors, never a finding).
 */

export type Vec3 = readonly [number, number, number];

/**
 * What a node stands for. Entities use their entity type; records of a paper use their record
 * type; `evidence` is an evidence span drawn by the evidence canvas.
 */
export type SceneNodeKind =
  | "paper"
  | "method"
  | "model"
  | "dataset"
  | "benchmark"
  | "metric"
  | "task"
  | "software"
  | "hardware"
  | "researcher"
  | "institution"
  | "venue"
  | "paper_version"
  | "experiment"
  | "result"
  | "claim"
  | "evidence";

/** The review state of the statements behind an edge; `mixed` when they disagree. */
export type SceneReviewState = "accepted" | "proposed" | "disputed" | "rejected" | "mixed";

export interface SceneNode {
  id: string;
  label: string;
  kind: SceneNodeKind;
  /** Publication year of a paper; for anything else, the earliest year of a paper it touches. */
  year?: number | null;
  /** The community the node belongs to at the level the caller groups by (galaxy layout). */
  group?: string | null;
  /** Edges at the node in the whole graph, not only the visible part; sizes the node. */
  degree?: number;
  /** Drawn with a warning ring, e.g. a retracted paper. */
  flagged?: boolean;
}

export interface SceneEdge {
  id: string;
  source: string;
  target: string;
  /** A predicate of the ontology, or a structural one (HAS_VERSION, MENTIONS, …). */
  predicate: string;
  /** Restates a record rather than making a scientific statement. */
  structural?: boolean;
  /** How many statements of the graph this edge stands for. */
  weight?: number;
  evidenceCount?: number;
  review?: SceneReviewState | null;
}

export interface SceneGroup {
  id: string;
  label: string;
  size: number;
}

export interface SceneGraph {
  nodes: readonly SceneNode[];
  edges: readonly SceneEdge[];
  /** Communities named by `SceneNode.group`. */
  groups?: readonly SceneGroup[];
}

/**
 * - `galaxy`: force layout with each community pulled towards its own region of space.
 * - `relations`: shells of hops around the focus node.
 * - `timeline`: a tunnel along the year axis.
 * - `semantic`: positions given by the caller in `anchors`; nodes without one sit at the mean
 *   of their anchored neighbours.
 */
export type SceneLayoutMode = "galaxy" | "relations" | "timeline" | "semantic";

export type SceneQuality = "high" | "balanced" | "low";

export interface SceneHighlight {
  nodeIds: ReadonlySet<string>;
  edgeIds: ReadonlySet<string>;
}

export interface SceneStats {
  /** Frames per second over the last second. */
  fps: number;
  /** Visible nodes and edges. */
  nodes: number;
  edges: number;
  quality: SceneQuality;
  drawCalls: number;
}

export type SceneLayoutState = "computing" | "ready";

/**
 * CSS pixels of the canvas the caller covers with its own panels. The camera centres the view
 * on the area left clear and frames layouts to fit it, while the canvas still runs under the
 * panels.
 */
export interface SceneInsets {
  top?: number;
  right?: number;
  bottom?: number;
  left?: number;
}

/** Commands the caller may give the scene through its ref. */
export interface SceneHandle {
  /** Moves the camera to frame a node (instant under reduced motion). */
  flyTo(nodeId: string): void;
  /** Frames every visible node. */
  resetView(): void;
  /** Positive zooms in, negative zooms out. */
  zoom(step: number): void;
}

export interface ResearchSceneProps {
  graph: SceneGraph;
  layout: SceneLayoutMode;
  /** 2 lays the graph on a plane and looks at it from above. */
  dimensions?: 2 | 3;
  /** Semantic layout: given positions, any scale (the scene normalises them). */
  anchors?: ReadonlyMap<string, Vec3> | null;
  /** Relations layout: the node at the centre; defaults to the selected node. */
  focusNodeId?: string | null;
  /** Nodes and edges to show; null shows all. Hidden ones fade out, the layout stays put. */
  visibleNodeIds?: ReadonlySet<string> | null;
  visibleEdgeIds?: ReadonlySet<string> | null;
  selectedNodeId?: string | null;
  selectedEdgeId?: string | null;
  /** A path or set to trace: lit, while everything else is dimmed. */
  highlight?: SceneHighlight | null;
  onSelectNode?: (nodeId: string | null) => void;
  onSelectEdge?: (edgeId: string | null) => void;
  onHoverNode?: (nodeId: string | null) => void;
  onLayoutState?: (state: SceneLayoutState) => void;
  /** Called about once a second. */
  onStats?: (stats: SceneStats) => void;
  /** No idle rotation, no flowing particles, no animated camera. */
  reducedMotion?: boolean;
  /** No bloom or glow, opaque edges, outlined nodes. */
  highContrast?: boolean;
  /** `auto` starts high and steps down while the frame rate stays low. */
  quality?: SceneQuality | "auto";
  /** Parts of the canvas under the caller's panels; the view centres on the rest. */
  viewInsets?: SceneInsets | null;
  /** Describes the view for assistive technology; the caller offers a table of the same data. */
  ariaLabel: string;
  className?: string;
}
