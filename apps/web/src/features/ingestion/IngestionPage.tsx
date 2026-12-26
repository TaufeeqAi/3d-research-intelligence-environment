import type { IngestionJob, IngestionState, PaperVersionSummary } from "@research/api-client";
import {
  Button,
  Card,
  DataTable,
  EmptyState,
  Field,
  Select,
  Spinner,
  toast,
  type Column,
} from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  EyeOff,
  Inbox,
  RotateCcw,
  X,
} from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { IngestionBadge } from "../../components/Badges";
import { PageHeader } from "../../components/PageHeader";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import {
  formatDate,
  formatRelative,
  humanize,
  INGESTION_STATE,
  isRunning,
  jobError,
} from "../../lib/format";
import { useCan, useVersionNames } from "../../lib/hooks";
import { visibilityNotes } from "../../lib/visibility";
import { paths } from "../../routes";
import { useApi } from "../../session";

const PAGE = 50;
const STATES = Object.keys(INGESTION_STATE) as IngestionState[];

type JobAction = "retry" | "cancel" | "approve";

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
  const following = jobs.data?.items.some((job) => isRunning(job.state)) ?? false;

  const columns: Column<IngestionJob>[] = [
    {
      id: "paper",
      header: "Paper",
      rowHeader: true,
      sortValue: (job) => names.data?.get(job.paper_version_id)?.paper_title,
      className: "min-w-[16rem] max-w-[30rem]",
      cell: (job) => (
        <PaperCell
          workspaceId={workspaceId}
          job={job}
          name={names.data?.get(job.paper_version_id)}
        />
      ),
    },
    {
      id: "state",
      header: "State",
      sortValue: (job) => INGESTION_STATE[job.state].label,
      className: "whitespace-nowrap",
      cell: (job) => <IngestionBadge state={job.state} />,
    },
    {
      id: "details",
      header: "Details",
      className: "min-w-[14rem] max-w-[26rem]",
      cell: (job) => <JobDetails job={job} />,
    },
    {
      id: "started",
      header: "Started",
      sortValue: (job) => job.created_at,
      className: "whitespace-nowrap text-[0.8125rem] text-fg-muted",
      cell: (job) => (
        <span title={formatDate(job.created_at)}>{formatRelative(job.created_at)}</span>
      ),
    },
    {
      id: "actions",
      header: <span className="sr-only">Actions</span>,
      align: "right",
      cell: (job) => <JobActions workspaceId={workspaceId} job={job} />,
    },
  ];

  return (
    <div className="grid gap-6">
      <PageHeader
        title="Ingestion"
        description="Each upload goes through validation, parsing, extraction, verification, storage and indexing. A failed job says which stage failed and can be retried from there."
      />
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3">
          <Field label="State" inline>
            <Select
              className="w-52"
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
            </Select>
          </Field>
          {following ? (
            <p className="m-0 flex items-center gap-2 text-xs text-fg-muted">
              <Spinner />
              Updating as jobs move through the stages
            </p>
          ) : null}
        </div>
        {jobs.isPending || jobs.isError ? (
          <div className="px-5 py-3">
            <QueryState query={jobs} what="ingestion jobs">
              {() => null}
            </QueryState>
          </div>
        ) : jobs.data.items.length === 0 ? (
          <div className="p-5">
            <EmptyState title="No ingestion jobs" icon={Inbox}>
              <p>
                {state ? (
                  "No job is in this state."
                ) : (
                  <>
                    <Link to={paths.library(workspaceId)}>Upload a paper from the library</Link> to
                    start one.
                  </>
                )}
              </p>
            </EmptyState>
          </div>
        ) : (
          <>
            <DataTable
              caption="Ingestion jobs"
              columns={columns}
              rows={jobs.data.items}
              rowKey={(job) => job.id}
            />
            <div className="flex items-center justify-between gap-3 border-t border-border px-5 py-3">
              <p className="m-0 text-xs text-fg-subtle">
                Showing {offset + 1}–{offset + jobs.data.items.length}, newest first.
              </p>
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE))}
                >
                  <ChevronLeft />
                  Previous
                </Button>
                <Button
                  size="sm"
                  disabled={jobs.data.items.length < PAGE}
                  onClick={() => setOffset(offset + PAGE)}
                >
                  Next
                  <ChevronRight />
                </Button>
              </div>
            </div>
          </>
        )}
      </Card>
    </div>
  );
}

