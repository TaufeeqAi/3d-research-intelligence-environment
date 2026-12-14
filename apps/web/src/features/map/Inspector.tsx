import type {
  GraphEdgeEvidence,
  GraphSceneEdge,
  GraphSceneNode,
  ReviewStatus,
} from "@research/api-client";
import { edgeFamily, edgeFamilyStyle, kindStyle } from "@research/scene/styles";
import { Spinner, cn } from "@research/ui";
import {
  ArrowLeft,
  ArrowRight,
  Crosshair,
  ExternalLink,
  FileSearch,
  Orbit,
  Plus,
  Quote,
  ScanSearch,
  TriangleAlert,
  X,
} from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router";

import { ReviewBadge } from "../../components/Badges";
import { EvidenceLink } from "../../components/EvidenceLink";
import { errorMessage } from "../../lib/api";
import { BASIS, formatCount, humanize, plural, predicateLabel } from "../../lib/format";
import type { CanvasQuote, EvidenceCanvas } from "./evidenceCanvas";
import { isEvidenceNode } from "./evidenceCanvas";
import { useEdgeEvidence } from "./hooks";
import { HudLabel } from "./hud";
import { KindGlyph, LineGlyph } from "./KindGlyph";
import { nodeLink } from "./links";
import { otherEnd, type MapGraph } from "./model";
import { PathFinder } from "./PathFinder";
import type { MapPath } from "./pathfinding";
import type { MapState } from "./urlState";

const NEIGHBOURS_SHOWN = 12;

const actionClass =
  "inline-flex h-7 items-center gap-1.5 rounded-md border border-white/[0.12] bg-white/[0.03] px-2.5 text-[0.75rem] font-medium text-[#e8eef9] whitespace-nowrap transition-colors hover:bg-white/[0.08] hover:no-underline disabled:opacity-50 [&_svg]:size-3.5 [&_svg]:shrink-0";

export interface InspectorProps {
  workspaceId: string;
  graph: MapGraph;
  state: MapState;
  canvas: EvidenceCanvas | null;
  /** What the map shows, for the path finder. */
  visibleNodes: ReadonlySet<string> | null;
  path: MapPath | null;
  truncated: boolean;
  loadingNeighbourhood: boolean;
  onSelectNode: (nodeId: string | null) => void;
  onSelectEdge: (edgeId: string | null) => void;
  onChange: (patch: Partial<MapState>) => void;
  onFlyTo: (nodeId: string) => void;
  onLoadNeighbourhood: (nodeId: string) => void;
  onClose: () => void;
}

/** What is selected, explained: a node, a link with its evidence, or a quoted span. */
export function Inspector(props: InspectorProps) {
  const { graph, state, canvas } = props;
  const edge = state.edge ? graph.edges.get(state.edge) : undefined;
  const quote =
    state.node && isEvidenceNode(state.node) ? canvas?.quotes.get(state.node) : undefined;
  const node = state.node ? graph.nodes.get(state.node) : undefined;

  let body: ReactNode = null;
  let title = "Inspector";
  if (edge) {
    title = "Link";
    body = <EdgeDetails {...props} edge={edge} />;
  } else if (quote) {
    title = "Evidence";
    body = <QuoteDetails {...props} quote={quote} />;
  } else if (node) {
    title = kindStyle(graph.sceneNodes.get(node.id)?.kind ?? "paper").label;
    body = <NodeDetails {...props} node={node} />;
  }
  if (!body) return null;

  return (
    <section aria-label={`${title} details`} className="flex min-h-0 flex-col">
      <header className="flex items-center gap-2 border-b border-white/[0.07] px-4 py-2.5">
        <HudLabel className="flex-1">{title}</HudLabel>
        <button
          type="button"
          onClick={props.onClose}
          aria-label="Close the inspector"
          className="-mr-1.5 inline-flex size-7 items-center justify-center rounded-md text-[#9aa6bd] hover:bg-white/[0.06] hover:text-[#e8eef9]"
        >
          <X aria-hidden="true" className="size-4" />
        </button>
      </header>
      <div className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto px-4 py-3.5">
        {body}
      </div>
    </section>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-0.5">
      <dt className="font-mono text-[0.625rem] tracking-[0.14em] text-[#8fa3c4] uppercase">
        {label}
      </dt>
      <dd className="m-0 text-[0.8125rem] text-[#e8eef9] tabular-nums">{children}</dd>
    </div>
  );
}

