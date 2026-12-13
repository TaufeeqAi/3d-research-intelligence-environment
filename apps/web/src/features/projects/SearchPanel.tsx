import type {
  CommunityLeads,
  RetrievalMode,
  RetrievalPath,
  SearchResponse,
} from "@research/api-client";
import { EmptyState } from "@research/ui";
import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";

import { ActionError } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { RETRIEVAL_PATH, humanize, plural } from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject } from "./hooks";
import { ReportedResults } from "./ReportedResults";

/** The paths a search may add to the text; with none chosen, the router decides. */
const OPTIONAL_PATHS: RetrievalPath[] = [
  "structured",
  "graph",
  "graphrag_local",
  "graphrag_global",
];

const SKIPPED: Record<string, string> = {
  no_index: "the workspace has no theme index yet",
  no_names: "the query names nothing in the knowledge graph",
  no_community_in_scope: "no theme holds papers of this project",
};

function Routing({ workspaceId, response }: { workspaceId: string; response: SearchResponse }) {
  const routing = response.routing;
  if (!routing) return null;
  const extra = routing.paths.filter((path) => path !== "text");
  const notRun = routing.proposed.filter((path) => !routing.paths.includes(path));
  const leads = [response.graphrag_local, response.graphrag_global].filter(
    (item): item is CommunityLeads => Boolean(item),
  );
  return (
    <div className="stack">
      {extra.length > 0 ? (
        <p className="muted small no-margin">
          Also searched:{" "}
          {extra
            .map((path) =>
              routing.reasons[path]
                ? `${RETRIEVAL_PATH[path]} (${routing.reasons[path]})`
                : RETRIEVAL_PATH[path],
            )
            .join("; ")}
          .
        </p>
      ) : null}
      {notRun.length > 0 ? (
        <p className="muted small no-margin">
          Routing would also search{" "}
          {notRun.map((path) => `${RETRIEVAL_PATH[path]} (${routing.reasons[path]})`).join("; ")},
          which this workspace does not search by default. Choose it below to include it.
        </p>
      ) : null}
      {leads.map((lead) => (
        <p key={lead.path} className="muted small no-margin">
          {RETRIEVAL_PATH[lead.path]}:{" "}
          {lead.skipped
            ? `nothing added, because ${SKIPPED[lead.skipped] ?? humanize(lead.skipped)}.`
            : `${plural(lead.chunks, "passage")} from `}
          {lead.skipped
            ? null
            : lead.communities.map((community, index) => (
                <span key={community.id}>
                  {index > 0 ? ", " : ""}
                  <Link to={paths.theme(workspaceId, community.id)}>{community.title}</Link>
                </span>
              ))}
          {lead.skipped ? null : "."}
          {lead.stale ? " The theme index is older than the knowledge graph." : ""}
        </p>
      ))}
    </div>
  );
}

function pageText(start: number, end: number): string {
  return start === end ? `page ${start}` : `pages ${start}–${end}`;
}