function PaperCell({
  workspaceId,
  job,
  name,
}: {
  workspaceId: string;
  job: IngestionJob;
  name: PaperVersionSummary | undefined;
}) {
  if (!name) {
    return (
      <span className="text-[0.8125rem] text-fg-muted">
        Paper version {job.paper_version_id.slice(0, 8)}
      </span>
    );
  }
  return (
    <div className="min-w-0">
      <Link
        to={paths.paper(workspaceId, name.paper_id, { version: name.id })}
        className="font-medium text-fg hover:text-accent"
      >
        {name.paper_title}
      </Link>
      <p className="m-0 text-xs text-fg-subtle">{name.version_label}</p>
    </div>
  );
}

function JobDetails({ job }: { job: IngestionJob }) {
  const error = jobError(job);
  if (job.state === "FAILED" || job.state === "RETRY_PENDING") {
    return (
      <div className="grid gap-0.5 text-[0.8125rem]">
        <p className="m-0 text-fg">
          {job.failed_stage
            ? `Failed while ${INGESTION_STATE[job.failed_stage].label.toLowerCase()}`
            : "Stopped by an error"}
          {job.failure_class ? ` (${humanize(job.failure_class)})` : ""}
          <span className="text-fg-subtle"> · attempt {job.attempt_count}</span>
        </p>
        {error ? (
          <p className="m-0 flex items-start gap-1.5 text-danger">
            <CircleAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
            <span className="break-words">{error}</span>
          </p>
        ) : null}
      </div>
    );
  }
  if (job.state === "NEEDS_REVIEW") {
    return (
      <p className="m-0 text-[0.8125rem] text-fg">
        Stopped before storing its items; a reviewer can let it continue.
        {error ? <span className="text-fg-muted"> {error}</span> : null}
        <VisibilityNotes job={job} />
      </p>
    );
  }
  return (
    <span className="text-[0.8125rem] text-fg-subtle">
      {job.finished_at ? `Finished ${formatRelative(job.finished_at)}` : "—"}
      <VisibilityNotes job={job} />
    </span>
  );
}

/** Text of the file that its pages do not show, or show only as a picture. */
function VisibilityNotes({ job }: { job: IngestionJob }) {
  return visibilityNotes(job).map((note) => (
    <span key={note} className="mt-1 flex items-start gap-1.5 text-warning">
      <EyeOff aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
      <span className="min-w-0 break-words">{note}</span>
    </span>
  ));
}

const ACTION_DONE: Record<JobAction, string> = {
  retry: "The job will be retried from the stage that failed",
  cancel: "The job was cancelled",
  approve: "The job was approved and continues",
};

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
    onSuccess: async (_job, action) => {
      toast.success(ACTION_DONE[action]);
      await queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "jobs"] });
    },
  });

  const actions: JobAction[] = [];
  if (job.state === "FAILED" && can("write_library")) actions.push("retry");
  if (job.state === "NEEDS_REVIEW" && can("review")) actions.push("approve");
  if (isRunning(job.state) && can("write_library")) actions.push("cancel");
  if (actions.length === 0) return null;

  return (
    <div className="grid justify-items-end gap-2">
      <div className="flex flex-wrap justify-end gap-2">
        {actions.includes("retry") ? (
          <Button size="sm" disabled={act.isPending} onClick={() => act.mutate("retry")}>
            <RotateCcw />
            Retry
          </Button>
        ) : null}
        {actions.includes("approve") ? (
          <Button
            size="sm"
            variant="primary"
            disabled={act.isPending}
            onClick={() => act.mutate("approve")}
          >
            <Check />
            Approve
          </Button>
        ) : null}
        {actions.includes("cancel") ? (
          <Button
            size="sm"
            variant="danger-outline"
            disabled={act.isPending}
            onClick={() => act.mutate("cancel")}
          >
            <X />
            Cancel
          </Button>
        ) : null}
      </div>
      <ActionError error={act.error} />
    </div>
  );
}
