import type { Entity, MergeCandidate } from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  DataTable,
  EmptyState,
  Field,
  Input,
  Panel,
  Select,
  toast,
  type Column,
} from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Boxes, CircleCheck, GitMerge, Search } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { humanize, plural } from "../../lib/format";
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

function entityColumns(workspaceId: string): Column<Entity>[] {
  return [
    {
      id: "name",
      header: "Name",
      rowHeader: true,
      sortValue: (entity) => entity.canonical_name,
      className: "min-w-[16rem] max-w-[36rem]",
      cell: (entity) => (
        <div className="min-w-0">
          <Link
            to={paths.entity(workspaceId, entity.id)}
            className="font-medium text-fg hover:text-accent"
          >
            {entity.canonical_name}
          </Link>
          {entity.description ? (
            <p className="m-0 line-clamp-2 text-xs text-fg-subtle">{entity.description}</p>
          ) : null}
        </div>
      ),
    },
    {
      id: "type",
      header: "Type",
      sortValue: (entity) => entity.entity_type,
      className: "whitespace-nowrap",
      cell: (entity) => (
        <Badge tone="outline" className="capitalize">
          {humanize(entity.entity_type)}
        </Badge>
      ),
    },
    {
      id: "mentions",
      header: "Mentions",
      align: "right",
      sortValue: (entity) => entity.mention_count,
      className: "w-28 text-fg-muted",
      cell: (entity) => entity.mention_count,
    },
  ];
}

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
    <div className="grid gap-6">
      <PageHeader
        title="Entities"
        description="Methods, datasets, metrics, researchers and the other things papers name, merged across papers when they are the same."
      />
      <Card>
        <form
          className="flex flex-wrap items-end gap-3 border-b border-border px-5 py-3"
          onSubmit={search}
          role="search"
        >
          <Field label="Name" className="w-full max-w-xs">
            <Input
              type="search"
              placeholder="Search by name"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
            />
          </Field>
          <Field label="Type" className="w-48">
            <Select value={type ?? ""} onChange={(event) => chooseType(event.target.value)}>
              <option value="">All types</option>
              {ENTITY_TYPES.map((value) => (
                <option key={value} value={value}>
                  {humanize(value)}
                </option>
              ))}
            </Select>
          </Field>
          <Button type="submit">
            <Search />
            Search
          </Button>
          {entities.data ? (
            <p className="m-0 ml-auto self-center text-xs text-fg-subtle">
              {entities.data.items.length >= 100
                ? "The first 100 matches"
                : plural(entities.data.items.length, "entity", "entities")}
            </p>
          ) : null}
        </form>
        {entities.isPending || entities.isError ? (
          <div className="px-5 py-3">
            <QueryState query={entities} what="entities">
              {() => null}
            </QueryState>
          </div>
        ) : entities.data.items.length === 0 ? (
          <div className="p-5">
            <EmptyState title="No entities found" icon={Boxes}>
              <p>
                {q || type
                  ? "Nothing matches this search. Try another name or all types."
                  : "Entities appear as papers are ingested and extracted."}
              </p>
            </EmptyState>
          </div>
        ) : (
          <DataTable
            caption="Entities"
            columns={entityColumns(workspaceId)}
            rows={entities.data.items}
            rowKey={(entity) => entity.id}
          />
        )}
      </Card>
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
    <Panel
      title="Possible duplicates"
      description="Pairs whose names suggest the same thing. Merging keeps both records and can be reverted."
    >
      <QueryState query={candidates} what="possible duplicates">
        {({ items }) =>
          items.length === 0 ? (
            <p className="m-0 flex items-center gap-2 text-[0.8125rem] text-fg-muted">
              <CircleCheck aria-hidden="true" className="size-4 text-success" />
              No possible duplicates.
            </p>
          ) : (
            <ul className="m-0 grid list-none gap-2 p-0">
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
    </Panel>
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
  const { entity, other } = candidate;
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
    onSuccess: async (_merged, { target }) => {
      const into = target === entity.id ? entity.canonical_name : other.canonical_name;
      toast.success(`Merged into ${into}`, { description: "The merge can be reverted." });
      await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "merge-candidates"] });
      await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "entities"] });
    },
  });

  return (
    <li className="rounded-xl border border-border bg-surface p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="m-0 font-medium text-fg">
            <Link to={paths.entity(workspaceId, entity.id)}>{entity.canonical_name}</Link>
            <span className="text-fg-muted"> and </span>
            <Link to={paths.entity(workspaceId, other.id)}>{other.canonical_name}</Link>
          </p>
          <p className="m-0 mt-1 flex flex-wrap items-center gap-2 text-xs text-fg-muted">
            <Badge tone="outline" className="capitalize">
              {humanize(entity.entity_type)}
            </Badge>
            {candidate.reason}
          </p>
        </div>
        {canMerge ? (
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              disabled={merge.isPending}
              onClick={() => merge.mutate({ source: other.id, target: entity.id })}
            >
              <GitMerge />
              Merge into {entity.canonical_name}
            </Button>
            <Button
              size="sm"
              disabled={merge.isPending}
              onClick={() => merge.mutate({ source: entity.id, target: other.id })}
            >
              <GitMerge />
              Merge into {other.canonical_name}
            </Button>
          </div>
        ) : null}
      </div>
      <ActionError error={merge.error} />
    </li>
  );
}