function NodeName({
  graph,
  nodeId,
  onSelect,
}: {
  graph: MapGraph;
  nodeId: string;
  onSelect: (nodeId: string) => void;
}) {
  const node = graph.sceneNodes.get(nodeId);
  if (!node) return <span className="text-[#9aa6bd]">a node outside the map</span>;
  return (
    <button
      type="button"
      onClick={() => onSelect(nodeId)}
      className="inline-flex max-w-full min-w-0 items-center gap-1.5 rounded text-left font-medium text-[#e8eef9] hover:text-[#7dd3fc]"
    >
      <KindGlyph kind={node.kind} />
      <span className="min-w-0 truncate">{node.label}</span>
    </button>
  );
}

// ---------------------------------------------------------------------------- nodes

function NodeDetails({
  workspaceId,
  graph,
  state,
  node,
  visibleNodes,
  path,
  truncated,
  loadingNeighbourhood,
  onSelectNode,
  onSelectEdge,
  onChange,
  onFlyTo,
  onLoadNeighbourhood,
}: InspectorProps & { node: GraphSceneNode }) {
  const drawn = graph.sceneNodes.get(node.id);
  const kind = drawn?.kind ?? "paper";
  const link = nodeLink(workspaceId, node);
  const communities = node.community_ids
    .map((id) => graph.communities.get(id))
    .filter((community) => community !== undefined)
    .sort((a, b) => a.level - b.level);
  const pathTargets = useMemo(
    () =>
      graph.scene.nodes.filter(
        (candidate) =>
          candidate.id !== node.id && (!visibleNodes || visibleNodes.has(candidate.id)),
      ),
    [graph, node.id, visibleNodes],
  );

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      <div className="grid grid-cols-[minmax(0,1fr)] gap-1.5">
        <p className="m-0 flex items-center gap-2 text-[0.75rem] text-[#9aa6bd]">
          <KindGlyph kind={kind} className="size-4 shrink-0" />
          {kindStyle(kind).label}
          {node.year ? <span className="font-mono">· {node.year}</span> : null}
          {!node.year && node.first_year ? (
            <span className="font-mono">· first seen {node.first_year}</span>
          ) : null}
        </p>
        <h2 className="m-0 text-[0.9375rem] leading-snug font-semibold text-[#f4f7fc]">
          {node.label}
        </h2>
        {node.venue ? <p className="m-0 text-[0.8125rem] text-[#9aa6bd]">{node.venue}</p> : null}
      </div>

      {node.retracted ? (
        <p
          role="note"
          className="m-0 flex items-start gap-2 rounded-lg border border-[#eb6263]/40 bg-[#eb6263]/10 px-3 py-2 text-[0.8125rem] text-[#ffc9c9]"
        >
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          This paper has been retracted. Treat what it states with care.
        </p>
      ) : null}

      <dl className="m-0 grid grid-cols-2 gap-3">
        <Fact label="Links">{formatCount(node.degree)}</Fact>
        {communities.length ? (
          <Fact label="Theme">{communities[communities.length - 1]!.title}</Fact>
        ) : null}
      </dl>

      <div className="flex flex-wrap gap-1.5">
        {link ? (
          <Link to={link.to} className={actionClass}>
            <ExternalLink aria-hidden="true" />
            {link.label}
          </Link>
        ) : null}
        <button type="button" className={actionClass} onClick={() => onFlyTo(node.id)}>
          <Crosshair aria-hidden="true" />
          Fly to
        </button>
        <button
          type="button"
          className={actionClass}
          onClick={() => onChange({ view: "relations", focus: node.id })}
        >
          <Orbit aria-hidden="true" />
          Centre relations
        </button>
        <button
          type="button"
          className={actionClass}
          onClick={() => onChange({ view: "evidence", focus: node.id })}
        >
          <ScanSearch aria-hidden="true" />
          Evidence canvas
        </button>
        {truncated ? (
          <button
            type="button"
            className={actionClass}
            disabled={loadingNeighbourhood}
            onClick={() => onLoadNeighbourhood(node.id)}
          >
            {loadingNeighbourhood ? <Spinner /> : <Plus aria-hidden="true" />}
            Load neighbourhood
          </button>
        ) : null}
      </div>

      <PathFinder
        graph={graph}
        targetId={state.target}
        path={path}
        candidates={pathTargets}
        onTarget={(target) => onChange({ target })}
        onSelectNode={onSelectNode}
        onSelectEdge={onSelectEdge}
      />

      <Neighbours
        graph={graph}
        node={node}
        onSelectNode={onSelectNode}
        onSelectEdge={onSelectEdge}
      />
    </div>
  );
}

