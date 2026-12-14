import type { GraphRagStatus } from "@research/api-client";
import {
  Button,
  EmptyState,
  Field,
  Input,
  Notice,
  Panel,
  Select,
  StatusBadge,
  toast,
} from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Boxes, FileText, RefreshCw, Search, SearchX, Shapes, X } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { REPORT_KIND, reporterText, useThemeIndex } from "./hooks";

function levelLabel(level: number, deepest: number): string {
  if (level === 0) return "Broadest groups";
  if (level === deepest) return "Most specific groups";
  return `Level ${level + 1}`;
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-fg-subtle">{label}</dt>
      <dd className="m-0 mt-0.5 text-[0.875rem] font-medium text-fg">{children}</dd>
    </div>
  );
}

/** What the current index is, how fresh it is, and what happened to the latest request. */
function IndexStatus({
  workspaceId,
  status,
  canBuild,
}: {
  workspaceId: string;
  status: GraphRagStatus;
  canBuild: boolean;
}) {
  const api = useApi();
  const queryClient = useQueryClient();
  const build = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/graphrag/builds", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    onSuccess: () => {
      toast.success("Theme rebuild requested");
      return queryClient.invalidateQueries({
        queryKey: ["w", workspaceId, "graphrag", "status"],
      });
    },
  });
  const { current, active } = status;
  const latest = status.builds[0];

  return (
    <Panel
      title="Theme index"
      description="Groups found in the knowledge graph, with a summary of each."
      actions={
        canBuild ? (
          <Button
            variant="primary"
            size="sm"
            disabled={active !== null || build.isPending}
            onClick={() => build.mutate()}
          >
            <RefreshCw className={build.isPending ? "animate-spin" : undefined} />
            {build.isPending ? "Requesting…" : "Rebuild the themes"}
          </Button>
        ) : null
      }
    >
      <div className="grid gap-4">
        {current ? (
          <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
            <Fact label="Version">{current.version}</Fact>
            <Fact label="Built">{formatDate(current.finished_at)}</Fact>
            <Fact label="Groups">{plural(Number(current.counts.communities ?? 0), "group")}</Fact>
            <Fact label="Levels">{plural(status.levels.length, "level")}</Fact>
            <div className="col-span-full min-w-0">
              <dt className="sr-only">Summaries</dt>
              <dd className="m-0 text-[0.8125rem] text-fg-muted">{reporterText(current)}.</dd>
            </div>
          </dl>
        ) : active ? null : (
          <EmptyState title="No themes yet" icon={Shapes} compact>
            {canBuild
              ? "Build the theme index to group the papers by what they share."
              : "A workspace owner can build the theme index."}
          </EmptyState>
        )}
        {status.stale ? (
          <Notice tone="warning" title="The knowledge graph has changed">
            Papers, entities or reviews changed after this index was built. Answers still use it,
            and say so, until it is rebuilt.
          </Notice>
        ) : null}
        {active ? (
          <Notice tone="info" title="A new build is under way">
            {active.status === "requested"
              ? `Requested ${formatDate(active.created_at)}; waiting for the worker.`
              : `Running since ${formatDate(active.started_at)}.`}
          </Notice>
        ) : null}
        {latest?.status === "failed" ? (
          <Notice tone="error" title="The last build failed">
            {String(latest.error?.message ?? "The build stopped without finishing.")}
          </Notice>
        ) : null}
        {latest?.status === "skipped" ? (
          <p className="m-0 text-[0.8125rem] text-fg-muted">
            The last build found nothing changed since version {current?.version ?? "—"}.
          </p>
        ) : null}
        <ActionError error={build.error} />
      </div>
    </Panel>
  );
}

