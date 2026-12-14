import type { SceneEdge, SceneNode } from "@research/scene";
import {
  edgeFamily,
  edgeFamilyStyle,
  kindStyle,
  treatmentStyle,
  edgeTreatment,
} from "@research/scene/styles";
import { DataTable, cn, type Column } from "@research/ui";
import { useId, useMemo, useState } from "react";

import { formatCount, predicateLabel } from "../../lib/format";
import { KindGlyph, LineGlyph } from "./KindGlyph";
import type { MapGraph } from "./model";

/** Rows drawn at once; filters narrow a larger map down. */
const ROW_LIMIT = 500;

type Tab = "nodes" | "links";

/**
 * The map as tables: every visible node and link, sortable, each row selecting what it names.
 * The same data as the 3D view, for screen readers, for comparing values and for anyone who
 * would rather not navigate in space.
 */
export function MapTable({
  graph,
  visibleNodes,
  visibleEdges,
  selectedNodeId,
  selectedEdgeId,
  onSelectNode,
  onSelectEdge,
}: {
  graph: MapGraph;
  visibleNodes: ReadonlySet<string> | null;
  visibleEdges: ReadonlySet<string> | null;
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  onSelectNode: (nodeId: string) => void;
  onSelectEdge: (edgeId: string) => void;
}) {
  const [tab, setTab] = useState<Tab>(selectedEdgeId ? "links" : "nodes");
  const id = useId();
  const nodes = useMemo(
    () => graph.scene.nodes.filter((node) => !visibleNodes || visibleNodes.has(node.id)),
    [graph, visibleNodes],
  );
  const edges = useMemo(
    () => graph.scene.edges.filter((edge) => !visibleEdges || visibleEdges.has(edge.id)),
    [graph, visibleEdges],
  );
  const themeOf = (node: SceneNode) =>
    node.group ? graph.communities.get(node.group)?.title : null;
  const label = (nodeId: string) => graph.sceneNodes.get(nodeId)?.label ?? "";

  const nodeColumns: Column<SceneNode>[] = [
    {
      id: "name",
      header: "Name",
      rowHeader: true,
      sortValue: (node) => node.label,
      cell: (node) => (
        <button
          type="button"
          onClick={() => onSelectNode(node.id)}
          aria-pressed={node.id === selectedNodeId}
          className="line-clamp-2 min-w-[12rem] text-left font-medium text-fg hover:text-accent"
        >
          {node.label}
        </button>
      ),
    },
    {
      id: "kind",
      header: "Kind",
      sortValue: (node) => kindStyle(node.kind).label,
      cell: (node) => (
        <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
          <KindGlyph kind={node.kind} />
          {kindStyle(node.kind).label}
        </span>
      ),
    },
    {
      id: "year",
      header: "Year",
      align: "right",
      sortValue: (node) => node.year ?? null,
      cell: (node) => node.year ?? "—",
    },
    {
      id: "links",
      header: "Links",
      align: "right",
      sortValue: (node) => node.degree ?? 0,
      cell: (node) => formatCount(node.degree ?? 0),
    },
    {
      id: "theme",
      header: "Theme",
      sortValue: (node) => themeOf(node) ?? null,
      cell: (node) => (
        <span
          className="line-clamp-2 max-w-[14rem] text-fg-muted"
          title={themeOf(node) ?? undefined}
        >
          {themeOf(node) ?? "—"}
        </span>
      ),
    },
  ];

  const edgeColumns: Column<SceneEdge>[] = [
    {
      id: "from",
      header: "From",
      sortValue: (edge) => label(edge.source),
      cell: (edge) => (
        <button
          type="button"
          onClick={() => onSelectNode(edge.source)}
          className="text-left text-fg hover:text-accent"
        >
          {label(edge.source)}
        </button>
      ),
    },
    {
      id: "link",
      header: "Link",
      rowHeader: true,
      sortValue: (edge) => predicateLabel(edge.predicate),
      cell: (edge) => (
        <button
          type="button"
          onClick={() => onSelectEdge(edge.id)}
          aria-pressed={edge.id === selectedEdgeId}
          className="inline-flex items-center gap-1.5 text-left font-medium whitespace-nowrap text-accent hover:underline"
        >
          <LineGlyph color={edgeFamilyStyle(edgeFamily(edge.predicate)).color} />
          {predicateLabel(edge.predicate)}
        </button>
      ),
    },
    {
      id: "to",
      header: "To",
      sortValue: (edge) => label(edge.target),
      cell: (edge) => (
        <button
          type="button"
          onClick={() => onSelectNode(edge.target)}
          className="text-left text-fg hover:text-accent"
        >
          {label(edge.target)}
        </button>
      ),
    },
    {
      id: "statements",
      header: "Statements",
      align: "right",
      sortValue: (edge) => edge.weight ?? 1,
      cell: (edge) => formatCount(edge.weight ?? 1),
    },
    {
      id: "evidence",
      header: "Evidence",
      align: "right",
      sortValue: (edge) => edge.evidenceCount ?? 0,
      cell: (edge) => formatCount(edge.evidenceCount ?? 0),
    },
    {
      id: "review",
      header: "Review",
      sortValue: (edge) => edgeTreatment(edge.structural, edge.review),
      cell: (edge) => (
        <span className="whitespace-nowrap text-fg-muted">
          {treatmentStyle(edgeTreatment(edge.structural, edge.review)).label}
        </span>
      ),
    },
  ];

  const tabs: { value: Tab; label: string; count: number }[] = [
    { value: "nodes", label: "Nodes", count: nodes.length },
    { value: "links", label: "Links", count: edges.length },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <div role="tablist" aria-label="Table" className="flex gap-1">
        {tabs.map((item) => (
          <button
            key={item.value}
            type="button"
            role="tab"
            id={`${id}-${item.value}-tab`}
            aria-selected={tab === item.value}
            aria-controls={`${id}-${item.value}`}
            onClick={() => setTab(item.value)}
            className={cn(
              "inline-flex h-8 items-center gap-2 rounded-md px-3 text-[0.8125rem] font-medium",
              tab === item.value
                ? "bg-surface-3 text-fg"
                : "text-fg-muted hover:bg-surface-2 hover:text-fg",
            )}
          >
            {item.label}
            <span className="font-mono text-[0.6875rem] text-fg-subtle">
              {formatCount(item.count)}
            </span>
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id={`${id}-${tab}`}
        aria-labelledby={`${id}-${tab}-tab`}
        className="min-h-0 flex-1 overflow-auto rounded-xl text-[0.8125rem]"
      >
        {tab === "nodes" ? (
          <DataTable
            columns={nodeColumns}
            rows={nodes}
            limit={ROW_LIMIT}
            rowKey={(node) => node.id}
            caption={`Nodes of the map${nodes.length > ROW_LIMIT ? `, ${ROW_LIMIT} of ${nodes.length} in the order shown` : ""}`}
            initialSort={{ column: "links", descending: true }}
            rowProps={(node) => ({
              "data-selected": node.id === selectedNodeId ? "true" : undefined,
              className: node.id === selectedNodeId ? "bg-accent-soft/60" : undefined,
            })}
            empty="No node matches the filters."
          />
        ) : (
          <DataTable
            columns={edgeColumns}
            rows={edges}
            limit={ROW_LIMIT}
            rowKey={(edge) => edge.id}
            caption={`Links of the map${edges.length > ROW_LIMIT ? `, ${ROW_LIMIT} of ${edges.length} in the order shown` : ""}`}
            initialSort={{ column: "evidence", descending: true }}
            rowProps={(edge) => ({
              "data-selected": edge.id === selectedEdgeId ? "true" : undefined,
              className: edge.id === selectedEdgeId ? "bg-accent-soft/60" : undefined,
            })}
            empty="No link matches the filters."
          />
        )}
        {(tab === "nodes" ? nodes.length : edges.length) > ROW_LIMIT ? (
          <p className="m-0 px-1 py-2 text-xs text-fg-muted">
            Showing the first {ROW_LIMIT}. Narrow the map with the filters to see the rest.
          </p>
        ) : null}
      </div>
    </div>
  );
}
