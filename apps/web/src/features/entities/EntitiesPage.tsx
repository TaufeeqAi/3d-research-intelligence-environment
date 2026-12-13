import type { MergeCandidate } from "@research/api-client";
import { EmptyState } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { humanize } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";

const ENTITY_TYPES = [
  "method",
  "model",
  "dataset",
  "metric",
  "task",
  "benchmark",
  "software",
  "hardware",
  "researcher",
  "institution",
  "venue",
] as const;
type EntityType = (typeof ENTITY_TYPES)[number];

export function EntitiesPage() {
  const { workspaceId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const api = useApi();
  const can = useCan(workspaceId);
  const type = ENTITY_TYPES.find((t) => t === params.get("type"));
  const q = params.get("q") ?? "";
  const [draft, setDraft] = useState(q);

  const entities = useQuery({
    queryKey: ["w", workspaceId, "entities", type, q],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/entities", {
          params: {
            path: { workspace_id: workspaceId },
            query: { entity_type: type, q: q || undefined, limit: 100 },
          },
        }),
      ),
  });

  function search(event: FormEvent) {
    event.preventDefault();
    const next = new URLSearchParams(params);
    if (draft.trim()) next.set("q", draft.trim());
    else next.delete("q");
    setParams(next);
  }

  function chooseType(value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set("type", value);
    else next.delete("type");
    setParams(next);
  }

  return (
    <div className="stack">
      <PageHeader
        title="Entities"
        description="Methods, datasets, metrics, researchers and the other things papers name, merged across papers when they are the same."
      />
      <form className="form form--inline" onSubmit={search} role="search">
        <label className="field">
          <span>Name</span>
          <input type="search" value={draft} onChange={(event) => setDraft(event.target.value)} />
        </label>
        <label className="field">
          <span>Type</span>
          <select value={type ?? ""} onChange={(event) => chooseType(event.target.value)}>
            <option value="">All types</option>
            {ENTITY_TYPES.map((value) => (
              <option key={value} value={value}>
                {humanize(value)}
              </option>
            ))}
          </select>
        </label>
        <button type="submit">Search</button>
      </form>
      <QueryState query={entities} what="entities">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No entities found" />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Name</th>
                    <th scope="col">Type</th>
                    <th scope="col" className="numeric">
                      Mentions
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((entity) => (
                    <tr key={entity.id}>
                      <td>
                        <Link to={paths.entity(workspaceId, entity.id)}>
                          {entity.canonical_name}
                        </Link>
                        {entity.description ? (
                          <p className="muted small no-margin">{entity.description}</p>
                        ) : null}
                      </td>
                      <td>{humanize(entity.entity_type)}</td>
                      <td className="numeric">{entity.mention_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        }
      </QueryState>
      <MergeCandidates workspaceId={workspaceId} type={type} canMerge={can("review")} />
    </div>
  );
}

function MergeCandidates({
  workspaceId,
  type,
  canMerge,
}: {
  workspaceId: string;
  type: EntityType | undefined;
  canMerge: boolean;
}) {
  const api = useApi();
  const candidates = useQuery({
    queryKey: ["w", workspaceId, "merge-candidates", type],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/entity-merge-candidates", {
          params: { path: { workspace_id: workspaceId }, query: { entity_type: type, limit: 50 } },
        }),
      ),
  });

  return (
    <section className="section" aria-labelledby="merge-heading">
      <h2 id="merge-heading">Possible duplicates</h2>
      <p className="muted small">
        Pairs whose names suggest the same thing. Merging keeps both records and can be reverted.
      </p>
      <QueryState query={candidates} what="possible duplicates">
        {({ items }) =>
          items.length === 0 ? (
            <p className="muted">No possible duplicates.</p>
          ) : (
            <ul className="item-list">
              {items.map((candidate) => (
                <CandidateItem
                  key={`${candidate.entity.id}-${candidate.other.id}`}
                  workspaceId={workspaceId}
                  candidate={candidate}
                  canMerge={canMerge}
                />
              ))}
            </ul>
          )
        }
      </QueryState>
    </section>
  );
}

function CandidateItem({
  workspaceId,
  candidate,
  canMerge,
}: {
  workspaceId: string;
  candidate: MergeCandidate;
  canMerge: boolean;
}) {
  const api = useApi();
  const queryClient = useQueryClient();
  const merge = useMutation({
    mutationFn: ({ source, target }: { source: string; target: string }) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/entities/{entity_id}/merge", {
          params: { path: { workspace_id: workspaceId, entity_id: source } },
          body: {
            target_entity_id: target,
            reason: `Same ${candidate.entity.entity_type}: ${candidate.reason}`,
          },
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "merge-candidates"] });
      await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "entities"] });
    },
  });
  const { entity, other } = candidate;

  return (
    <li className="item">
      <p className="item__title">
        <Link to={paths.entity(workspaceId, entity.id)}>{entity.canonical_name}</Link> and{" "}
        <Link to={paths.entity(workspaceId, other.id)}>{other.canonical_name}</Link>
      </p>
      <p className="item__meta">
        <span className="muted small">
          {humanize(entity.entity_type)} · {candidate.reason}
        </span>
        {canMerge ? (
          <>
            <button
              type="button"
              disabled={merge.isPending}
              onClick={() => merge.mutate({ source: other.id, target: entity.id })}
            >
              Merge into {entity.canonical_name}
            </button>
            <button
              type="button"
              disabled={merge.isPending}
              onClick={() => merge.mutate({ source: entity.id, target: other.id })}
            >
              Merge into {other.canonical_name}
            </button>
          </>
        ) : null}
      </p>
      <ActionError error={merge.error} />
    </li>
  );
}
