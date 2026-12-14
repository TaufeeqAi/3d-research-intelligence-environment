import type {
  EvidenceQuote,
  GraphEdge,
  GraphEdgeEvidenceList,
  GraphSceneEdge,
} from "@research/api-client";
import type { SceneEdge, SceneGraph, SceneNode } from "@research/scene";

import { otherEnd, type MapGraph } from "./model";

/**
 * The evidence canvas: one node, the nodes its edges join it to, and the evidence spans those
 * edges were read from. It is built here, from records the API returned, and drawn by the same
 * engine as the other views; every span on it is a quote a person can open in the PDF.
 */

const EVIDENCE_PREFIX = "evidence:";
const LINK_PREFIX = "evidence-link:";
/** Graph edges whose evidence is fetched for one canvas (the API accepts at most 100). */
export const EVIDENCE_REQUEST_CAP = 100;

export function evidenceNodeId(spanId: string): string {
  return `${EVIDENCE_PREFIX}${spanId}`;
}

export function isEvidenceNode(id: string | null | undefined): boolean {
  return !!id && id.startsWith(EVIDENCE_PREFIX);
}

/** A statement an evidence span supports, as the canvas shows it. */
export interface SupportedStatement {
  /** The map edge the statement is folded into. */
  sceneEdgeId: string;
  edge: GraphEdge;
}

export interface CanvasQuote {
  quote: EvidenceQuote;
  statements: SupportedStatement[];
}

export interface EvidenceCanvas {
  scene: SceneGraph;
  /** Quotes by evidence node id. */
  quotes: ReadonlyMap<string, CanvasQuote>;
  /** Each drawn evidence link, and the map edge whose statement it supports. */
  links: ReadonlyMap<string, string>;
}

function incidentEdges(graph: MapGraph, focusId: string): GraphSceneEdge[] {
  return (graph.incident.get(focusId) ?? [])
    .map((id) => graph.edges.get(id))
    .filter((edge): edge is GraphSceneEdge => edge !== undefined);
}

/**
 * The graph edges to fetch evidence for: statements before structural edges, then the edges
 * with the most evidence, until the request is full.
 */
export function evidenceRequest(
  graph: MapGraph,
  focusId: string | null,
  cap = EVIDENCE_REQUEST_CAP,
): string[] {
  if (!focusId || !graph.nodes.has(focusId)) return [];
  const ordered = incidentEdges(graph, focusId).sort(
    (a, b) =>
      Number(a.structural) - Number(b.structural) ||
      b.evidence_count - a.evidence_count ||
      a.id.localeCompare(b.id),
  );
  const ids: string[] = [];
  for (const edge of ordered) {
    for (const id of edge.graph_edge_ids) {
      if (ids.length >= cap) return ids;
      if (!ids.includes(id)) ids.push(id);
    }
  }
  return ids;
}

/** A short label for a quote: its opening words and its page. */
export function quoteLabel(quote: EvidenceQuote, length = 42): string {
  const words = quote.text.replace(/\s+/g, " ").trim();
  const opening = words.length > length ? `${words.slice(0, length).trimEnd()}…` : words;
  const page =
    quote.page_start === quote.page_end
      ? `p. ${quote.page_start}`
      : `pp. ${quote.page_start}–${quote.page_end}`;
  return `“${opening}” · ${page}`;
}

export function buildEvidenceCanvas(
  graph: MapGraph,
  focusId: string | null,
  evidence: GraphEdgeEvidenceList | null | undefined,
): EvidenceCanvas {
  const empty: EvidenceCanvas = {
    scene: { nodes: [], edges: [] },
    quotes: new Map(),
    links: new Map(),
  };
  const focus = focusId ? graph.sceneNodes.get(focusId) : undefined;
  if (!focusId || !focus) return empty;

  const nodes = new Map<string, SceneNode>([[focus.id, focus]]);
  const edges = new Map<string, SceneEdge>();
  const sceneEdgeOf = new Map<string, GraphSceneEdge>();
  for (const edge of incidentEdges(graph, focusId)) {
    const drawn = graph.sceneEdges.get(edge.id);
    const neighbour = graph.sceneNodes.get(otherEnd(edge, focusId));
    if (!drawn || !neighbour) continue;
    nodes.set(neighbour.id, neighbour);
    edges.set(edge.id, drawn);
    for (const graphEdgeId of edge.graph_edge_ids) sceneEdgeOf.set(graphEdgeId, edge);
  }

  const quotes = new Map<string, CanvasQuote>();
  const links = new Map<string, string>();
  for (const item of evidence?.items ?? []) {
    const sceneEdge = sceneEdgeOf.get(item.edge.id);
    if (!sceneEdge) continue;
    const anchor = otherEnd(sceneEdge, focusId);
    for (const quote of item.quotes) {
      const id = evidenceNodeId(quote.span_id);
      const known = quotes.get(id);
      const statement = { sceneEdgeId: sceneEdge.id, edge: item.edge };
      if (known) {
        if (!known.statements.some((s) => s.edge.id === item.edge.id)) {
          known.statements.push(statement);
        }
      } else {
        quotes.set(id, { quote, statements: [statement] });
        nodes.set(id, { id, label: quoteLabel(quote), kind: "evidence", year: null, degree: 1 });
      }
      // The span hangs off the node the statement reaches, one hop beyond it, so each
      // neighbour of the focus carries the passages that state its relation.
      const linkId = `${LINK_PREFIX}${sceneEdge.id}:${quote.span_id}`;
      if (!links.has(linkId)) {
        links.set(linkId, sceneEdge.id);
        edges.set(linkId, {
          id: linkId,
          source: anchor,
          target: id,
          predicate: "EVIDENCE",
          structural: false,
          weight: 1,
          evidenceCount: 1,
          review: graph.sceneEdges.get(sceneEdge.id)?.review ?? null,
        });
      }
    }
  }

  return { scene: { nodes: [...nodes.values()], edges: [...edges.values()] }, quotes, links };
}
