import type { CandidateGap, GapAnalysis, GapAnalysisOutputs } from "@research/api-client";
import { EmptyState, Notice, StatusBadge } from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject } from "../projects/hooks";
import { keys, useGapAnalyses, useGapAnalysis, useProjectResults } from "./hooks";
import { TEXT_CHECK } from "./labels";

/** What was searched and what it does not show (requirement E2), before any candidate. */
function Scope({ outputs }: { outputs: GapAnalysisOutputs }) {
  const scope = outputs.scope;
  return (
    <section aria-labelledby="scope-heading" className="tray">
      <h3 id="scope-heading" className="tray__title">
        What was searched
      </h3>
      <dl className="conditions">
        <div>
          <dt>Papers in the project</dt>
          <dd>
            {scope.papers_in_scope} ({scope.papers_indexed} indexed for search,{" "}
            {scope.papers_with_results} with reported results)
          </dd>
        </div>
        <div>
          <dt>Other literature</dt>
          <dd>
            {scope.external_sources.length === 0
              ? "None: no source outside this project was searched."
              : plural(scope.external_sources.length, "external source")}
          </dd>
        </div>
        <div>
          <dt>Results placed</dt>
          <dd>
            {plural(outputs.counts.results, "result")} in{" "}
            {plural(outputs.counts.filled_cells, "cell")}
            {outputs.results_unplaced > 0
              ? `; ${plural(outputs.results_unplaced, "result")} could not be placed`
              : ""}
          </dd>
        </div>
        <div>
          <dt>Corpus snapshot</dt>
          <dd className="mono small">{scope.corpus_snapshot_id}</dd>
        </div>
      </dl>
      <ul className="limitations">
        {outputs.limitations.map((limitation) => (
          <li key={limitation}>{limitation}</li>
        ))}
      </ul>
    </section>
  );
}

function Candidate({
  workspaceId,
  projectId,
  run,
  candidate,
}: {
  workspaceId: string;
  projectId: string;
  run: GapAnalysis;
  candidate: CandidateGap;
}) {
  const api = useApi();
  const can = useCan(workspaceId);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const check = TEXT_CHECK[candidate.text_check.status] ?? {
    label: candidate.text_check.status,
    tone: "pending" as const,
  };
  const draft = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST(
          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/drafts/from-gap",
          {
            params: { path: { workspace_id: workspaceId, project_id: projectId } },
            body: { gap_run_id: run.id, candidate_index: candidate.index },
          },
        ),
      ),
    onSuccess: (hypothesis) => {
      void queryClient.invalidateQueries({ queryKey: keys.hypotheses(workspaceId, projectId) });
      void navigate(paths.hypothesis(workspaceId, projectId, hypothesis.id));
    },
  });
  return (
    <li className="item item--card">
      <p className="item__title no-margin">
        {candidate.subject} on {candidate.setting}: no {candidate.metric} reported
      </p>
      <p className="small no-margin">
        {candidate.subject} reports {candidate.metric} on{" "}
        {candidate.subject_settings.join(", ") || "other settings"}.{" "}
        {candidate.other_subjects.length > 0
          ? `${candidate.other_subjects.join(", ")} report it on ${candidate.setting}.`
          : ""}
        {candidate.best
          ? ` Best reported on ${candidate.setting}: ${candidate.best.subject}, ${candidate.best.value_text}.`
          : ""}
      </p>
      <div className="item__meta">
        <StatusBadge tone={check.tone}>{check.label}</StatusBadge>
        <span className="muted small">
          Text search for “{candidate.text_check.query}” over{" "}
          {plural(candidate.text_check.passages_searched, "passage")}
        </span>
      </div>
      {candidate.text_check.mentions.length > 0 ? (
        <ul className="plain-list small">
          {candidate.text_check.mentions.map((mention) => (
            <li key={mention.chunk_id}>
              <Link to={paths.paper(workspaceId, mention.paper_id)}>{mention.paper_title}</Link>
              <span className="muted">
                {" "}
                · {mention.version_label}
                {mention.section ? ` · ${mention.section}` : ""} · page {mention.page_start}
              </span>
              <blockquote className="source__passage">{mention.excerpt}</blockquote>
            </li>
          ))}
        </ul>
      ) : null}
      {can("write_claims") ? (
        <div className="actions">
          <button
            type="button"
            className="button"
            disabled={draft.isPending}
            onClick={() => draft.mutate()}
            aria-label={`Draft a hypothesis: ${candidate.subject} on ${candidate.setting}`}
          >
            Draft a hypothesis
          </button>
        </div>
      ) : null}
      <ActionError error={draft.error} />
    </li>
  );
}

