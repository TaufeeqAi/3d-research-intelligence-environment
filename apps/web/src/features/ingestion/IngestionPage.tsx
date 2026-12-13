import type { IngestionJob, IngestionState } from "@research/api-client";
import { EmptyState } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { IngestionBadge } from "../../components/Badges";
import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, humanize, INGESTION_STATE, isRunning, jobError } from "../../lib/format";
import { useCan, useVersionNames } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";

const PAGE = 50;
const STATES = Object.keys(INGESTION_STATE) as IngestionState[];

type JobAction = "retry" | "cancel" | "approve";

/** The job's error as a sentence, without the stack of internal details. */
export function IngestionPage() {
  const { workspaceId = "" } = useParams();
  const api = useApi();
  const [state, setState] = useState<IngestionState | "">("");
  const [offset, setOffset] = useState(0);
  const jobs = useQuery({
    queryKey: ["w", workspaceId, "jobs", state, offset],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/ingestion-jobs", {
          params: {
            path: { workspace_id: workspaceId },
            query: { state: state || undefined, limit: PAGE, offset },
          },
        }),
      ),
    // Follow jobs while any of them is still moving through the stages.
    refetchInterval: (query) =>
      query.state.data?.items.some((job) => isRunning(job.state)) ? 3000 : false,
  });
  const names = useVersionNames(
    workspaceId,
    (jobs.data?.items ?? []).map((job) => job.paper_version_id),
  );

  return (
    <div className="stack">
      <PageHeader
        title="Ingestion"
        description="Each upload goes through validation, parsing, extraction, verification, storage and indexing. A failed job says which stage failed and can be retried from there."
        actions={
          <label className="field field--inline">
            <span>State</span>
            <select
              value={state}
              onChange={(event) => {
                setState(event.target.value as IngestionState | "");
                setOffset(0);
              }}
            >
              <option value="">All</option>
              {STATES.map((value) => (
                <option key={value} value={value}>
                  {INGESTION_STATE[value].label}
                </option>
              ))}
            </select>
          </label>
        }
      />
      <QueryState query={jobs} what="ingestion jobs">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No ingestion jobs">
              {state ? "No job is in this state." : "Upload a paper from the library to start one."}
            </EmptyState>
          ) : (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">Paper</th>
                      <th scope="col">State</th>
                      <th scope="col">Details</th>
                      <th scope="col">Started</th>
                      <th scope="col">
                        <span className="visually-hidden">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((job) => {
                      const name = names.data?.get(job.paper_version_id);
                      return (
                        <tr key={job.id}>
                          <td>
                            {name ? (
                              <Link
                                to={paths.paper(workspaceId, name.paper_id, { version: name.id })}
                              >
                                {name.paper_title}
                              </Link>
                            ) : (
                              <span className="muted">
                                Paper version {job.paper_version_id.slice(0, 8)}
                              </span>
                            )}
                            {name ? <span className="muted"> · {name.version_label}</span> : null}
                          </td>
                          <td>
                            <IngestionBadge state={job.state} />
                          </td>
                          <td>
                            <JobDetails job={job} />
                          </td>
                          <td className="muted nowrap">{formatDate(job.created_at)}</td>
                          <td>
                            <JobActions workspaceId={workspaceId} job={job} />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <div className="pager">
                <button
                  type="button"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE))}
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={items.length < PAGE}
                  onClick={() => setOffset(offset + PAGE)}
                >
                  Next
                </button>
              </div>
            </>
          )
        }
      </QueryState>
    </div>
  );
}

function JobDetails({ job }: { job: IngestionJob }) {
  const error = jobError(job);
  if (job.state === "FAILED" || job.state === "RETRY_PENDING") {
    return (
      <div className="small">
        <p className="no-margin">
          {job.failed_stage
            ? `Failed while ${INGESTION_STATE[job.failed_stage].label.toLowerCase()}`
            : "Failed"}
          {job.failure_class ? ` (${humanize(job.failure_class)})` : ""} · attempt{" "}
          {job.attempt_count}
        </p>
        {error ? <p className="no-margin text-error">{error}</p> : null}
      </div>
    );
  }
  if (job.state === "NEEDS_REVIEW") {
    return (
      <p className="small no-margin">
        Stopped before storing its items; a reviewer can let it continue.
        {error ? ` ${error}` : ""}
      </p>
    );
  }
  return (
    <span className="muted small">
      {job.finished_at ? `Finished ${formatDate(job.finished_at)}` : "—"}
    </span>
  );
}

function JobActions({ workspaceId, job }: { workspaceId: string; job: IngestionJob }) {
  const api = useApi();
  const can = useCan(workspaceId);
  const queryClient = useQueryClient();
  const act = useMutation({
    mutationFn: (action: JobAction) => {
      const params = { params: { path: { workspace_id: workspaceId, job_id: job.id } } };
      if (action === "retry") {
        return unwrap(
          api.POST("/api/v1/workspaces/{workspace_id}/ingestion-jobs/{job_id}/retry", params),
        );
      }
      if (action === "cancel") {
        return unwrap(
          api.POST("/api/v1/workspaces/{workspace_id}/ingestion-jobs/{job_id}/cancel", params),
        );
      }
      return unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/ingestion-jobs/{job_id}/approve", params),
      );
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "jobs"] }),
  });

  const actions: { action: JobAction; label: string }[] = [];
  if (job.state === "FAILED" && can("write_library"))
    actions.push({ action: "retry", label: "Retry" });
  if (job.state === "NEEDS_REVIEW" && can("review"))
    actions.push({ action: "approve", label: "Approve" });
  if (isRunning(job.state) && can("write_library"))
    actions.push({ action: "cancel", label: "Cancel" });
  if (actions.length === 0) return null;

  return (
    <div className="actions">
      {actions.map(({ action, label }) => (
        <button
          key={action}
          type="button"
          disabled={act.isPending}
          onClick={() => act.mutate(action)}
        >
          {label}
        </button>
      ))}
      <ActionError error={act.error} />
    </div>
  );
}
