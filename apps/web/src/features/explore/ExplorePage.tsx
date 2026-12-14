import type { GraphEdge, GraphNode } from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  CardContent,
  EmptyState,
  Field,
  Input,
  Notice,
  Panel,
  Select,
  Spinner,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  ChevronDown,
  ChevronRight,
  Crosshair,
  Network,
  Orbit,
  Route,
  Search,
  SearchX,
} from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ReviewBadge } from "../../components/Badges";
import { EvidenceLinks } from "../../components/EvidenceLink";
import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { errorMessage, unwrap } from "../../lib/api";
import { BASIS, formatDate, humanize, plural, predicateLabel } from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";

/** Where a graph node leads in the app, if anywhere. */
function nodePath(workspaceId: string, node: GraphNode): string | null {
  if (node.node_type === "paper") return paths.paper(workspaceId, node.canonical_id);
  if (node.node_type === "entity") return paths.entity(workspaceId, node.canonical_id);
  return null;
}

function NodeName({ workspaceId, node }: { workspaceId: string; node: GraphNode | undefined }) {
  if (!node) return <span className="text-fg-subtle">unknown node</span>;
  const to = nodePath(workspaceId, node);
  return (
    <span className="min-w-0">
      {to ? (
        <Link to={to} className="font-medium">
          {node.label}
        </Link>
      ) : (
        <span className="font-medium">{node.label}</span>
      )}{" "}
      <span className="text-xs whitespace-nowrap text-fg-subtle">({humanize(node.node_type)})</span>
    </span>
  );
}