function RunOutcome({ run }: { run: GapAnalysis }) {
  if (run.status === "running") return <StatusBadge tone="pending">Running</StatusBadge>;
  if (run.status !== "succeeded" || !run.outputs)
    return <StatusBadge tone="error">Failed</StatusBadge>;
  return (
    <StatusBadge tone={run.outputs.candidates.length > 0 ? "warning" : "ok"}>
      {plural(run.outputs.candidates.length, "candidate gap")}
    </StatusBadge>
  );
}

/** Gap analyses of the project: run one, or open an earlier one. */
export function GapsPage() {
  const { workspaceId, project } = useProject();
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [metricId, setMetricId] = useState("");
  const runs = useGapAnalyses(workspaceId, project.id);
  const results = useProjectResults(workspaceId, project.id, null);
  const analyse = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/gap-analyses", {
          params: { path: { workspace_id: workspaceId, project_id: project.id } },
          body: { metric_id: metricId || null },
        }),
      ),
    onSuccess: (run) => {
      void queryClient.invalidateQueries({ queryKey: keys.gaps(workspaceId, project.id) });
      queryClient.setQueryData(keys.gap(workspaceId, project.id, run.id), run);
      void navigate(paths.gapAnalysis(workspaceId, project.id, run.id));
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    analyse.mutate();
  }

  return (
    <section aria-labelledby="gaps-heading" className="section">
      <h2 id="gaps-heading">Gaps</h2>
      <p className="muted small">
        Methods and settings where the project's papers report a metric for some methods but not for
        others. A gap names where to look; it never shows that nobody has done the work.
      </p>
      <form className="form--inline" onSubmit={submit}>
        <div className="field field--inline">
          <label htmlFor="gap-metric">Metric</label>
          <select
            id="gap-metric"
            value={metricId}
            onChange={(event) => setMetricId(event.target.value)}
          >
            <option value="">Every metric</option>
            {(results.data?.metrics ?? []).map((usage) => (
              <option key={usage.metric.id} value={usage.metric.id}>
                {usage.metric.canonical_name}
              </option>
            ))}
          </select>
        </div>
        <button type="submit" className="button button--primary" disabled={analyse.isPending}>
          {analyse.isPending ? "Analysing…" : "Look for gaps"}
        </button>
      </form>
      <ActionError error={analyse.error} />
      <h3>Earlier analyses</h3>
      <QueryState query={runs} what="gap analyses">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No gap analysis yet">Look for gaps to run the first one.</EmptyState>
          ) : (
            <ul className="item-list">
              {items.map((run) => (
                <li key={run.id} className="item">
                  <Link
                    to={paths.gapAnalysis(workspaceId, project.id, run.id)}
                    className="item__title"
                  >
                    {run.outputs?.metric && typeof run.outputs.metric["name"] === "string"
                      ? `Gaps for ${String(run.outputs.metric["name"])}`
                      : "Gaps for every metric"}
                  </Link>
                  <div className="item__meta">
                    <RunOutcome run={run} />
                    <span className="muted small">{formatDate(run.created_at)}</span>
                  </div>
                </li>
              ))}
            </ul>
          )
        }
      </QueryState>
    </section>
  );
}

/** One gap analysis: the scope searched, then the candidates and their text checks. */
export function GapAnalysisPage() {
  const { workspaceId, project } = useProject();
  const { runId = "" } = useParams();
  const run = useGapAnalysis(workspaceId, project.id, runId);
  return (
    <section aria-labelledby="gap-heading" className="section">
      <p className="small no-margin">
        <Link to={paths.gaps(workspaceId, project.id)}>All gap analyses</Link>
      </p>
      <QueryState query={run} what="gap analysis">
        {(data) => (
          <div className="stack">
            <h2 id="gap-heading">Gap analysis of {formatDate(data.created_at)}</h2>
            {data.status !== "succeeded" || !data.outputs ? (
              <Notice tone="error" title="The analysis did not finish">
                {data.error ? data.error.message : "No result was recorded."}
              </Notice>
            ) : (
              <>
                <Scope outputs={data.outputs} />
                {data.outputs.note ? <Notice tone="info">{data.outputs.note}</Notice> : null}
                <h3>
                  Candidate gaps ({data.outputs.candidates.length}
                  {data.outputs.counts.truncated ? ", more than shown" : ""})
                </h3>
                {data.outputs.candidates.length === 0 ? (
                  <p className="muted">
                    No candidate in the searched scope. That is not evidence that every method was
                    measured everywhere.
                  </p>
                ) : (
                  <ul className="item-list">
                    {data.outputs.candidates.map((candidate) => (
                      <Candidate
                        key={candidate.index}
                        workspaceId={workspaceId}
                        projectId={project.id}
                        run={data}
                        candidate={candidate}
                      />
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>
        )}
      </QueryState>
    </section>
  );
}
