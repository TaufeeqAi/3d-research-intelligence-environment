import type { EntityMergeEvent } from "@research/api-client";
import { Notice } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { EvidenceLinks } from "../../components/EvidenceLink";
import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, humanize, predicateLabel } from "../../lib/format";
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
        <div className="stack">
          <PageHeader
            context={<Link to={paths.entities(workspaceId)}>Entities</Link>}
            title={entity.canonical_name}
            description={`${humanize(entity.entity_type)}${aliases.length > 0 ? ` · also written ${aliases.join(", ")}` : ""}`}
          />
          {entity.status === "merged" && entity.merged_into_id ? (
            <Notice title="Merged">
              This entity was merged into{" "}
              <Link to={paths.entity(workspaceId, entity.merged_into_id)}>another entity</Link>; its
              papers are listed there.
            </Notice>
          ) : null}
          <section className="section" aria-labelledby="entity-papers">
            <h2 id="entity-papers">Papers</h2>
            {papers.isError ? (
              <p className="muted">
                The knowledge graph has not been built for this workspace yet.
              </p>
            ) : (
              <QueryState query={papers} what="papers">
                {({ items }) =>
                  items.length === 0 ? (
                    <p className="muted">No paper in this workspace is connected to it yet.</p>
                  ) : (
                    <ul className="item-list">
                      {items.map((item) => (
                        <li key={item.paper.id} className="item">
                          <p className="item__title">
                            {item.paper.paper_id ? (
                              <Link to={paths.paper(workspaceId, item.paper.paper_id)}>
                                {item.paper.label}
                              </Link>
                            ) : (
                              item.paper.label
                            )}
                          </p>
                          <p className="item__meta">
                            <span className="muted small">
                              {item.predicates.map(predicateLabel).join(", ")}
                            </span>
                            <EvidenceLinks
                              workspaceId={workspaceId}
                              spanIds={item.evidence_span_ids.slice(0, 5)}
                            />
                          </p>
                        </li>
                      ))}
                    </ul>
                  )
                }
              </QueryState>
            )}
          </section>
          <section className="section" aria-labelledby="entity-history">
            <h2 id="entity-history">Merge history</h2>
            {merges.length === 0 ? (
              <p className="muted">Never merged.</p>
            ) : (
              <ul className="item-list">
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
          </section>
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
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["w", workspaceId] }),
  });
  const isRevert = event.reverts_event_id !== null;
  const other =
    event.source_entity_id === entityId ? event.target_entity_id : event.source_entity_id;

  return (
    <li className="item">
      <p className="item__title">
        {isRevert ? "Merge reverted" : "Merged"} with{" "}
        <Link to={paths.entity(workspaceId, other)}>another entity</Link>
      </p>
      <p className="item__meta">
        <span className="muted small">
          {formatDate(event.created_at)} · {event.reason}
        </span>
        {canRevert && event.reversible && !isRevert ? (
          <button type="button" disabled={revert.isPending} onClick={() => revert.mutate()}>
            Revert this merge
          </button>
        ) : null}
      </p>
      <ActionError error={revert.error} />
    </li>
  );
}