export function ExplorePage() {
  const { workspaceId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const api = useApi();
  const nodeId = params.get("node");
  const targetId = params.get("target");
  const status = useQuery({
    queryKey: ["w", workspaceId, "graph"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graph", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  });

  function set(key: "node" | "target", value: string | null) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key === "node") next.delete("target");
    setParams(next);
  }

  const nodes = Object.values(status.data?.node_counts ?? {}).reduce(
    (sum: number, n) => sum + Number(n),
    0,
  );
  const built = status.data && status.data.projection_version !== null;

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Explore relationships"
        description="Follow what papers propose, use and measure, and which papers cite which. Every relationship opens to the passage it was read from, or to the rule that inferred it."
        actions={
          built ? (
            <Button asChild variant="soft">
              <Link to={paths.map(workspaceId, nodeId ? { view: "relations", node: nodeId } : {})}>
                <Orbit aria-hidden="true" />
                {nodeId ? "See it on the research map" : "Open the research map"}
              </Link>
            </Button>
          ) : null
        }
        meta={
          built ? (
            <Badge tone="outline">
              <Network aria-hidden="true" />
              Graph build {status.data.projection_version} · {nodes} nodes · built{" "}
              {formatDate(status.data.built_at)}
            </Badge>
          ) : null
        }
      />
      {status.data && status.data.projection_version === null ? (
        <Notice tone="warning" title="The knowledge graph has not been built yet">
          It is built as papers finish ingestion. An operator can build it at once with the
          rebuild-graph command.
        </Notice>
      ) : null}
      <Card>
        <CardContent>
          <NodePicker
            workspaceId={workspaceId}
            label="Start from"
            onPick={(node) => set("node", node.id)}
          />
        </CardContent>
      </Card>
      {nodeId ? (
        <>
          <Neighbourhood
            workspaceId={workspaceId}
            nodeId={nodeId}
            onFocus={(id) => set("node", id)}
          />
          <Panel
            title="Paths to another node"
            description="The shortest chains of relationships, up to four steps, from the chosen record to another."
          >
            <div className="grid gap-4">
              <NodePicker
                workspaceId={workspaceId}
                label="Find paths to"
                onPick={(node) => set("target", node.id)}
              />
              {targetId ? (
                <Paths workspaceId={workspaceId} source={nodeId} target={targetId} />
              ) : null}
            </div>
          </Panel>
        </>
      ) : (
        <EmptyState title="Choose where to start" icon={Network}>
          <p>
            Search for a paper, method, dataset or metric above, then follow its relationships
            outwards or find the paths that join it to another record.
          </p>
        </EmptyState>
      )}
    </div>
  );
}

function NodePicker({
  workspaceId,
  label,
  onPick,
}: {
  workspaceId: string;
  label: string;
  onPick: (node: GraphNode) => void;
}) {
  const api = useApi();
  const [draft, setDraft] = useState("");
  const [q, setQ] = useState("");
  const found = useQuery({
    queryKey: ["w", workspaceId, "graph-nodes", q],
    enabled: q.length > 0,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graph/nodes", {
          params: { path: { workspace_id: workspaceId }, query: { q, limit: 20 } },
        }),
      ),
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    setQ(draft.trim());
  }

  return (
    <div className="grid gap-3">
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={submit}
        role="search"
        aria-label={label}
      >
        <Field label={label} className="min-w-0 flex-1 basis-64">
          <Input
            type="search"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="A paper, method, dataset…"
          />
        </Field>
        <Button type="submit" variant="primary">
          <Search />
          Find
        </Button>
      </form>
      {q ? (
        found.isError ? (
          <Notice tone="error">{errorMessage(found.error)}</Notice>
        ) : found.data ? (
          found.data.items.length === 0 ? (
            <p className="m-0 flex items-center gap-2 text-[0.8125rem] text-fg-muted">
              <SearchX aria-hidden="true" className="size-4 text-fg-subtle" />
              Nothing in the graph matches “{q}”.
            </p>
          ) : (
            <ul className="m-0 flex list-none flex-wrap gap-2 p-0" aria-label="Matching nodes">
              {found.data.items.map((node) => (
                <li key={node.id} className="min-w-0">
                  <button
                    type="button"
                    onClick={() => onPick(node)}
                    className="inline-flex max-w-full items-center gap-2 rounded-full border border-border bg-surface px-3 py-1 text-left text-[0.8125rem] text-fg transition-colors hover:border-accent hover:bg-accent-soft hover:text-accent-soft-fg"
                  >
                    <span className="min-w-0 truncate font-medium">{node.label}</span>
                    <span className="shrink-0 text-xs text-fg-subtle">
                      {humanize(node.node_type)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )
        ) : (
          <p className="m-0 flex items-center gap-2 text-[0.8125rem] text-fg-muted">
            <Spinner />
            Searching…
          </p>
        )
      ) : null}
    </div>
  );
}

function Neighbourhood({
  workspaceId,
  nodeId,
  onFocus,
}: {
  workspaceId: string;
  nodeId: string;
  onFocus: (id: string) => void;
}) {
  const api = useApi();
  const [depth, setDepth] = useState(1);
  const [predicate, setPredicate] = useState("");
  const [filter, setFilter] = useState("");
  const subgraph = useQuery({
    queryKey: ["w", workspaceId, "neighbourhood", nodeId, depth],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graph/nodes/{node_id}/neighborhood", {
          params: {
            path: { workspace_id: workspaceId, node_id: nodeId },
            query: { depth, max_nodes: 200, max_edges: 400 },
          },
        }),
      ),
  });

  return (
    <Panel
      title="Connected records"
      flush
      actions={
        <Field label="Steps" inline>
          <Select
            value={depth}
            onChange={(event) => setDepth(Number(event.target.value))}
            className="w-20"
          >
            <option value={1}>1</option>
            <option value={2}>2</option>
          </Select>
        </Field>
      }
    >
      <QueryState query={subgraph} what="connected records">
        {({ nodes, edges, truncated }) => {
          const byId = new Map(nodes.map((node) => [node.id, node]));
          const centre = byId.get(nodeId);
          const predicates = [...new Set(edges.map((edge) => edge.predicate))].sort();
          const words = filter.trim().toLowerCase();
          const shown = edges.filter(
            (edge) =>
              (!predicate || edge.predicate === predicate) &&
              (!words ||
                [edge.source_node_id, edge.target_node_id].some((id) =>
                  byId.get(id)?.label.toLowerCase().includes(words),
                )),
          );
          return (
            <div className="grid">
              <div className="grid gap-3 border-b border-border px-5 py-4">
                <p className="m-0 text-[0.875rem]">
                  Around <NodeName workspaceId={workspaceId} node={centre} />
                </p>
                {truncated ? (
                  <Notice>
                    Only part of the neighbourhood is shown; it is larger than the limit.
                  </Notice>
                ) : null}
                {edges.length > 0 ? (
                  <div className="flex flex-wrap items-end gap-3">
                    <Field label="Filter by name" className="min-w-0 flex-1 basis-56">
                      <Input
                        type="search"
                        value={filter}
                        onChange={(event) => setFilter(event.target.value)}
                        placeholder="A record's name…"
                      />
                    </Field>
                    <Field label="Relationship" className="w-full sm:w-56">
                      <Select
                        value={predicate}
                        onChange={(event) => setPredicate(event.target.value)}
                      >
                        <option value="">All relationships</option>
                        {predicates.map((value) => (
                          <option key={value} value={value}>
                            {predicateLabel(value)}
                          </option>
                        ))}
                      </Select>
                    </Field>
                    <p className="m-0 pb-2 text-xs text-fg-subtle" aria-live="polite">
                      {shown.length === edges.length
                        ? plural(edges.length, "relationship")
                        : `${shown.length} of ${plural(edges.length, "relationship")}`}
                    </p>
                  </div>
                ) : null}
              </div>
              {edges.length === 0 ? (
                <div className="p-5">
                  <EmptyState title="No connections" icon={Network} compact>
                    <p>Nothing in the graph is connected to this record yet.</p>
                  </EmptyState>
                </div>
              ) : shown.length === 0 ? (
                <div className="p-5">
                  <EmptyState title="No relationships match" icon={SearchX} compact>
                    <p>Clear the filters to see every relationship.</p>
                  </EmptyState>
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead scope="col">From</TableHead>
                      <TableHead scope="col">Relationship</TableHead>
                      <TableHead scope="col">To</TableHead>
                      <TableHead scope="col">Basis</TableHead>
                      <TableHead scope="col">Evidence</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {shown.map((edge) => (
                      <EdgeRow
                        key={edge.id}
                        workspaceId={workspaceId}
                        edge={edge}
                        byId={byId}
                        centre={nodeId}
                        onFocus={onFocus}
                      />
                    ))}
                  </TableBody>
                </Table>
              )}
            </div>
          );
        }}
      </QueryState>
    </Panel>
  );
}

