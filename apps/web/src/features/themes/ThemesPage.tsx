import type { GraphRagStatus } from "@research/api-client";
import { EmptyState, Notice, StatusBadge } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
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

function BuildButton({ workspaceId, busy }: { workspaceId: string; busy: boolean }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const build = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/graphrag/builds", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "graphrag", "status"] }),
  });
  return (
    <div className="stack">
      <div className="actions">
        <button
          type="button"
          className="button button--primary"
          disabled={busy || build.isPending}
          onClick={() => build.mutate()}
        >
          {build.isPending ? "Requesting…" : "Rebuild the themes"}
        </button>
      </div>
      <ActionError error={build.error} />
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
  const { current, active } = status;
  const latest = status.builds[0];
  const button = canBuild ? <BuildButton workspaceId={workspaceId} busy={active !== null} /> : null;

  return (
    <section aria-labelledby="index-heading" className="section">
      <h2 id="index-heading" className="small-heading">
        Theme index
      </h2>
      {current ? (
        <p className="muted small">
          Version {current.version}, built {formatDate(current.finished_at)} from the knowledge
          graph: {plural(Number(current.counts.communities ?? 0), "group")} on{" "}
          {plural(status.levels.length, "level")}. {reporterText(current)}.
        </p>
      ) : active ? null : (
        <EmptyState title="No themes yet">
          {canBuild
            ? "Build the theme index to group the papers by what they share."
            : "A workspace owner can build the theme index."}
        </EmptyState>
      )}
      {status.stale ? (
        <Notice tone="warning" title="The knowledge graph has changed">
          Papers, entities or reviews changed after this index was built. Answers still use it, and
          say so, until it is rebuilt.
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
        <p className="muted small">
          The last build found nothing changed since version {current?.version ?? "—"}.
        </p>
      ) : null}
      {button}
    </section>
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
    <div className="stack">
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
              <section aria-labelledby="groups-heading" className="section">
                <h2 id="groups-heading">Groups</h2>
                <form className="form form--inline" onSubmit={search} role="search">
                  <label className="field">
                    <span>Name or word</span>
                    <input
                      type="search"
                      value={draft}
                      maxLength={200}
                      onChange={(event) => setDraft(event.target.value)}
                    />
                  </label>
                  <button type="submit">Search</button>
                  <label className="field">
                    <span>Level</span>
                    <select
                      value={level}
                      disabled={Boolean(q)}
                      onChange={(event) => update({ level: Number(event.target.value) })}
                    >
                      {levels.map((item) => (
                        <option key={item.level} value={item.level}>
                          {levelLabel(item.level, deepest)} ({item.communities})
                        </option>
                      ))}
                    </select>
                  </label>
                </form>
                <QueryState query={communities} what="groups">
                  {({ items }) =>
                    items.length === 0 ? (
                      <EmptyState title={q ? "No group matches" : "No groups at this level"} />
                    ) : (
                      <ul className="item-list">
                        {items.map((community) => (
                          <li key={community.id} className="item">
                            <p className="item__title">
                              <Link to={paths.theme(workspaceId, community.id)}>
                                {community.title}
                              </Link>
                            </p>
                            <p className="item__meta">
                              <StatusBadge
                                tone={community.report_kind === "model" ? "pending" : "ok"}
                              >
                                {REPORT_KIND[community.report_kind]}
                              </StatusBadge>
                              <span className="muted small">
                                {plural(community.paper_count, "paper")} ·{" "}
                                {plural(community.entity_count, "entity", "entities")}
                                {q ? ` · ${levelLabel(community.level, deepest)}` : ""}
                              </span>
                            </p>
                            <p className="muted small no-margin">{community.summary}</p>
                          </li>
                        ))}
                      </ul>
                    )
                  }
                </QueryState>
              </section>
            ) : null}
          </>
        )}
      </QueryState>
    </div>
  );
}
