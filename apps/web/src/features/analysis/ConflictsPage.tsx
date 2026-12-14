import type {
  ConflictAssessment,
  ConflictDiscovery,
  ConflictOrigin,
  ConflictStatus,
  ConflictType,
} from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Field,
  Notice,
  Select,
  Spinner,
  StatusBadge,
  toast,
} from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Bot,
  FunnelX,
  GitCompareArrows,
  ScanSearch,
  Table2,
  UserRound,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject } from "../projects/hooks";
import { ClaimLimitNote, ClaimPicker } from "./ClaimPicker";
import { keys, useConflicts, useProjectClaims } from "./hooks";
import {
  CONFLICT_ORIGIN,
  CONFLICT_STATUS,
  CONFLICT_TYPE,
  CONFLICT_TYPES,
  shownType,
  sideSummary,
} from "./labels";
import { Disclosure, IconTile, Meta, SectionHeader } from "./parts";

/** One row for an assessment: its two sides, what was decided or proposed, and by whom. */
export function AssessmentItem({
  workspaceId,
  projectId,
  assessment,
}: {
  workspaceId: string;
  projectId: string;
  assessment: ConflictAssessment;
}) {
  const a = sideSummary(assessment, "a");
  const b = sideSummary(assessment, "b");
  const type = shownType(assessment);
  const status = CONFLICT_STATUS[assessment.status];
  const OriginIcon = assessment.origin === "system_detected" ? Bot : UserRound;
  return (
    <li className="flex items-start gap-3 px-5 py-3.5 hover:bg-surface-2/50">
      <IconTile
        icon={GitCompareArrows}
        tone={
          assessment.status === "candidate" || assessment.status === "under_review"
            ? "warning"
            : "neutral"
        }
      />
      <div className="min-w-0 flex-1">
        <Link
          to={paths.conflict(workspaceId, projectId, assessment.id)}
          className="line-clamp-2 font-medium break-words text-fg hover:text-accent hover:no-underline"
        >
          {a.label} <span className="font-normal text-fg-subtle">versus</span> {b.label}
        </Link>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1">
          <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
          {type ? (
            <Badge tone={type.decided ? "accent" : "outline"} className="whitespace-normal">
              {CONFLICT_TYPE[type.type]}
              <span className="font-normal opacity-80">
                ({type.decided ? "decided by a reviewer" : "proposed by the rules"})
              </span>
            </Badge>
          ) : null}
          <Meta className="inline-flex items-center gap-1">
            <OriginIcon aria-hidden="true" className="size-3.5" />
            {CONFLICT_ORIGIN[assessment.origin]} · {formatDate(assessment.created_at)}
          </Meta>
        </div>
      </div>
      <ArrowRight
        aria-hidden="true"
        className="mt-2 hidden size-4 shrink-0 text-fg-subtle sm:block"
      />
    </li>
  );
}

function DiscoveryReport({ discovery }: { discovery: ConflictDiscovery }) {
  return (
    <Notice tone="info" title={`${plural(discovery.created.length, "new candidate")} to review`}>
      The rules ({discovery.rules}) compared {plural(discovery.results_considered, "result")} and{" "}
      {plural(discovery.claims_considered, "claim")} and found{" "}
      {plural(discovery.pairs_found, "pair")} worth a reviewer's time;{" "}
      {plural(discovery.already_assessed, "pair")} already had an assessment.
      {discovery.truncated
        ? " More pairs were found than are written per run; run it again."
        : ""}{" "}
      A candidate is not a conflict: a person decides.
    </Notice>
  );
}

