import type { EntityMergeEvent } from "@research/api-client";
import { Badge, Button, EmptyState, Notice, Panel, toast } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, GitMerge, History, Network, Undo2 } from "lucide-react";
import { Link, useParams } from "react-router";

import { EvidenceLinks } from "../../components/EvidenceLink";
import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, formatRelative, humanize, plural, predicateLabel } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";

export function EntityPage() {
  const { workspaceId = "", entityId = "" } = useParams();
  const api = useApi();
  const can = useCan(workspaceId);
  const path = { workspace_id: workspaceId, entity_id: entityId };
  const history = useQuery({
    queryKey: ["w", workspaceId, "entity", entityId, "history"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/entities/{entity_id}/history", {
          params: { path },
        }),
      ),
  });
  const papers = useQuery({
    queryKey: ["w", workspaceId, "entity", entityId, "papers"],
    retry: false,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/entities/{entity_id}/papers", {
          params: { path, query: { limit: 100 } },
        }),
      ),
  });

  return (
    <QueryState query={history} what="entity">
      {({ entity, aliases, merges }) => (
        <div className="grid gap-6">
          <PageHeader
            context={<Link to={paths.entities(workspaceId)}>Entities</Link>}
            title={entity.canonical_name}
            meta={
              <>
                <Badge tone="accent" className="capitalize">
                  {humanize(entity.entity_type)}
                </Badge>
                {entity.status !== "active" ? (
                  <Badge tone="warning" className="capitalize">
                    {humanize(entity.status)}
                  </Badge>
                ) : null}
              </>
            }
            description={`${humanize(entity.entity_type)}${aliases.length > 0 ? ` · also written ${aliases.join(", ")}` : ""}`}
            actions={
              <Button asChild>
                <Link to={paths.explore(workspaceId)}>
                  <Network />
                  Explore the graph
                </Link>
              </Button>
            }
          />
          {entity.status === "merged" && entity.merged_into_id ? (
            <Notice title="Merged">
              This entity was merged into{" "}
              <Link to={paths.entity(workspaceId, entity.merged_into_id)}>another entity</Link>; its
              papers are listed there.
            </Notice>
          ) : null}
          <Panel
            title="Papers"
            description={
              papers.data
                ? `${plural(papers.data.items.length, "paper")} connected to this ${humanize(entity.entity_type)}, each with its evidence.`
                : "Papers connected to it in the knowledge graph."
            }
          >
            {papers.isError ? (
              <EmptyState title="No knowledge graph yet" icon={Network} compact>
                <p>The knowledge graph has not been built for this workspace yet.</p>
              </EmptyState>
            ) : (
              <QueryState query={papers} what="papers">
                {({ items }) =>
                  items.length === 0 ? (
                    <EmptyState title="No connected papers" icon={FileText} compact>
                      <p>No paper in this workspace is connected to it yet.</p>
                    </EmptyState>
                  ) : (
                    <ul className="m-0 grid list-none divide-y divide-border p-0">
                      {items.map((item) => (
                        <li
                          key={item.paper.id}
                          className="flex flex-wrap items-start gap-3 py-3 first:pt-0 last:pb-0"
                        >
                          <span
                            aria-hidden="true"
                            className="mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-fg-subtle"
                          >
                            <FileText className="size-4" />
                          </span>
                          <div className="min-w-0 flex-1">
                            <p className="m-0 font-medium text-fg">
                              {item.paper.paper_id ? (
                                <Link
                                  to={paths.paper(workspaceId, item.paper.paper_id)}
                                  className="text-fg hover:text-accent"
                                >
                                  {item.paper.label}
                                </Link>
                              ) : (
                                item.paper.label
                              )}
                            </p>
                            <div className="mt-1 flex flex-wrap items-center gap-2 text-[0.8125rem]">
                              {item.predicates.map((predicate) => (
                                <Badge key={predicate} tone="outline">
                                  {predicateLabel(predicate)}
                                </Badge>
                              ))}
                              <EvidenceLinks
                                workspaceId={workspaceId}
                                spanIds={item.evidence_span_ids.slice(0, 5)}
                              />
                            </div>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )
                }
              </QueryState>
            )}
          </Panel>
          <Panel
            title="Merge history"
            description="Every merge keeps both records and can be reverted."
          >
            {merges.length === 0 ? (
              <p className="m-0 flex items-center gap-2 text-[0.8125rem] text-fg-muted">
                <History aria-hidden="true" className="size-4" />
                Never merged.
              </p>
            ) : (
              <ul className="m-0 grid list-none gap-2 p-0">
                {merges.map((event) => (
                  <MergeItem
                    key={event.id}
                    workspaceId={workspaceId}
                    entityId={entityId}
                    event={event}
                    canRevert={can("review")}
                  />
                ))}
              </ul>
            )}
          </Panel>
        </div>
      )}
    </QueryState>
  );
}

function MergeItem({
  workspaceId,
  entityId,
  event,
  canRevert,
}: {
  workspaceId: string;
  entityId: string;
  event: EntityMergeEvent;
  canRevert: boolean;
}) {
  const api = useApi();
  const queryClient = useQueryClient();
  const revert = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/entity-merges/{event_id}/revert", {
          params: { path: { workspace_id: workspaceId, event_id: event.id } },
          body: { reason: "Reverted from the entity page" },
        }),
      ),
    onSuccess: async () => {
      toast.success("Merge reverted");
      await queryClient.invalidateQueries({ queryKey: ["w", workspaceId] });
    },
  });
  const isRevert = event.reverts_event_id !== null;
  const other =
    event.source_entity_id === entityId ? event.target_entity_id : event.source_entity_id;

  return (
    <li className="flex flex-wrap items-start gap-3 rounded-xl border border-border bg-surface p-4">
      <span
        aria-hidden="true"
        className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-fg-muted"
      >
        {isRevert ? <Undo2 className="size-4" /> : <GitMerge className="size-4" />}
      </span>
      <div className="min-w-0 flex-1">
        <p className="m-0 font-medium text-fg">
          {isRevert ? "Merge reverted" : "Merged"} with{" "}
          <Link to={paths.entity(workspaceId, other)}>another entity</Link>
        </p>
        <p className="m-0 mt-0.5 text-xs text-fg-muted">
          <span title={formatDate(event.created_at)}>{formatRelative(event.created_at)}</span> ·{" "}
          {event.reason}
        </p>
        <ActionError error={revert.error} />
      </div>
      {canRevert && event.reversible && !isRevert ? (
        <Button size="sm" disabled={revert.isPending} onClick={() => revert.mutate()}>
          <Undo2 />
          Revert this merge
        </Button>
      ) : null}
    </li>
  );
}