function SearchResults({
  workspaceId,
  projectId,
  response,
}: {
  workspaceId: string;
  projectId: string;
  response: SearchResponse;
}) {
  const { coverage, hits, graph, structured } = response;
  return (
    <section aria-labelledby="hits-heading" className="section">
      <h2 id="hits-heading">{plural(hits.length, "passage")}</h2>
      <p className="muted small">
        {response.mode} retrieval over {plural(coverage.papers_indexed, "indexed paper")} of{" "}
        {coverage.papers_in_scope} in the project;{" "}
        {plural(response.candidates_considered, "candidate")} considered
        {response.duplicates_removed > 0
          ? `, ${response.duplicates_removed} duplicates removed`
          : ""}
        {response.reranker ? `, reranked by ${response.reranker}` : ""}.
        {response.plan.queries.length > 1
          ? ` Queries: ${response.plan.queries.map((query) => `“${query.text}”`).join(", ")}.`
          : ""}
      </p>
      <Routing workspaceId={workspaceId} response={response} />
      {graph && (graph.anchors.length > 0 || graph.skipped) ? (
        <p className="muted small">
          {graph.skipped
            ? `The knowledge graph was not used: ${graph.skipped}.`
            : `The knowledge graph linked the query to ${graph.anchors.map((anchor) => anchor.name).join(", ")} and added ${plural(graph.chunks, "passage")}.`}
        </p>
      ) : null}
      {structured && structured.comparisons.length > 0 ? (
        <ReportedResults
          workspaceId={workspaceId}
          runId={response.retrieval_run_id}
          projectId={projectId}
          comparisons={structured.comparisons}
        />
      ) : null}
      {hits.length === 0 ? (
        <EmptyState title="Nothing matched">
          {coverage.papers_indexed === 0
            ? "None of the project's papers is indexed for search yet. Check the ingestion page."
            : "Try other words, or switch the retrieval to keywords or meaning."}
        </EmptyState>
      ) : (
        <ol className="item-list hits">
          {hits.map((hit) => (
            <li key={hit.chunk_id} className="item">
              <div className="item__meta">
                <Link
                  to={paths.paper(workspaceId, hit.paper_id, { version: hit.paper_version_id })}
                  className="item__title"
                >
                  {hit.paper_title}
                </Link>
                <span className="muted small">
                  {" "}
                  · {hit.version_label}
                  {hit.section
                    ? ` · ${hit.section}`
                    : hit.section_kind
                      ? ` · ${humanize(hit.section_kind)}`
                      : ""}{" "}
                  · {pageText(hit.page_start, hit.page_end)}
                  {hit.chunk_type === "table" ? " · table" : ""}
                </span>
              </div>
              <p className="hit__text">{hit.text}</p>
              <Link
                className="evidence-link"
                to={paths.reader(workspaceId, hit.paper_version_id, { page: hit.page_start })}
              >
                Open in PDF
              </Link>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

export function SearchPanel() {
  const { workspaceId, project } = useProject();
  const api = useApi();
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<RetrievalMode>("hybrid");
  const [chosen, setChosen] = useState<RetrievalPath[]>([]);
  const search = useMutation({
    mutationFn: (text: string) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/search", {
          params: { path: { workspace_id: workspaceId, project_id: project.id } },
          // Paths chosen here run exactly as chosen; with none, the router decides.
          body: {
            query: text,
            mode,
            use_graph: false,
            ...(chosen.length > 0 ? { paths: chosen } : {}),
          },
        }),
      ),
  });

  function toggle(path: RetrievalPath, on: boolean) {
    setChosen((current) =>
      on
        ? OPTIONAL_PATHS.filter((item) => item === path || current.includes(item))
        : current.filter((item) => item !== path),
    );
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const text = query.trim();
    if (text) search.mutate(text);
  }

  return (
    <div className="stack">
      <section aria-labelledby="search-heading" className="section">
        <h2 id="search-heading">Search passages</h2>
        <form className="form" role="search" onSubmit={submit}>
          <div className="field">
            <label htmlFor="search-query">Search the project's papers</label>
            <input
              id="search-query"
              type="search"
              required
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>
          <div className="form--inline">
            <div className="field field--inline">
              <label htmlFor="search-mode">Retrieval</label>
              <select
                id="search-mode"
                value={mode}
                onChange={(event) => setMode(event.target.value as RetrievalMode)}
              >
                <option value="hybrid">Hybrid: keywords and meaning</option>
                <option value="keyword">Keywords only</option>
                <option value="dense">Meaning only</option>
              </select>
            </div>
          </div>
          <fieldset className="fieldset">
            <legend>Also search</legend>
            <p className="muted small no-margin">Leave all unchecked to let the question decide.</p>
            {OPTIONAL_PATHS.map((path) => (
              <div key={path} className="field field--inline">
                <input
                  id={`search-path-${path}`}
                  type="checkbox"
                  checked={chosen.includes(path)}
                  onChange={(event) => toggle(path, event.target.checked)}
                />
                <label htmlFor={`search-path-${path}`}>{RETRIEVAL_PATH[path]}</label>
              </div>
            ))}
          </fieldset>
          <div className="actions">
            <button type="submit" className="button button--primary" disabled={search.isPending}>
              {search.isPending ? "Searching…" : "Search"}
            </button>
          </div>
        </form>
        <ActionError error={search.error} />
      </section>
      {search.data ? (
        <SearchResults workspaceId={workspaceId} projectId={project.id} response={search.data} />
      ) : null}
    </div>
  );
}