/** Open an assessment of two claims in the project's scope: its own or its papers'. */
function ClaimPairForm({ workspaceId, projectId }: { workspaceId: string; projectId: string }) {
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const claims = useProjectClaims(workspaceId, projectId);
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const open = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts", {
          params: { path: { workspace_id: workspaceId, project_id: projectId } },
          body: { side_a: { type: "claim", id: first }, side_b: { type: "claim", id: second } },
        }),
      ),
    onSuccess: (detail) => {
      void queryClient.invalidateQueries({ queryKey: keys.conflicts(workspaceId, projectId) });
      toast.success("Assessment opened");
      void navigate(paths.conflict(workspaceId, projectId, detail.id));
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    open.mutate();
  }

  const items = claims.data?.items ?? [];
  if (claims.isPending || items.length < 2) return null;
  const fields = [
    { id: "claim-a", label: "First claim", value: first, set: setFirst },
    { id: "claim-b", label: "Second claim", value: second, set: setSecond },
  ];
  return (
    <Disclosure summary="Compare two claims of this project" icon={GitCompareArrows}>
      <form className="grid gap-4" onSubmit={submit}>
        <p className="m-0 text-[0.8125rem] text-fg-muted">
          Claims asserted in this project and the current claims of its papers, grouped by paper. To
          compare two results, select them under Compare results.
        </p>
        <ClaimLimitNote truncated={claims.data?.truncated ?? false} />
        <div className="grid gap-4 lg:grid-cols-2">
          {fields.map((field) => (
            <ClaimPicker
              key={field.id}
              workspaceId={workspaceId}
              id={field.id}
              label={field.label}
              claims={items}
              value={field.value}
              onChange={field.set}
              required
            />
          ))}
        </div>
        {first && first === second ? (
          <p className="m-0 text-xs font-medium text-warning">Choose two different claims.</p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="submit"
            variant="primary"
            disabled={!first || !second || first === second || open.isPending}
          >
            {open.isPending ? <Spinner className="text-current" /> : <GitCompareArrows />}
            Open an assessment
          </Button>
        </div>
        <ActionError error={open.error} />
      </form>
    </Disclosure>
  );
}

const STATUSES = Object.keys(CONFLICT_STATUS) as ConflictStatus[];
const ORIGINS = Object.keys(CONFLICT_ORIGIN) as ConflictOrigin[];

function pick<T extends string>(value: string | null, allowed: readonly T[]): T | null {
  return value && (allowed as readonly string[]).includes(value) ? (value as T) : null;
}

type FilterName = "status" | "type" | "origin";

/**
 * Conflict assessments of the project (workflow D): candidates the rules found or a person
 * opened, each waiting for a reviewer's decision. Filters live in the URL.
 */
export function ConflictsPage() {
  const { workspaceId, project } = useProject();
  const api = useApi();
  const can = useCan(workspaceId);
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const filters = {
    status: pick(params.get("status"), STATUSES),
    type: pick<ConflictType>(params.get("type"), CONFLICT_TYPES),
    origin: pick(params.get("origin"), ORIGINS),
  };
  const filtered = Boolean(filters.status || filters.type || filters.origin);
  const conflicts = useConflicts(workspaceId, project.id, filters);
  const discover = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts/discover", {
          params: { path: { workspace_id: workspaceId, project_id: project.id } },
        }),
      ),
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: keys.conflicts(workspaceId, project.id) }),
  });

  function filter(name: FilterName, value: string) {
    const search = new URLSearchParams(params);
    if (value) search.set(name, value);
    else search.delete(name);
    setParams(search, { replace: true });
  }

  function clearFilters() {
    const search = new URLSearchParams(params);
    for (const name of ["status", "type", "origin"]) search.delete(name);
    setParams(search, { replace: true });
  }

  const selects: {
    name: FilterName;
    id: string;
    label: string;
    value: string | null;
    options: { value: string; label: string }[];
    width: string;
  }[] = [
    {
      name: "status",
      id: "conflict-status",
      label: "Status",
      value: filters.status,
      options: STATUSES.map((status) => ({ value: status, label: CONFLICT_STATUS[status].label })),
      width: "w-40",
    },
    {
      name: "type",
      id: "conflict-type",
      label: "Type",
      value: filters.type,
      options: CONFLICT_TYPES.map((type) => ({ value: type, label: CONFLICT_TYPE[type] })),
      width: "w-56",
    },
    {
      name: "origin",
      id: "conflict-origin",
      label: "Origin",
      value: filters.origin,
      options: ORIGINS.map((origin) => ({ value: origin, label: CONFLICT_ORIGIN[origin] })),
      width: "w-48",
    },
  ];

  const canWrite = can("write_claims");
  return (
    <section aria-labelledby="conflicts-heading" className="grid gap-6">
      <SectionHeader
        id="conflicts-heading"
        title="Conflicts"
        description="Results and claims of different papers that may disagree. The rules propose a type and say what could explain the difference; a reviewer decides, and every decision is kept."
        actions={
          canWrite ? (
            <Button
              variant="primary"
              onClick={() => discover.mutate()}
              disabled={discover.isPending}
            >
              {discover.isPending ? <Spinner className="text-current" /> : <ScanSearch />}
              {discover.isPending ? "Looking for candidates…" : "Find candidate conflicts"}
            </Button>
          ) : null
        }
      />
      <ActionError error={discover.error} />
      {discover.data ? <DiscoveryReport discovery={discover.data} /> : null}
      {canWrite ? <ClaimPairForm workspaceId={workspaceId} projectId={project.id} /> : null}
      <Card>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-3 border-b border-border px-5 py-3">
          {selects.map((select) => (
            <Field key={select.id} id={select.id} label={select.label} inline>
              <Select
                className={select.width}
                value={select.value ?? ""}
                onChange={(event) => filter(select.name, event.target.value)}
              >
                <option value="">Any</option>
                {select.options.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </Select>
            </Field>
          ))}
          {filtered ? (
            <Button variant="ghost" size="sm" onClick={clearFilters}>
              <FunnelX />
              Clear the filters
            </Button>
          ) : null}
          {conflicts.data ? (
            <span className="ml-auto text-xs text-fg-subtle">
              {plural(conflicts.data.items.length, "assessment")}
              {conflicts.isFetching ? " · updating…" : ""}
            </span>
          ) : null}
        </div>
        <div
          className={conflicts.data && conflicts.data.items.length > 0 ? undefined : "px-5 py-4"}
        >
          <QueryState query={conflicts} what="conflict assessments">
            {({ items }) =>
              items.length === 0 ? (
                <EmptyState
                  title="No conflict assessments here"
                  icon={GitCompareArrows}
                  compact
                  action={
                    filtered ? null : (
                      <Button asChild size="sm">
                        <Link to={paths.project(workspaceId, project.id, "results")}>
                          <Table2 />
                          Open Compare results
                        </Link>
                      </Button>
                    )
                  }
                >
                  {filtered
                    ? "None match these filters. Clear the filters to see every assessment."
                    : "Find candidate conflicts, or select two results under Compare results to assess them."}
                </EmptyState>
              ) : (
                <ul className="m-0 list-none divide-y divide-border p-0">
                  {items.map((assessment) => (
                    <AssessmentItem
                      key={assessment.id}
                      workspaceId={workspaceId}
                      projectId={project.id}
                      assessment={assessment}
                    />
                  ))}
                </ul>
              )
            }
          </QueryState>
        </div>
      </Card>
    </section>
  );
}
