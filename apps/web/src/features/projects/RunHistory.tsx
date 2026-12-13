import type { ResearchRun } from "@research/api-client";
import { EmptyState, StatusBadge, type StatusTone } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, plural } from "../../lib/format";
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

  return (
    <section aria-labelledby="runs-heading" className="section">
      <h2 id="runs-heading">Saved answers</h2>
      <p className="muted small">
        Every question asked in this project is kept with its answer and sources, exactly as given.
      </p>
      <QueryState query={runs} what="saved answers">
        {({ items }) =>
          items.length === 0 && offset === 0 ? (
            <EmptyState title="No questions asked yet">
              <Link to={paths.project(workspaceId, project.id, "ask")}>Ask a question</Link> about
              the project's papers.
            </EmptyState>
          ) : (
            <>
              <ul className="item-list">
                {items.map((run) => {
                  const outcome = runOutcome(run);
                  return (
                    <li key={run.id} className="item">
                      <Link to={paths.run(workspaceId, project.id, run.id)} className="item__title">
                        {run.question}
                      </Link>
                      <div className="item__meta">
                        <StatusBadge tone={outcome.tone}>{outcome.label}</StatusBadge>
                        <span className="muted small">
                          {formatDate(run.created_at)}
                          {run.answer ? ` · ${plural(run.answer.citations.length, "source")}` : ""}
                        </span>
                      </div>
                    </li>
                  );
                })}
              </ul>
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
    <section aria-labelledby="run-heading" className="section">
      <p className="small no-margin">
        <Link to={paths.project(workspaceId, project.id, "runs")}>All saved answers</Link>
      </p>
      <QueryState query={run} what="answer">
        {(data) => (
          <>
            <h2 id="run-heading">{data.question}</h2>
            <AnswerView workspaceId={workspaceId} run={data} projectName={project.name} />
          </>
        )}
      </QueryState>
    </section>
  );
}
