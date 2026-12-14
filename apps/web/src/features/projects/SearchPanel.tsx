import type {
  CommunityLeads,
  RetrievalMode,
  RetrievalPath,
  SearchResponse,
} from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Checkbox,
  EmptyState,
  Field,
  Input,
  Label,
  Select,
  Skeleton,
  Spinner,
} from "@research/ui";
import { useMutation } from "@tanstack/react-query";
import { FileSearch, FileText, Route, Search, SearchX } from "lucide-react";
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
  if (extra.length === 0 && notRun.length === 0 && leads.length === 0) return null;
  return (
    <div className="flex gap-3 rounded-lg border border-border bg-surface-2/50 px-4 py-3">
      <Route aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
      <div className="grid min-w-0 gap-1.5 text-xs leading-relaxed text-fg-muted">
        {extra.length > 0 ? (
          <p className="m-0">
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
          <p className="m-0">
            Routing would also search{" "}
            {notRun.map((path) => `${RETRIEVAL_PATH[path]} (${routing.reasons[path]})`).join("; ")},
            which this workspace does not search by default. Choose it below to include it.
          </p>
        ) : null}
        {leads.map((lead) => (
          <p key={lead.path} className="m-0">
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
    <section aria-labelledby="hits-heading">
      <Card>
        <CardHeader>
          <div className="min-w-0">
            <CardTitle id="hits-heading">{plural(hits.length, "passage")}</CardTitle>
            <CardDescription>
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
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="grid gap-4">
          <Routing workspaceId={workspaceId} response={response} />
          {graph && (graph.anchors.length > 0 || graph.skipped) ? (
            <p className="m-0 text-xs text-fg-muted">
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
            <EmptyState title="Nothing matched" icon={SearchX} compact>
              {coverage.papers_indexed === 0
                ? "None of the project's papers is indexed for search yet. Check the ingestion page."
                : "Try other words, or switch the retrieval to keywords or meaning."}
            </EmptyState>
          ) : (
            <ol className="m-0 grid list-none gap-3 p-0">
              {hits.map((hit, index) => (
                <li
                  key={hit.chunk_id}
                  className="group flex gap-3 rounded-lg border border-border p-4 transition-colors hover:border-border-strong"
                >
                  <span
                    aria-hidden="true"
                    className="inline-flex size-6 shrink-0 items-center justify-center rounded-md bg-surface-2 text-xs font-semibold text-fg-muted tabular-nums"
                  >
                    {index + 1}
                  </span>
                  <div className="grid min-w-0 flex-1 gap-2">
                    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-[0.8125rem]">
                      <Link
                        to={paths.paper(workspaceId, hit.paper_id, {
                          version: hit.paper_version_id,
                        })}
                        className="font-medium text-fg hover:text-accent"
                      >
                        {hit.paper_title}
                      </Link>
                      <span className="text-xs text-fg-subtle">
                        {hit.version_label}
                        {hit.section
                          ? ` · ${hit.section}`
                          : hit.section_kind
                            ? ` · ${humanize(hit.section_kind)}`
                            : ""}{" "}
                        · {pageText(hit.page_start, hit.page_end)}
                      </span>
                      {hit.chunk_type === "table" ? <Badge tone="info">table</Badge> : null}
                    </div>
                    <p className="m-0 line-clamp-6 text-[0.8125rem] leading-relaxed whitespace-pre-wrap text-fg">
                      {hit.text}
                    </p>
                    <div>
                      <Button asChild variant="ghost" size="sm" className="-ml-2">
                        <Link
                          to={paths.reader(workspaceId, hit.paper_version_id, {
                            page: hit.page_start,
                          })}
                        >
                          <FileText />
                          Open in PDF
                        </Link>
                      </Button>
                    </div>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </CardContent>
      </Card>
    </section>
  );
}

function SearchSkeleton() {
  return (
    <Card aria-hidden="true">
      <CardHeader>
        <div className="grid w-full gap-2">
          <Skeleton className="h-5 w-32" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      </CardHeader>
      <CardContent className="grid gap-3">
        {[0, 1, 2].map((item) => (
          <div key={item} className="grid gap-2 rounded-lg border border-border p-4">
            <Skeleton className="h-4 w-1/2" />
            <Skeleton className="h-3 w-full" />
            <Skeleton className="h-3 w-5/6" />
          </div>
        ))}
      </CardContent>
    </Card>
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
    <div className="grid gap-6">
      <section aria-labelledby="search-heading">
        <Card>
          <CardHeader>
            <div className="min-w-0">
              <CardTitle id="search-heading" className="flex items-center gap-2">
                <FileSearch aria-hidden="true" className="size-4 text-fg-subtle" />
                Search passages
              </CardTitle>
              <CardDescription>
                Find the passages of the project's papers that match a query, with the page they are
                on.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent>
            <form role="search" onSubmit={submit} className="grid gap-4">
              <div className="grid gap-1.5">
                <Label htmlFor="search-query">Search the project's papers</Label>
                <div className="flex flex-col gap-2 sm:flex-row">
                  <div className="relative min-w-0 flex-1">
                    <Search
                      aria-hidden="true"
                      className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-subtle"
                    />
                    <Input
                      id="search-query"
                      type="search"
                      required
                      value={query}
                      onChange={(event) => setQuery(event.target.value)}
                      placeholder="e.g. FVD on BAIR Robot Pushing"
                      className="pl-9"
                    />
                  </div>
                  <Button type="submit" disabled={search.isPending}>
                    {search.isPending ? <Spinner className="text-current" /> : <Search />}
                    {search.isPending ? "Searching…" : "Search"}
                  </Button>
                </div>
              </div>
              <div className="flex flex-wrap items-start gap-x-6 gap-y-3 border-t border-border pt-4">
                <Field label="Retrieval" id="search-mode" inline>
                  <Select
                    value={mode}
                    onChange={(event) => setMode(event.target.value as RetrievalMode)}
                    className="w-auto"
                  >
                    <option value="hybrid">Hybrid: keywords and meaning</option>
                    <option value="keyword">Keywords only</option>
                    <option value="dense">Meaning only</option>
                  </Select>
                </Field>
                <fieldset className="m-0 grid min-w-0 gap-2 border-0 p-0">
                  <legend className="mb-2 p-0 text-[0.8125rem] font-medium text-fg">
                    Also search{" "}
                    <span className="font-normal text-fg-subtle">
                      — leave all unchecked to let the question decide.
                    </span>
                  </legend>
                  <div className="flex flex-wrap gap-2">
                    {OPTIONAL_PATHS.map((path) => (
                      <label
                        key={path}
                        htmlFor={`search-path-${path}`}
                        className="inline-flex cursor-pointer items-center gap-2 rounded-md border border-border bg-surface px-2.5 py-1.5 text-[0.8125rem] text-fg-muted transition-colors select-none hover:border-border-strong has-[:checked]:border-accent has-[:checked]:bg-accent-soft/50 has-[:checked]:text-fg"
                      >
                        <Checkbox
                          id={`search-path-${path}`}
                          checked={chosen.includes(path)}
                          onChange={(event) => toggle(path, event.target.checked)}
                        />
                        {RETRIEVAL_PATH[path]}
                      </label>
                    ))}
                  </div>
                </fieldset>
              </div>
            </form>
            <ActionError error={search.error} />
          </CardContent>
        </Card>
      </section>
      {search.isPending && !search.data ? <SearchSkeleton /> : null}
      {search.data ? (
        <SearchResults workspaceId={workspaceId} projectId={project.id} response={search.data} />
      ) : null}
    </div>
  );
}