function EdgeRow({
  workspaceId,
  edge,
  byId,
  centre,
  onFocus,
}: {
  workspaceId: string;
  edge: GraphEdge;
  byId: Map<string, GraphNode>;
  centre: string;
  onFocus: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const other = edge.source_node_id === centre ? edge.target_node_id : edge.source_node_id;
  return (
    <>
      <TableRow className={open ? "border-b-0 bg-surface-2/50" : undefined}>
        <TableCell className="max-w-72 align-top">
          <NodeName workspaceId={workspaceId} node={byId.get(edge.source_node_id)} />
        </TableCell>
        <TableCell className="align-top whitespace-nowrap">
          <span className="inline-flex items-center gap-1.5 text-fg-muted italic">
            <ArrowRight aria-hidden="true" className="size-3.5 text-fg-subtle" />
            {predicateLabel(edge.predicate)}
          </span>
        </TableCell>
        <TableCell className="max-w-72 align-top">
          <NodeName workspaceId={workspaceId} node={byId.get(edge.target_node_id)} />
        </TableCell>
        <TableCell className="align-top text-[0.8125rem]">
          <div className="flex flex-wrap items-center gap-1.5">
            <span>
              {edge.basis
                ? BASIS[edge.basis]
                : edge.citation_id
                  ? "Citing sentences"
                  : "Restates a stored record"}
            </span>
            {edge.review_status ? <ReviewBadge status={edge.review_status} /> : null}
          </div>
        </TableCell>
        <TableCell className="align-top text-[0.8125rem]">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {edge.evidence_span_ids.length > 0 ? (
              <EvidenceLinks
                workspaceId={workspaceId}
                spanIds={edge.evidence_span_ids.slice(0, 3)}
              />
            ) : null}
            {edge.relationship_id ? (
              <Button variant="ghost" size="sm" aria-expanded={open} onClick={() => setOpen(!open)}>
                {open ? <ChevronDown /> : <ChevronRight />}
                {open ? "Hide basis" : "Why?"}
              </Button>
            ) : null}
            {other !== centre ? (
              <Button variant="ghost" size="sm" onClick={() => onFocus(other)}>
                <Crosshair />
                Explore from here
              </Button>
            ) : null}
          </div>
        </TableCell>
      </TableRow>
      {open && edge.relationship_id ? (
        <TableRow className="bg-surface-2/50 hover:bg-surface-2/50">
          <TableCell colSpan={5} className="pt-0">
            <RelationshipBasis workspaceId={workspaceId} relationshipId={edge.relationship_id} />
          </TableCell>
        </TableRow>
      ) : null}
    </>
  );
}

function RelationshipBasis({
  workspaceId,
  relationshipId,
}: {
  workspaceId: string;
  relationshipId: string;
}) {
  const api = useApi();
  const relationship = useQuery({
    queryKey: ["w", workspaceId, "relationship", relationshipId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/relationships/{relationship_id}", {
          params: { path: { workspace_id: workspaceId, relationship_id: relationshipId } },
        }),
      ),
  });
  return (
    <QueryState query={relationship} what="relationship">
      {(found) => (
        <div className="grid gap-2 rounded-lg border border-border bg-surface px-4 py-3 text-[0.8125rem]">
          <p className="m-0">
            <strong>{BASIS[found.basis]}</strong>
            {found.inference_rule ? ` by the rule ${found.inference_rule}` : ""}
            {found.derivation ? ` (${found.derivation})` : ""}.
          </p>
          {found.inference_inputs ? (
            <p className="m-0 font-mono text-xs break-all text-fg-subtle">
              Inputs: {JSON.stringify(found.inference_inputs)}
            </p>
          ) : null}
          {found.evidence.length > 0 ? (
            <EvidenceLinks
              workspaceId={workspaceId}
              versionId={found.paper_version_id}
              spanIds={found.evidence.map((link) => link.evidence_span_id)}
            />
          ) : null}
        </div>
      )}
    </QueryState>
  );
}