export function ThemesPage() {
  const { workspaceId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const api = useApi();
  const can = useCan(workspaceId);
  const index = useThemeIndex(workspaceId);
  const levelParam = params.get("level");
  const level = levelParam !== null && /^\d+$/.test(levelParam) ? Number(levelParam) : 0;
  const q = params.get("q") ?? "";
  const [draft, setDraft] = useState(q);
  const levels = index.data?.levels ?? [];
  const deepest = levels.length > 0 ? Math.max(...levels.map((item) => item.level)) : 0;

  const communities = useQuery({
    queryKey: ["w", workspaceId, "graphrag", "communities", index.data?.current?.id, level, q],
    enabled: Boolean(index.data?.current),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graphrag/communities", {
          params: {
            path: { workspace_id: workspaceId },
            // A search looks through every level; browsing shows one.
            query: q ? { q, limit: 100 } : { level, limit: 100 },
          },
        }),
      ),
  });

  function update(next: { level?: number; q?: string }) {
    const search = new URLSearchParams(params);
    for (const [key, value] of Object.entries(next)) {
      if (value === undefined || value === "") search.delete(key);
      else search.set(key, String(value));
    }
    setParams(search);
  }

  function search(event: FormEvent) {
    event.preventDefault();
    update({ q: draft.trim() });
  }

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Themes"
        description="Groups of papers and the methods, datasets and metrics they share, found in the knowledge graph. The summaries are generated guides, not evidence: each finding links to the passages it rests on, and answers cite only those passages."
      />
      <QueryState query={index} what="theme index">
        {(status) => (
          <>
            <IndexStatus
              workspaceId={workspaceId}
              status={status}
              canBuild={can("manage_workspaces")}
            />
            {status.current ? (
              <Panel title="Groups" flush>
                <div className="flex flex-wrap items-end gap-3 border-b border-border px-5 py-4">
                  <form
                    className="flex min-w-0 flex-1 basis-80 items-end gap-2"
                    onSubmit={search}
                    role="search"
                  >
                    <Field label="Name or word" className="min-w-0 flex-1">
                      <Input
                        type="search"
                        value={draft}
                        maxLength={200}
                        onChange={(event) => setDraft(event.target.value)}
                        placeholder="nuScenes, diffusion, FVD…"
                      />
                    </Field>
                    <Button type="submit">
                      <Search />
                      Search
                    </Button>
                    {q ? (
                      <Button
                        variant="ghost"
                        onClick={() => {
                          setDraft("");
                          update({ q: "" });
                        }}
                      >
                        <X />
                        Clear
                      </Button>
                    ) : null}
                  </form>
                  <Field label="Level" className="w-full sm:w-64">
                    <Select
                      value={level}
                      disabled={Boolean(q)}
                      onChange={(event) => update({ level: Number(event.target.value) })}
                    >
                      {levels.map((item) => (
                        <option key={item.level} value={item.level}>
                          {levelLabel(item.level, deepest)} ({item.communities})
                        </option>
                      ))}
                    </Select>
                  </Field>
                </div>
                <div className="px-5 py-4">
                  <QueryState query={communities} what="groups">
                    {({ items }) =>
                      items.length === 0 ? (
                        <EmptyState
                          title={q ? "No group matches" : "No groups at this level"}
                          icon={q ? SearchX : Boxes}
                          compact
                        >
                          {q ? <p>Try another word, or clear the search.</p> : null}
                        </EmptyState>
                      ) : (
                        <ul className="m-0 grid list-none gap-3 p-0 lg:grid-cols-2">
                          {items.map((community) => (
                            <li
                              key={community.id}
                              className="grid min-w-0 content-start gap-2 rounded-lg border border-border bg-surface px-4 py-3 transition-colors hover:border-border-strong"
                            >
                              <p className="m-0 line-clamp-2 font-semibold">
                                <Link to={paths.theme(workspaceId, community.id)}>
                                  {community.title}
                                </Link>
                              </p>
                              <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
                                <StatusBadge
                                  tone={community.report_kind === "model" ? "pending" : "ok"}
                                >
                                  {REPORT_KIND[community.report_kind]}
                                </StatusBadge>
                                <span className="inline-flex items-center gap-1 text-xs text-fg-subtle">
                                  <FileText aria-hidden="true" className="size-3.5" />
                                  <span>
                                    {plural(community.paper_count, "paper")} ·{" "}
                                    {plural(community.entity_count, "entity", "entities")}
                                    {q ? ` · ${levelLabel(community.level, deepest)}` : ""}
                                  </span>
                                </span>
                              </div>
                              <p className="m-0 line-clamp-3 text-[0.8125rem] text-fg-muted">
                                {community.summary}
                              </p>
                            </li>
                          ))}
                        </ul>
                      )
                    }
                  </QueryState>
                </div>
              </Panel>
            ) : null}
          </>
        )}
      </QueryState>
    </div>
  );
}
