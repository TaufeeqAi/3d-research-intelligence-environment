import type {
  GraphScene,
  GraphSceneEdge,
  GraphSceneNode,
  SceneCommunity,
} from "@research/api-client";
import type {
  SceneEdge,
  SceneGraph,
  SceneGroup,
  SceneNode,
  SceneNodeKind,
  SceneReviewState,
} from "@research/scene";

/**
 * The scene read model of the API, shaped for the map: the graph the engine draws, plus
 * lookups back to the API records so every drawn node and edge can be explained.
 *
 * Nothing here decides scientific meaning. A review state is a summary of the statuses the API
 * counted, and a group is the community the GraphRAG index put the node in.
 */
export interface MapGraph {
  /** What the engine draws. Its identity changes only when the data or the grouping does. */
  scene: SceneGraph;
  nodes: ReadonlyMap<string, GraphSceneNode>;
  edges: ReadonlyMap<string, GraphSceneEdge>;
  sceneNodes: ReadonlyMap<string, SceneNode>;
  sceneEdges: ReadonlyMap<string, SceneEdge>;
  communities: ReadonlyMap<string, SceneCommunity>;
  /** Edge ids at each node, in the order the API listed the edges. */
  incident: ReadonlyMap<string, readonly string[]>;
  /** The community level nodes are grouped by, or null when the index has none. */
  level: number | null;
}

/** API review statuses read as the scene's line treatments: verified statements are accepted. */
const REVIEW_STATE: Record<string, SceneReviewState> = {
  proposed: "proposed",
  machine_verified: "accepted",
  human_verified: "accepted",
  disputed: "disputed",
  rejected: "rejected",
};

/**
 * One review state for the statements behind an edge: theirs when they agree, `mixed` when they
 * do not, and none for a structural edge, which restates a record and is never reviewed.
 */
export function reviewState(edge: GraphSceneEdge): SceneReviewState | null {
  if (edge.structural) return null;
  const states = new Set<SceneReviewState>();
  for (const [status, count] of Object.entries(edge.review_statuses)) {
    if (count > 0) states.add(REVIEW_STATE[status] ?? "proposed");
  }
  if (states.size === 0) return null;
  if (states.size > 1) return "mixed";
  return [...states][0] ?? null;
}

/** The community levels present, broadest (lowest) first. */
export function communityLevels(communities: readonly SceneCommunity[]): number[] {
  return [...new Set(communities.map((community) => community.level))].sort((a, b) => a - b);
}

/** The finest level that exists: the smallest communities show the most structure. */
export function defaultLevel(communities: readonly SceneCommunity[]): number | null {
  const levels = communityLevels(communities);
  return levels.length ? levels[levels.length - 1]! : null;
}

/**
 * The kind the engine styles the node by. The API sends an entity's type or a record's type;
 * a kind the engine does not know is passed through and drawn as a neutral orb by the engine.
 */
function sceneKind(node: GraphSceneNode): SceneNodeKind {
  return node.kind as SceneNodeKind;
}

export function toMapGraph(scene: GraphScene, level: number | null): MapGraph {
  const communities = new Map(scene.communities.map((community) => [community.id, community]));
  const groupOf = (node: GraphSceneNode): string | null => {
    if (level === null) return null;
    return node.community_ids.find((id) => communities.get(id)?.level === level) ?? null;
  };

  const nodes = new Map<string, GraphSceneNode>();
  const sceneNodes = new Map<string, SceneNode>();
  for (const node of scene.nodes) {
    nodes.set(node.id, node);
    sceneNodes.set(node.id, {
      id: node.id,
      label: node.label,
      kind: sceneKind(node),
      year: node.first_year,
      group: groupOf(node),
      degree: node.degree,
      flagged: node.retracted,
    });
  }

  const edges = new Map<string, GraphSceneEdge>();
  const sceneEdges = new Map<string, SceneEdge>();
  const incident = new Map<string, string[]>();
  for (const edge of scene.edges) {
    // An edge whose end is not in the slice cannot be drawn; the API never sends one, but a
    // merge of slices must not break on it either.
    if (!nodes.has(edge.source) || !nodes.has(edge.target)) continue;
    edges.set(edge.id, edge);
    sceneEdges.set(edge.id, {
      id: edge.id,
      source: edge.source,
      target: edge.target,
      predicate: edge.predicate,
      structural: edge.structural,
      weight: edge.weight,
      evidenceCount: edge.evidence_count,
      review: reviewState(edge),
    });
    for (const end of [edge.source, edge.target]) {
      const list = incident.get(end);
      if (list) list.push(edge.id);
      else incident.set(end, [edge.id]);
    }
  }

  const sizes = new Map<string, number>();
  for (const node of sceneNodes.values()) {
    if (node.group) sizes.set(node.group, (sizes.get(node.group) ?? 0) + 1);
  }
  const groups: SceneGroup[] = scene.communities
    .filter((community) => community.level === level && sizes.has(community.id))
    .map((community) => ({
      id: community.id,
      label: community.title,
      size: sizes.get(community.id) ?? 0,
    }));

  return {
    scene: { nodes: [...sceneNodes.values()], edges: [...sceneEdges.values()], groups },
    nodes,
    edges,
    sceneNodes,
    sceneEdges,
    communities,
    incident,
    level,
  };
}

/**
 * The base slice with neighbourhoods loaded since (progressive loading). Records are the same
 * wherever they were loaded from, so the first copy of each id is kept; the base decides
 * whether the map is cut short and how large the whole graph is.
 */
export function mergeScenes(base: GraphScene, extras: readonly GraphScene[]): GraphScene {
  if (extras.length === 0) return base;
  const byId = <T extends { id: string }>(lists: readonly (readonly T[])[]): T[] => {
    const seen = new Map<string, T>();
    for (const list of lists)
      for (const item of list) if (!seen.has(item.id)) seen.set(item.id, item);
    return [...seen.values()];
  };
  return {
    ...base,
    nodes: byId([base.nodes, ...extras.map((scene) => scene.nodes)]),
    edges: byId([base.edges, ...extras.map((scene) => scene.edges)]),
    communities: byId([base.communities, ...extras.map((scene) => scene.communities)]),
  };
}

/** The other end of an edge. */
export function otherEnd(edge: { source: string; target: string }, nodeId: string): string {
  return edge.source === nodeId ? edge.target : edge.source;
}
