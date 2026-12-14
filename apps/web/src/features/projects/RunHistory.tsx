import type { ResearchRun } from "@research/api-client";
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  DataTable,
  EmptyState,
  StatusBadge,
  type Column,
  type StatusTone,
} from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronLeft, ChevronRight, History, MessageSquarePlus } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, formatRelative, plural } from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { AnswerView } from "./AnswerView";
import { useProject } from "./hooks";

const PAGE = 50;

/** One word for how a run ended. */
function runOutcome(run: ResearchRun): { label: string; tone: StatusTone } {
  if (run.status === "running") return { label: "Running", tone: "pending" };
  if (run.status !== "succeeded" || !run.answer) return { label: "Failed", tone: "error" };
  switch (run.answer.status) {
    case "answered":
      return { label: "Answered", tone: "ok" };
    case "partially_answered":
      return { label: "Partly answered", tone: "warning" };
    default:
      return { label: "Not answerable", tone: "pending" };
  }
}

function runColumns(workspaceId: string, projectId: string): Column<ResearchRun>[] {
  return [
    {
      id: "question",
      header: "Question",
      rowHeader: true,
      sortValue: (run) => run.question,
      className: "min-w-80 max-w-[48rem]",
      cell: (run) => (
        <Link
          to={paths.run(workspaceId, projectId, run.id)}
          className="line-clamp-2 font-medium text-fg hover:text-accent"
          title={run.question}
        >
          {run.question}
        </Link>
      ),
    },
    {
      id: "outcome",
      header: "Outcome",
      sortValue: (run) => runOutcome(run).label,
      cell: (run) => {
        const outcome = runOutcome(run);
        return <StatusBadge tone={outcome.tone}>{outcome.label}</StatusBadge>;
      },
    },
    {
      id: "sources",
      header: "Sources",
      align: "right",
      sortValue: (run) => run.answer?.citations.length,
      className: "tabular-nums text-fg-muted",
      cell: (run) => (run.answer ? run.answer.citations.length : "—"),
    },
    {
      id: "asked",
      header: "Asked",
      sortValue: (run) => run.created_at,
      className: "whitespace-nowrap text-fg-muted",
      cell: (run) => (
        <span title={formatDate(run.created_at)}>{formatRelative(run.created_at)}</span>
      ),
    },
  ];
}

export function RunHistory() {
  const { workspaceId, project } = useProject();
  const api = useApi();
  const [offset, setOffset] = useState(0);
  const runs = useQuery({
    queryKey: ["w", workspaceId, "project", project.id, "runs", offset],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/research-runs", {
          params: {
            path: { workspace_id: workspaceId, project_id: project.id },
            query: { limit: PAGE, offset },
          },
        }),
      ),
  });
  const askPath = paths.project(workspaceId, project.id, "ask");

  return (
    <section aria-labelledby="runs-heading">
      <Card>
        <CardHeader>
          <div className="min-w-0">
            <CardTitle id="runs-heading">Saved answers</CardTitle>
            <CardDescription>
              Every question asked in this project is kept with its answer and sources, exactly as
              given.
            </CardDescription>
          </div>
          <Button asChild variant="secondary" size="sm">
            <Link to={askPath}>
              <MessageSquarePlus />
              New question
            </Link>
          </Button>
        </CardHeader>
        <div className={runs.isSuccess ? undefined : "px-5 py-4"}>
          <QueryState query={runs} what="saved answers">
            {({ items }) =>
              items.length === 0 && offset === 0 ? (
                <CardContent>
                  <EmptyState title="No questions asked yet" icon={History}>
                    <Link to={askPath}>Ask a question</Link> about the project's papers.
                  </EmptyState>
                </CardContent>
              ) : (
                <>
                  <DataTable
                    caption="Saved answers"
                    columns={runColumns(workspaceId, project.id)}
                    rows={items}
                    rowKey={(run) => run.id}
                    empty={
                      <p className="m-0 px-5 py-6 text-center text-[0.8125rem] text-fg-muted">
                        No more saved answers.
                      </p>
                    }
                  />
                  <div className="flex items-center justify-between gap-3 border-t border-border px-5 py-3">
                    <p className="m-0 text-xs text-fg-subtle">
                      {items.length > 0
                        ? `Showing ${offset + 1}–${offset + items.length}`
                        : `Nothing past ${plural(offset, "answer")}`}
                    </p>
                    <div className="flex gap-2">
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={offset === 0}
                        onClick={() => setOffset(Math.max(0, offset - PAGE))}
                      >
                        <ChevronLeft />
                        Previous
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={items.length < PAGE}
                        onClick={() => setOffset(offset + PAGE)}
                      >
                        Next
                        <ChevronRight />
                      </Button>
                    </div>
                  </div>
                </>
              )
            }
          </QueryState>
        </div>
      </Card>
    </section>
  );
}

export function RunView() {
  const { workspaceId, project } = useProject();
  const { runId = "" } = useParams();
  const api = useApi();
  const run = useQuery({
    queryKey: ["w", workspaceId, "project", project.id, "runs", "one", runId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/research-runs/{run_id}", {
          params: { path: { workspace_id: workspaceId, project_id: project.id, run_id: runId } },
        }),
      ),
    refetchInterval: (query) => (query.state.data?.status === "running" ? 3000 : false),
  });

  return (
    <section aria-labelledby="run-heading" className="grid gap-4">
      <div>
        <Button asChild variant="ghost" size="sm" className="-ml-2">
          <Link to={paths.project(workspaceId, project.id, "runs")}>
            <ArrowLeft />
            All saved answers
          </Link>
        </Button>
      </div>
      <QueryState query={run} what="answer">
        {(data) => (
          <Card>
            <CardHeader>
              <h2
                id="run-heading"
                className="m-0 max-w-[80ch] text-lg leading-snug font-semibold text-balance text-fg"
              >
                {data.question}
              </h2>
            </CardHeader>
            <CardContent className="py-5">
              <AnswerView workspaceId={workspaceId} run={data} projectName={project.name} />
            </CardContent>
          </Card>
        )}
      </QueryState>
    </section>
  );
}
