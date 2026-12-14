import type {
  ConflictAssessment,
  ConflictDiscovery,
  ConflictOrigin,
  ConflictStatus,
  ConflictType,
} from "@research/api-client";
import { EmptyState, Notice, StatusBadge } from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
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

/** One line for an assessment: its two sides, what was decided or proposed, and by whom. */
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
  return (
    <li className="item">
      <Link to={paths.conflict(workspaceId, projectId, assessment.id)} className="item__title">
        {a.label} <span className="muted">versus</span> {b.label}
      </Link>
      <div className="item__meta">
        <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
        {type ? (
          <span className="small">
            {CONFLICT_TYPE[type.type]}
            <span className="muted">
              {" "}
              ({type.decided ? "decided by a reviewer" : "proposed by the rules"})
            </span>
          </span>
        ) : null}
        <span className="muted small">
          {CONFLICT_ORIGIN[assessment.origin]} · {formatDate(assessment.created_at)}
        </span>
      </div>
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
    <details className="card">
      <summary>Compare two claims of this project</summary>
      <form className="form" onSubmit={submit}>
        <p className="muted small no-margin">
          Claims asserted in this project and the current claims of its papers, grouped by paper. To
          compare two results, select them under Compare results.
        </p>
        <ClaimLimitNote truncated={claims.data?.truncated ?? false} />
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
        <div className="actions">
          <button
            type="submit"
            className="button button--primary"
            disabled={!first || !second || first === second || open.isPending}
          >
            Open an assessment
          </button>
        </div>
        <ActionError error={open.error} />
      </form>
    </details>
  );
}

const STATUSES = Object.keys(CONFLICT_STATUS) as ConflictStatus[];
const ORIGINS = Object.keys(CONFLICT_ORIGIN) as ConflictOrigin[];

function pick<T extends string>(value: string | null, allowed: readonly T[]): T | null {
  return value && (allowed as readonly string[]).includes(value) ? (value as T) : null;
}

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

  function filter(name: "status" | "type" | "origin", value: string) {
    const search = new URLSearchParams(params);
    if (value) search.set(name, value);
    else search.delete(name);
    setParams(search, { replace: true });
  }

  const canWrite = can("write_claims");
  return (
    <section aria-labelledby="conflicts-heading" className="section">
      <div className="section__header">
        <h2 id="conflicts-heading">Conflicts</h2>
        {canWrite ? (
          <button
            type="button"
            className="button button--primary"
            onClick={() => discover.mutate()}
            disabled={discover.isPending}
          >
            {discover.isPending ? "Looking for candidates…" : "Find candidate conflicts"}
          </button>
        ) : null}
      </div>
      <p className="muted small">
        Results and claims of different papers that may disagree. The rules propose a type and say
        what could explain the difference; a reviewer decides, and every decision is kept.
      </p>
      <ActionError error={discover.error} />
      {discover.data ? <DiscoveryReport discovery={discover.data} /> : null}
      {canWrite ? <ClaimPairForm workspaceId={workspaceId} projectId={project.id} /> : null}
      <div className="toolbar">
        <div className="form--inline">
          <div className="field field--inline">
            <label htmlFor="conflict-status">Status</label>
            <select
              id="conflict-status"
              value={filters.status ?? ""}
              onChange={(event) => filter("status", event.target.value)}
            >
              <option value="">Any</option>
              {STATUSES.map((status) => (
                <option key={status} value={status}>
                  {CONFLICT_STATUS[status].label}
                </option>
              ))}
            </select>
          </div>
          <div className="field field--inline">
            <label htmlFor="conflict-type">Type</label>
            <select
              id="conflict-type"
              value={filters.type ?? ""}
              onChange={(event) => filter("type", event.target.value)}
            >
              <option value="">Any</option>
              {CONFLICT_TYPES.map((type) => (
                <option key={type} value={type}>
                  {CONFLICT_TYPE[type]}
                </option>
              ))}
            </select>
          </div>
          <div className="field field--inline">
            <label htmlFor="conflict-origin">Origin</label>
            <select
              id="conflict-origin"
              value={filters.origin ?? ""}
              onChange={(event) => filter("origin", event.target.value)}
            >
              <option value="">Any</option>
              {ORIGINS.map((origin) => (
                <option key={origin} value={origin}>
                  {CONFLICT_ORIGIN[origin]}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>
      <QueryState query={conflicts} what="conflict assessments">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No conflict assessments here">
              {filters.status || filters.type || filters.origin
                ? "None match these filters."
                : "Find candidate conflicts, or select two results under Compare results to assess them."}
            </EmptyState>
          ) : (
            <ul className="item-list">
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
    </section>
  );
}
