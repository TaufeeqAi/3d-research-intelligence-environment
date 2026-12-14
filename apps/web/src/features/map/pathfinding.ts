/** A chain of edges between two nodes: nodes in order, and the edge between each pair. */
export interface MapPath {
  nodeIds: string[];
  edgeIds: string[];
}

interface PathEdge {
  id: string;
  source: string;
  target: string;
}

/**
 * The shortest path between two nodes over what the map shows, edges followed in either
 * direction (a citation joins two papers whichever way it points). Breadth-first, visiting
 * edges in the order given, so the same graph always gives the same path. Null when either end
 * is hidden or nothing joins them in the loaded map.
 */
export function shortestPath(
  edges: readonly PathEdge[],
  visibleNodes: ReadonlySet<string> | null,
  visibleEdges: ReadonlySet<string> | null,
  from: string,
  to: string,
): MapPath | null {
  const shown = (id: string) => visibleNodes === null || visibleNodes.has(id);
  if (!shown(from) || !shown(to)) return null;
  if (from === to) return { nodeIds: [from], edgeIds: [] };

  const adjacent = new Map<string, { node: string; edge: string }[]>();
  const link = (a: string, b: string, edge: string) => {
    const list = adjacent.get(a);
    if (list) list.push({ node: b, edge });
    else adjacent.set(a, [{ node: b, edge }]);
  };
  for (const edge of edges) {
    if (visibleEdges !== null && !visibleEdges.has(edge.id)) continue;
    if (!shown(edge.source) || !shown(edge.target)) continue;
    link(edge.source, edge.target, edge.id);
    link(edge.target, edge.source, edge.id);
  }

  const previous = new Map<string, { node: string; edge: string }>();
  const seen = new Set([from]);
  let frontier = [from];
  while (frontier.length && !seen.has(to)) {
    const next: string[] = [];
    for (const current of frontier) {
      for (const step of adjacent.get(current) ?? []) {
        if (seen.has(step.node)) continue;
        seen.add(step.node);
        previous.set(step.node, { node: current, edge: step.edge });
        next.push(step.node);
      }
    }
    frontier = next;
  }
  if (!seen.has(to)) return null;

  const nodeIds = [to];
  const edgeIds: string[] = [];
  for (let at = to; at !== from;) {
    const step = previous.get(at)!;
    edgeIds.push(step.edge);
    nodeIds.push(step.node);
    at = step.node;
  }
  return { nodeIds: nodeIds.reverse(), edgeIds: edgeIds.reverse() };
}
