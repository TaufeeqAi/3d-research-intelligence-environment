import type { Hypothesis, HypothesisStatus } from "@research/api-client";
import { EmptyState, StatusBadge } from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject } from "../projects/hooks";
import { keys, useHypotheses } from "./hooks";
import { HYPOTHESIS_STATUS, HYPOTHESIS_STATUSES } from "./labels";

/** "System draft" for what the system wrote and no person has decided on yet (E4). */
export function OriginTag({ hypothesis }: { hypothesis: Hypothesis }) {
  if (hypothesis.origin !== "system_generated") return null;
  const waiting = hypothesis.status === "draft" || hypothesis.status === "proposed";
  return (
    <span className="tag tag--warning">
      {waiting ? "System draft: waiting for a person" : "Drafted by the system"}
    </span>
  );
}

function CreateForm({ workspaceId, projectId }: { workspaceId: string; projectId: string }) {
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [statement, setStatement] = useState("");
  const [nullHypothesis, setNullHypothesis] = useState("");
  const [prediction, setPrediction] = useState("");
  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses", {
          params: { path: { workspace_id: workspaceId, project_id: projectId } },
          body: {
            statement: statement.trim(),
            null_hypothesis: nullHypothesis.trim() || null,
            predicted_observation: prediction.trim() || null,
            assumptions: [],
            feasibility: {},
          },
        }),
      ),
    onSuccess: (hypothesis) => {
      void queryClient.invalidateQueries({ queryKey: keys.hypotheses(workspaceId, projectId) });
      void navigate(paths.hypothesis(workspaceId, projectId, hypothesis.id));
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <details className="card">
      <summary>Write a hypothesis</summary>
      <form className="form" onSubmit={submit}>
        <div className="field">
          <label htmlFor="new-statement">Statement</label>
          <textarea
            id="new-statement"
            rows={2}
            required
            value={statement}
            onChange={(event) => setStatement(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="new-null">Null hypothesis (optional)</label>
          <textarea
            id="new-null"
            rows={2}
            value={nullHypothesis}
            onChange={(event) => setNullHypothesis(event.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="new-prediction">Predicted observation (optional)</label>
          <textarea
            id="new-prediction"
            rows={2}
            value={prediction}
            onChange={(event) => setPrediction(event.target.value)}
          />
        </div>
        <p className="muted small no-margin">
          It starts as a draft. Before review it needs falsification criteria, a record of what was
          searched and a search for counter-evidence.
        </p>
        <div className="actions">
          <button
            type="submit"
            className="button button--primary"
            disabled={!statement.trim() || create.isPending}
          >
            Create the draft
          </button>
        </div>
        <ActionError error={create.error} />
      </form>
    </details>
  );
}

/** The hypotheses of the project, by status; new ones are written here or drafted elsewhere. */
export function HypothesesPage() {
  const { workspaceId, project } = useProject();
  const can = useCan(workspaceId);
  const [params, setParams] = useSearchParams();
  const requested = params.get("status");
  const status = HYPOTHESIS_STATUSES.includes(requested as HypothesisStatus)
    ? (requested as HypothesisStatus)
    : null;
  const hypotheses = useHypotheses(workspaceId, project.id, status);

  function choose(next: HypothesisStatus | null) {
    const search = new URLSearchParams(params);
    if (next) search.set("status", next);
    else search.delete("status");
    setParams(search, { replace: true });
  }

  return (
    <section aria-labelledby="hypotheses-heading" className="section">
      <h2 id="hypotheses-heading">Hypotheses</h2>
      <p className="muted small">
        Every hypothesis states what would refute it, what was searched and what speaks against it.
        Drafts from gaps and conflicts are written by the system and wait for a person; only a
        reviewer accepts one.
      </p>
      {can("write_claims") ? <CreateForm workspaceId={workspaceId} projectId={project.id} /> : null}
      <div className="chips" role="group" aria-label="Filter by status">
        <button
          type="button"
          className="chip"
          aria-pressed={status === null}
          onClick={() => choose(null)}
        >
          All
        </button>
        {HYPOTHESIS_STATUSES.map((option) => (
          <button
            key={option}
            type="button"
            className="chip"
            aria-pressed={status === option}
            onClick={() => choose(option)}
          >
            {HYPOTHESIS_STATUS[option].label}
          </button>
        ))}
      </div>
      <QueryState query={hypotheses} what="hypotheses">
        {({ items }) =>
          items.length === 0 ? (
            <EmptyState title="No hypotheses here">
              {status
                ? "None has this status."
                : "Write one, or draft one from a gap or a conflict assessment."}
            </EmptyState>
          ) : (
            <ul className="item-list">
              {items.map((hypothesis) => {
                const shown = HYPOTHESIS_STATUS[hypothesis.status];
                return (
                  <li key={hypothesis.id} className="item">
                    <Link
                      to={paths.hypothesis(workspaceId, project.id, hypothesis.id)}
                      className="item__title"
                    >
                      {hypothesis.statement}
                    </Link>
                    <div className="item__meta">
                      <StatusBadge tone={shown.tone}>{shown.label}</StatusBadge>
                      <OriginTag hypothesis={hypothesis} />
                      <span className="muted small">{formatDate(hypothesis.created_at)}</span>
                    </div>
                  </li>
                );
              })}
            </ul>
          )
        }
      </QueryState>
    </section>
  );
}
