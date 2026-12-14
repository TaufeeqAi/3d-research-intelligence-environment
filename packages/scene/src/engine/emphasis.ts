import type { SceneHighlight } from "../types";
import type { SceneModel } from "./model";

/** Brightness of what is not in focus: low enough to recede, high enough to keep context. */
export const DIM_NODE = 0.16;
export const DIM_EDGE = 0.06;

export interface EmphasisInput {
  visibleNodeIds?: ReadonlySet<string> | null;
  visibleEdgeIds?: ReadonlySet<string> | null;
  selectedNodeId?: string | null;
  selectedEdgeId?: string | null;
  highlight?: SceneHighlight | null;
}

/**
 * What each node and edge should look like, as targets the runtime animates towards:
 * `visible` fades an element in or out (0..1), `level` dims what is out of focus (0..1),
 * `glow` lifts what is in focus (0..1).
 */
export interface EmphasisTargets {
  nodeVisible: Float32Array;
  nodeLevel: Float32Array;
  nodeGlow: Float32Array;
  edgeVisible: Float32Array;
  edgeLevel: Float32Array;
  visibleNodes: number;
  visibleEdges: number;
  /** Something is selected or highlighted, so the rest of the graph is dimmed. */
  focused: boolean;
}

/**
 * Focus, in order of precedence: a highlight (a traced path) lights its nodes and edges; a
 * selected node lights itself, its visible edges and their other ends; a selected edge lights
 * itself and its two ends. Hidden elements never light up, whatever is selected.
 */
export function computeEmphasis(model: SceneModel, input: EmphasisInput): EmphasisTargets {
  const n = model.nodeCount;
  const m = model.edgeCount;
  const nodeVisible = new Float32Array(n);
  const nodeLevel = new Float32Array(n);
  const nodeGlow = new Float32Array(n);
  const edgeVisible = new Float32Array(m);
  const edgeLevel = new Float32Array(m);

  const visibleNodeIds = input.visibleNodeIds ?? null;
  const visibleEdgeIds = input.visibleEdgeIds ?? null;
  let visibleNodes = 0;
  for (let i = 0; i < n; i += 1) {
    const visible = visibleNodeIds === null || visibleNodeIds.has(model.ids[i]!);
    nodeVisible[i] = visible ? 1 : 0;
    if (visible) visibleNodes += 1;
  }
  let visibleEdges = 0;
  for (let e = 0; e < m; e += 1) {
    const visible =
      nodeVisible[model.edgeSource[e]!] === 1 &&
      nodeVisible[model.edgeTarget[e]!] === 1 &&
      (visibleEdgeIds === null || visibleEdgeIds.has(model.edgeIds[e]!));
    edgeVisible[e] = visible ? 1 : 0;
    if (visible) visibleEdges += 1;
  }

  const litNodes = new Uint8Array(n);
  const litEdges = new Uint8Array(m);
  let focused = false;

  const highlight = input.highlight;
  const selectedNode =
    input.selectedNodeId != null ? (model.index.get(input.selectedNodeId) ?? -1) : -1;
  const selectedEdge =
    input.selectedEdgeId != null ? (model.edgeIndex.get(input.selectedEdgeId) ?? -1) : -1;

  if (highlight && (highlight.nodeIds.size > 0 || highlight.edgeIds.size > 0)) {
    focused = true;
    for (const id of highlight.nodeIds) {
      const i = model.index.get(id);
      if (i !== undefined && nodeVisible[i]) {
        litNodes[i] = 1;
        nodeGlow[i] = 0.7;
      }
    }
    for (const id of highlight.edgeIds) {
      const e = model.edgeIndex.get(id);
      if (e !== undefined && edgeVisible[e]) litEdges[e] = 1;
    }
  } else if (selectedEdge >= 0 && edgeVisible[selectedEdge]) {
    // A chosen link wins over the node it was chosen from, as it does in the inspector.
    focused = true;
    litEdges[selectedEdge] = 1;
    for (const end of [model.edgeSource[selectedEdge]!, model.edgeTarget[selectedEdge]!]) {
      litNodes[end] = 1;
      nodeGlow[end] = 0.8;
    }
  } else if (selectedNode >= 0 && nodeVisible[selectedNode]) {
    focused = true;
    litNodes[selectedNode] = 1;
    nodeGlow[selectedNode] = 1;
    for (
      let k = model.incidentOffsets[selectedNode]!;
      k < model.incidentOffsets[selectedNode + 1]!;
      k += 1
    ) {
      const e = model.incident[k]!;
      if (!edgeVisible[e]) continue;
      litEdges[e] = 1;
      const other =
        model.edgeSource[e] === selectedNode ? model.edgeTarget[e]! : model.edgeSource[e]!;
      litNodes[other] = 1;
      nodeGlow[other] = Math.max(nodeGlow[other]!, 0.3);
    }
  }

  for (let i = 0; i < n; i += 1) nodeLevel[i] = !focused || litNodes[i] ? 1 : DIM_NODE;
  for (let e = 0; e < m; e += 1) edgeLevel[e] = !focused || litEdges[e] ? 1 : DIM_EDGE;
  // The selected node keeps its glow under a highlight, so the user never loses it.
  if (focused && selectedNode >= 0 && nodeVisible[selectedNode]) {
    nodeGlow[selectedNode] = Math.max(nodeGlow[selectedNode]!, 0.6);
    nodeLevel[selectedNode] = 1;
  }

  return {
    nodeVisible,
    nodeLevel,
    nodeGlow,
    edgeVisible,
    edgeLevel,
    visibleNodes,
    visibleEdges,
    focused,
  };
}

export interface LabelInput {
  emphasis: EmphasisTargets;
  /** Node indices by degree, highest first. */
  ranking: Uint32Array;
  selected: number;
  hovered: number;
  highlighted: readonly number[];
  limit: number;
}

/**
 * Which nodes get a label: the selected and hovered ones, a traced path, then the best
 * connected visible nodes until the budget runs out. Hidden nodes are never labelled, and
 * dimmed ones only when they are part of the focus.
 */
export function pickLabels(input: LabelInput): number[] {
  const { emphasis, ranking, limit } = input;
  const chosen: number[] = [];
  const taken = new Set<number>();
  const add = (i: number) => {
    if (i < 0 || taken.has(i) || !emphasis.nodeVisible[i]) return;
    taken.add(i);
    chosen.push(i);
  };
  add(input.selected);
  add(input.hovered);
  for (const i of input.highlighted) add(i);
  // Lit neighbours of a selection come before unrelated hubs.
  if (emphasis.focused) {
    for (const i of ranking) {
      if (chosen.length >= limit) break;
      if (emphasis.nodeLevel[i] === 1) add(i);
    }
  } else {
    for (const i of ranking) {
      if (chosen.length >= limit) break;
      add(i);
    }
  }
  return chosen;
}
