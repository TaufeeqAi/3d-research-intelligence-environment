import type { GraphEdge, GraphNode } from "@research/api-client";
import { EmptyState, Notice } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { ReviewBadge } from "../../components/Badges";
import { EvidenceLinks } from "../../components/EvidenceLink";
import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { errorMessage, unwrap } from "../../lib/api";
import { BASIS, formatDate, humanize, predicateLabel } from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";

/** Where a graph node leads in the app, if anywhere. */
function nodePath(workspaceId: string, node: GraphNode): string | null {
  if (node.node_type === "paper") return paths.paper(workspaceId, node.canonical_id);
  if (node.node_type === "entity") return paths.entity(workspaceId, node.canonical_id);
  return null;
}

function NodeName({ workspaceId, node }: { workspaceId: string; node: GraphNode | undefined }) {
  if (!node) return <span className="muted">unknown node</span>;
  const to = nodePath(workspaceId, node);
  return (
    <span>
      {to ? <Link to={to}>{node.label}</Link> : node.label}{" "}
      <span className="muted small">({humanize(node.node_type)})</span>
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

  return (
    <div className="stack">
      <PageHeader
        title="Explore relationships"
        description="Follow what papers propose, use and measure, and which papers cite which. Every relationship opens to the passage it was read from, or to the rule that inferred it."
      />
      {status.data ? (
        status.data.projection_version === null ? (
          <Notice title="The knowledge graph has not been built yet">
            It is built as papers finish ingestion. An operator can build it at once with the
            rebuild-graph command.
          </Notice>
        ) : (
          <p className="muted small">
            Graph build {status.data.projection_version} · {nodes} nodes · built{" "}
            {formatDate(status.data.built_at)}
          </p>
        )
      ) : null}
      <NodePicker
        workspaceId={workspaceId}
        label="Start from"
        onPick={(node) => set("node", node.id)}
      />
      {nodeId ? (
        <>
          <Neighbourhood
            workspaceId={workspaceId}
            nodeId={nodeId}
            onFocus={(id) => set("node", id)}
          />
          <section className="section" aria-labelledby="paths-heading">
            <h2 id="paths-heading">Paths to another node</h2>
            <NodePicker
              workspaceId={workspaceId}
              label="Find paths to"
              onPick={(node) => set("target", node.id)}
            />
            {targetId ? (
              <Paths workspaceId={workspaceId} source={nodeId} target={targetId} />
            ) : null}
          </section>
        </>
      ) : null}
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
    <div className="stack-sm">
      <form className="form form--inline" onSubmit={submit} role="search" aria-label={label}>
        <label className="field">
          <span>{label}</span>
          <input
            type="search"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="A paper, method, dataset…"
          />
        </label>
        <button type="submit">Find</button>
      </form>
      {q ? (
        found.isError ? (
          <Notice tone="error">{errorMessage(found.error)}</Notice>
        ) : found.data ? (
          found.data.items.length === 0 ? (
            <p className="muted">Nothing in the graph matches “{q}”.</p>
          ) : (
            <ul className="chips" aria-label="Matching nodes">
              {found.data.items.map((node) => (
                <li key={node.id}>
                  <button type="button" className="chip" onClick={() => onPick(node)}>
                    {node.label} <span className="muted small">{humanize(node.node_type)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )
        ) : (
          <p className="loading">Searching…</p>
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
    <section className="section" aria-labelledby="neighbourhood-heading">
      <div className="section__header">
        <h2 id="neighbourhood-heading">Connected records</h2>
        <label className="field field--inline">
          <span>Steps</span>
          <select value={depth} onChange={(event) => setDepth(Number(event.target.value))}>
            <option value={1}>1</option>
            <option value={2}>2</option>
          </select>
        </label>
      </div>
      <QueryState query={subgraph} what="connected records">
        {({ nodes, edges, truncated }) => {
          const byId = new Map(nodes.map((node) => [node.id, node]));
          const centre = byId.get(nodeId);
          return (
            <div className="stack-sm">
              <p>
                Around <NodeName workspaceId={workspaceId} node={centre} />
              </p>
              {truncated ? (
                <Notice>
                  Only part of the neighbourhood is shown; it is larger than the limit.
                </Notice>
              ) : null}
              {edges.length === 0 ? (
                <EmptyState title="No connections" />
              ) : (
                <div className="table-wrap">
                  <table className="table">
                    <thead>
                      <tr>
                        <th scope="col">From</th>
                        <th scope="col">Relationship</th>
                        <th scope="col">To</th>
                        <th scope="col">Basis</th>
                        <th scope="col">Evidence</th>
                      </tr>
                    </thead>
                    <tbody>
                      {edges.map((edge) => (
                        <EdgeRow
                          key={edge.id}
                          workspaceId={workspaceId}
                          edge={edge}
                          byId={byId}
                          centre={nodeId}
                          onFocus={onFocus}
                        />
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          );
        }}
      </QueryState>
    </section>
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
      <tr>
        <td>
          <NodeName workspaceId={workspaceId} node={byId.get(edge.source_node_id)} />
        </td>
        <td className="predicate">{predicateLabel(edge.predicate)}</td>
        <td>
          <NodeName workspaceId={workspaceId} node={byId.get(edge.target_node_id)} />
        </td>
        <td className="small">
          {edge.basis
            ? BASIS[edge.basis]
            : edge.citation_id
              ? "Citing sentences"
              : "Restates a stored record"}
          {edge.review_status ? (
            <>
              {" "}
              <ReviewBadge status={edge.review_status} />
            </>
          ) : null}
        </td>
        <td className="small">
          <div className="actions">
            {edge.evidence_span_ids.length > 0 ? (
              <EvidenceLinks
                workspaceId={workspaceId}
                spanIds={edge.evidence_span_ids.slice(0, 3)}
              />
            ) : null}
            {edge.relationship_id ? (
              <button
                type="button"
                className="button--quiet"
                aria-expanded={open}
                onClick={() => setOpen(!open)}
              >
                {open ? "Hide basis" : "Why?"}
              </button>
            ) : null}
            {other !== centre ? (
              <button type="button" className="button--quiet" onClick={() => onFocus(other)}>
                Explore from here
              </button>
            ) : null}
          </div>
        </td>
      </tr>
      {open && edge.relationship_id ? (
        <tr>
          <td colSpan={5}>
            <RelationshipBasis workspaceId={workspaceId} relationshipId={edge.relationship_id} />
          </td>
        </tr>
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
        <div className="basis">
          <p>
            <strong>{BASIS[found.basis]}</strong>
            {found.inference_rule ? ` by the rule ${found.inference_rule}` : ""}
            {found.derivation ? ` (${found.derivation})` : ""}.
          </p>
          {found.inference_inputs ? (
            <p className="muted small">Inputs: {JSON.stringify(found.inference_inputs)}</p>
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
          <p className="muted">No path of up to four steps connects them.</p>
        ) : (
          <>
            {truncated ? <p className="muted small">Only the shortest paths are shown.</p> : null}
            <ol className="paths">
              {list.map((path, index) => (
                <li key={index} className="item">
                  <p className="muted small">
                    {path.length === 1 ? "1 step" : `${path.length} steps`}
                  </p>
                  <p className="path">
                    {path.nodes.map((node, step) => {
                      const edge = step > 0 ? path.edges[step - 1] : undefined;
                      // Paths may follow an edge against its direction: say which way it points.
                      const forward = edge
                        ? edge.source_node_id === path.nodes[step - 1]?.id
                        : true;
                      return (
                        <span key={`${node.id}-${step}`}>
                          {edge ? (
                            <span className="predicate">
                              {" "}
                              {forward ? "→" : "←"} {predicateLabel(edge.predicate)}{" "}
                              {forward ? "→" : "←"}{" "}
                            </span>
                          ) : null}
                          <NodeName workspaceId={workspaceId} node={node} />
                        </span>
                      );
                    })}
                  </p>
                </li>
              ))}
            </ol>
          </>
        )
      }
    </QueryState>
  );
}