interface NeighbourGroup {
  key: string;
  predicate: string;
  outgoing: boolean;
  edges: GraphSceneEdge[];
}

function groupNeighbours(graph: MapGraph, nodeId: string): NeighbourGroup[] {
  const groups = new Map<string, NeighbourGroup>();
  for (const id of graph.incident.get(nodeId) ?? []) {
    const edge = graph.edges.get(id);
    if (!edge) continue;
    const outgoing = edge.source === nodeId;
    const key = `${outgoing ? "out" : "in"}:${edge.predicate}`;
    const group = groups.get(key);
    if (group) group.edges.push(edge);
    else groups.set(key, { key, predicate: edge.predicate, outgoing, edges: [edge] });
  }
  const structural = (group: NeighbourGroup) => Number(group.edges[0]?.structural ?? false);
  return [...groups.values()].sort(
    (a, b) =>
      structural(a) - structural(b) ||
      b.edges.length - a.edges.length ||
      a.predicate.localeCompare(b.predicate),
  );
}

function Neighbours({
  graph,
  node,
  onSelectNode,
  onSelectEdge,
}: {
  graph: MapGraph;
  node: GraphSceneNode;
  onSelectNode: (nodeId: string) => void;
  onSelectEdge: (edgeId: string) => void;
}) {
  const groups = useMemo(() => groupNeighbours(graph, node.id), [graph, node.id]);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  if (groups.length === 0) {
    return <p className="m-0 text-[0.8125rem] text-[#9aa6bd]">No links in the loaded map.</p>;
  }
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <HudLabel>Linked nodes</HudLabel>
      {groups.map((group) => {
        const family = edgeFamilyStyle(edgeFamily(group.predicate));
        const open = expanded.has(group.key);
        const shown = open ? group.edges : group.edges.slice(0, NEIGHBOURS_SHOWN);
        return (
          <div key={group.key} className="grid grid-cols-[minmax(0,1fr)] gap-1">
            <h3 className="m-0 flex items-center gap-2 text-[0.75rem] font-medium text-[#c3cad8]">
              <LineGlyph color={family.color} />
              {group.outgoing ? (
                <ArrowRight aria-hidden="true" className="size-3 text-[#8fa3c4]" />
              ) : (
                <ArrowLeft aria-hidden="true" className="size-3 text-[#8fa3c4]" />
              )}
              <span>
                <span className="sr-only">{group.outgoing ? "This node " : "Nodes that "}</span>
                {predicateLabel(group.predicate)}
                <span className="sr-only">{group.outgoing ? "" : " this node"}</span>
              </span>
              <span className="ml-auto font-mono text-[0.6875rem] text-[#8fa3c4]">
                {group.edges.length}
              </span>
            </h3>
            <ul className="m-0 grid list-none gap-0.5 p-0">
              {shown.map((edge) => (
                <li
                  key={edge.id}
                  className="flex min-w-0 items-center gap-2 rounded-md px-1.5 py-1 hover:bg-white/[0.04]"
                >
                  <span className="min-w-0 flex-1 text-[0.8125rem]">
                    <NodeName
                      graph={graph}
                      nodeId={otherEnd(edge, node.id)}
                      onSelect={onSelectNode}
                    />
                  </span>
                  <button
                    type="button"
                    onClick={() => onSelectEdge(edge.id)}
                    className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-[0.6875rem] text-[#7dd3fc] hover:bg-[#7dd3fc]/10"
                    aria-label={`Evidence for ${predicateLabel(edge.predicate)} ${graph.sceneNodes.get(otherEnd(edge, node.id))?.label ?? ""}`}
                  >
                    <Quote aria-hidden="true" className="size-3" />
                    {edge.evidence_count}
                  </button>
                </li>
              ))}
            </ul>
            {group.edges.length > NEIGHBOURS_SHOWN ? (
              <button
                type="button"
                className="justify-self-start text-[0.75rem] text-[#7dd3fc] hover:underline"
                onClick={() =>
                  setExpanded((current) => {
                    const next = new Set(current);
                    if (open) next.delete(group.key);
                    else next.add(group.key);
                    return next;
                  })
                }
              >
                {open ? "Show fewer" : `Show all ${group.edges.length}`}
              </button>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------- edges

function EdgeDetails({
  workspaceId,
  graph,
  state,
  edge,
  onSelectNode,
  onSelectEdge,
}: InspectorProps & { edge: GraphSceneEdge }) {
  const family = edgeFamilyStyle(edgeFamily(edge.predicate));
  const evidence = useEdgeEvidence(workspaceId, state.project, edge.graph_edge_ids);
  const statuses = Object.entries(edge.review_statuses).filter(([, count]) => count > 0);
  const back =
    state.node && state.node !== edge.source && state.node !== edge.target ? state.node : null;

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
        <p className="m-0 flex items-center gap-2 text-[0.75rem] text-[#9aa6bd]">
          <LineGlyph color={family.color} />
          {family.label}
        </p>
        <h2 className="m-0 grid grid-cols-[minmax(0,1fr)] gap-1 text-[0.875rem] leading-snug font-normal text-[#e8eef9]">
          <NodeName graph={graph} nodeId={edge.source} onSelect={onSelectNode} />
          <span className="flex items-center gap-1.5 pl-5 text-[0.8125rem] font-semibold text-[#7dd3fc]">
            <ArrowRight aria-hidden="true" className="size-3.5" />
            {predicateLabel(edge.predicate)}
          </span>
          <NodeName graph={graph} nodeId={edge.target} onSelect={onSelectNode} />
        </h2>
      </div>

      <dl className="m-0 grid grid-cols-2 gap-3">
        <Fact label="Statements">{formatCount(edge.weight)}</Fact>
        <Fact label="Evidence spans">{formatCount(edge.evidence_count)}</Fact>
      </dl>

      {edge.structural ? (
        <p className="m-0 text-[0.8125rem] leading-relaxed text-[#9aa6bd]">
          This link restates a record of the paper (a mention or a reported result). It makes no
          scientific statement of its own, so there is nothing to review.
        </p>
      ) : statuses.length ? (
        <div className="flex flex-wrap gap-1.5" aria-label="Review states of the statements">
          {statuses.map(([status, count]) => (
            <span key={status} className="inline-flex items-center gap-1">
              <ReviewBadge status={status as ReviewStatus} />
              <span className="font-mono text-[0.6875rem] text-[#9aa6bd]">×{count}</span>
            </span>
          ))}
        </div>
      ) : null}

      <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
        <HudLabel>Statements and evidence</HudLabel>
        {edge.weight > edge.graph_edge_ids.length ? (
          <p className="m-0 text-[0.75rem] text-[#9aa6bd]">
            Showing {edge.graph_edge_ids.length} of {formatCount(edge.weight)} statements.
          </p>
        ) : null}
        {evidence.isPending ? (
          <p
            className="m-0 flex items-center gap-2 text-[0.8125rem] text-[#9aa6bd]"
            aria-busy="true"
          >
            <Spinner />
            Loading the evidence…
          </p>
        ) : evidence.isError ? (
          <p role="alert" className="m-0 text-[0.8125rem] text-[#ffc9c9]">
            The evidence could not be loaded: {errorMessage(evidence.error)}
          </p>
        ) : (
          <>
            <ol className="m-0 grid list-none grid-cols-[minmax(0,1fr)] gap-2.5 p-0">
              {evidence.data.items.map((item) => (
                <Statement key={item.edge.id} workspaceId={workspaceId} item={item} />
              ))}
            </ol>
            {evidence.data.missing.length ? (
              <p className="m-0 text-[0.75rem] text-[#9aa6bd]">
                {plural(evidence.data.missing.length, "statement")} changed since the map was
                loaded. Reload the map to see them.
              </p>
            ) : null}
          </>
        )}
      </div>

      {back ? (
        <button
          type="button"
          className={cn(actionClass, "justify-self-start")}
          onClick={() => onSelectEdge(null)}
        >
          <ArrowLeft aria-hidden="true" />
          Back to {graph.sceneNodes.get(back)?.label ?? "the node"}
        </button>
      ) : null}
    </div>
  );
}

function Statement({ workspaceId, item }: { workspaceId: string; item: GraphEdgeEvidence }) {
  const { edge } = item;
  return (
    <li className="grid grid-cols-[minmax(0,1fr)] gap-2 rounded-lg border border-white/[0.08] bg-black/25 p-3 [overflow-wrap:anywhere]">
      <p className="m-0 text-[0.8125rem] leading-snug text-[#e8eef9]">
        <span className="font-medium">{item.source.label}</span>{" "}
        <span className="text-[#7dd3fc]">{predicateLabel(edge.predicate)}</span>{" "}
        <span className="font-medium">{item.target.label}</span>
      </p>
      <div className="flex flex-wrap items-center gap-1.5 text-[0.75rem] text-[#9aa6bd]">
        {edge.basis ? (
          <span>{BASIS[edge.basis] ?? humanize(edge.basis)}</span>
        ) : (
          <span>Record structure</span>
        )}
        {edge.review_status ? <ReviewBadge status={edge.review_status} /> : null}
      </div>
      {item.quotes.length ? (
        <ul className="m-0 grid list-none grid-cols-[minmax(0,1fr)] gap-2 p-0">
          {item.quotes.map((quote) => (
            <li key={quote.span_id} className="grid grid-cols-[minmax(0,1fr)] gap-1.5">
              <blockquote className="m-0 border-l-2 border-[#7dd3fc]/45 pl-2.5 text-[0.8125rem] leading-relaxed text-[#d6deec]">
                {quote.text}
              </blockquote>
              <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1 pl-3 text-[0.6875rem] text-[#8fa3c4]">
                <span className="font-mono">
                  {quote.page_start === quote.page_end
                    ? `p. ${quote.page_start}`
                    : `pp. ${quote.page_start}–${quote.page_end}`}{" "}
                  · {humanize(quote.span_kind)}
                </span>
                <EvidenceLink
                  workspaceId={workspaceId}
                  spanId={quote.span_id}
                  versionId={quote.paper_version_id}
                />
              </p>
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 text-[0.75rem] text-[#9aa6bd]">
          {edge.basis === "inference"
            ? "Inferred by a rule from other statements; no passage of its own."
            : "No evidence span is recorded for this statement."}
        </p>
      )}
    </li>
  );
}

// --------------------------------------------------------------------------- quotes

function QuoteDetails({
  workspaceId,
  graph,
  quote,
  onSelectNode,
  onSelectEdge,
}: InspectorProps & { quote: CanvasQuote }) {
  const { quote: span, statements } = quote;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      <p className="m-0 flex items-center gap-2 text-[0.75rem] text-[#9aa6bd]">
        <FileSearch aria-hidden="true" className="size-4" />
        Evidence span ·{" "}
        <span className="font-mono">
          {span.page_start === span.page_end
            ? `p. ${span.page_start}`
            : `pp. ${span.page_start}–${span.page_end}`}
        </span>
      </p>
      <blockquote className="m-0 border-l-2 border-[#efe6cc]/60 pl-3 text-[0.875rem] leading-relaxed text-[#eef1f7]">
        {span.text}
      </blockquote>
      <EvidenceLink
        workspaceId={workspaceId}
        spanId={span.span_id}
        versionId={span.paper_version_id}
      />
      <div className="grid grid-cols-[minmax(0,1fr)] gap-2">
        <HudLabel>Supports</HudLabel>
        <ul className="m-0 grid list-none gap-1.5 p-0">
          {statements.map((statement) => {
            const edge = graph.edges.get(statement.sceneEdgeId);
            if (!edge) return null;
            return (
              <li
                key={statement.edge.id}
                className="grid grid-cols-[minmax(0,1fr)] gap-1 text-[0.8125rem]"
              >
                <NodeName graph={graph} nodeId={edge.source} onSelect={onSelectNode} />
                <button
                  type="button"
                  onClick={() => onSelectEdge(edge.id)}
                  className="justify-self-start pl-5 text-[0.75rem] font-medium text-[#7dd3fc] hover:underline"
                >
                  {predicateLabel(edge.predicate)}
                </button>
                <NodeName graph={graph} nodeId={edge.target} onSelect={onSelectNode} />
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