function Paths({
  workspaceId,
  source,
  target,
}: {
  workspaceId: string;
  source: string;
  target: string;
}) {
  const api = useApi();
  const found = useQuery({
    queryKey: ["w", workspaceId, "paths", source, target],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graph/paths", {
          params: {
            path: { workspace_id: workspaceId },
            query: { source, target, max_depth: 4, limit: 10 },
          },
        }),
      ),
  });
  return (
    <QueryState query={found} what="paths">
      {({ paths: list, truncated }) =>
        list.length === 0 ? (
          <EmptyState title="No path found" icon={Route} compact>
            <p>No path of up to four steps connects them. Try another record.</p>
          </EmptyState>
        ) : (
          <div className="grid gap-3">
            {truncated ? (
              <p className="m-0 text-xs text-fg-subtle">Only the shortest paths are shown.</p>
            ) : null}
            <ol className="m-0 grid list-none gap-3 p-0">
              {list.map((path, index) => (
                <li
                  key={index}
                  className="grid min-w-0 gap-1.5 rounded-lg border border-border bg-surface px-4 py-3"
                >
                  <p className="m-0 text-xs font-medium text-fg-subtle">
                    {path.length === 1 ? "1 step" : `${path.length} steps`}
                  </p>
                  {/* The "path" class marks the chain for tests and tooling. */}
                  <p className="path m-0 text-[0.8125rem] leading-relaxed break-words">
                    {path.nodes.map((node, step) => {
                      const edge = step > 0 ? path.edges[step - 1] : undefined;
                      // Paths may follow an edge against its direction: say which way it points.
                      const forward = edge
                        ? edge.source_node_id === path.nodes[step - 1]?.id
                        : true;
                      return (
                        <span key={`${node.id}-${step}`}>
                          {edge ? (
                            <Step>
                              {" "}
                              {forward ? "→" : "←"} {predicateLabel(edge.predicate)}{" "}
                              {forward ? "→" : "←"}{" "}
                            </Step>
                          ) : null}
                          <NodeName workspaceId={workspaceId} node={node} />
                        </span>
                      );
                    })}
                  </p>
                </li>
              ))}
            </ol>
          </div>
        )
      }
    </QueryState>
  );
}

function Step({ children }: { children: ReactNode }) {
  return <span className="text-accent italic">{children}</span>;
}
