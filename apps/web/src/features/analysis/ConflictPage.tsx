import type {
  ConditionRow,
  ConflictAssessmentDetail,
  ConflictEvidence,
  ConflictType,
} from "@research/api-client";
import { Notice, StatusBadge } from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { EvidenceLink } from "../../components/EvidenceLink";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, humanize } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject } from "../projects/hooks";
import { keys, reloading, useConflict, useConflictHistory } from "./hooks";
import {
  CONFLICT_ORIGIN,
  CONFLICT_STATUS,
  CONFLICT_TYPE,
  CONFLICT_TYPES,
  conditionValueText,
  sideSummary,
  type SideSummary,
} from "./labels";

function SideCard({
  workspaceId,
  letter,
  side,
}: {
  workspaceId: string;
  letter: "A" | "B";
  side: SideSummary;
}) {
  return (
    <section className="card" aria-label={`Side ${letter}`}>
      <p className="small-heading no-margin">
        Side {letter} · {humanize(side.type)}
      </p>
      <p className="card__title">{side.label}</p>
      {side.paperId && side.paperTitle ? (
        <p className="small no-margin">
          <Link
            to={paths.paper(workspaceId, side.paperId, {
              version: side.paperVersionId ?? undefined,
            })}
          >
            {side.paperTitle}
          </Link>
          {side.versionLabel ? <span className="muted"> · {side.versionLabel}</span> : null}
        </p>
      ) : (
        <p className="muted small no-margin">Asserted in this project</p>
      )}
      {side.details.length > 0 ? (
        <dl className="conditions">
          {side.details.map((detail) => (
            <div key={detail.label}>
              <dt>{detail.label}</dt>
              <dd>{detail.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </section>
  );
}

type Comparison = "matching" | "differing" | "unknown";

const COMPARISON: Record<Comparison, string> = {
  matching: "Match",
  differing: "Differ",
  unknown: "Unknown on a side",
};

function ConditionTable({ assessment }: { assessment: ConflictAssessmentDetail }) {
  const rows: { row: ConditionRow; comparison: Comparison }[] = [
    ...assessment.differing_conditions.map((row) => ({ row, comparison: "differing" as const })),
    ...assessment.unknown_conditions.map((row) => ({ row, comparison: "unknown" as const })),
    ...assessment.matching_conditions.map((row) => ({ row, comparison: "matching" as const })),
  ];
  if (rows.length === 0) {
    return <p className="muted">Neither side records a condition the rules compare.</p>;
  }
  return (
    <div className="table-wrap">
      <table className="table">
        <caption className="visually-hidden">
          Conditions of the two sides: which match, which differ and which one side does not report
        </caption>
        <thead>
          <tr>
            <th scope="col">Condition</th>
            <th scope="col">Side A</th>
            <th scope="col">Side B</th>
            <th scope="col">Comparison</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ row, comparison }) => (
            <tr key={`${comparison}-${row.key}`}>
              <th scope="row" className="capitalize">
                {humanize(row.key)}
                {row.key_condition ? <span className="tag">key</span> : null}
              </th>
              <td>{conditionValueText(row.a)}</td>
              <td>{conditionValueText(row.b)}</td>
              <td
                className={
                  comparison === "differing"
                    ? "cell--differs"
                    : comparison === "unknown"
                      ? "cell--unconfirmed"
                      : undefined
                }
              >
                {COMPARISON[comparison]}
                {row.inferred_difference ? (
                  <div className="muted small">
                    Inferred values differ; inferred values never decide.
                  </div>
                ) : null}
                {row.confirmed === false ? (
                  <div className="muted small">Not confirmed by a reviewer.</div>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EvidenceList({
  workspaceId,
  items,
  letter,
}: {
  workspaceId: string;
  items: ConflictEvidence[];
  letter: "A" | "B";
}) {
  return (
    <section aria-label={`Evidence of side ${letter}`}>
      <h4 className="small-heading">Side {letter}</h4>
      {items.length === 0 ? (
        <p className="muted small">No evidence span is linked.</p>
      ) : (
        <ul className="evidence-list">
          {items.map((item) => (
            <li key={item.id} className="evidence-card">
              <blockquote className="source__passage">
                {item.exact_text ?? "Passage not available"}
              </blockquote>
              <div className="source__foot">
                <span className="muted small">
                  {item.evidence_role === "support" ? "States this side" : "States a condition"}
                  {item.paper_title ? ` · ${item.paper_title}` : ""}
                  {item.version_label ? `, ${item.version_label}` : ""}
                  {item.page_start ? `, page ${item.page_start}` : ""}
                </span>
                <EvidenceLink workspaceId={workspaceId} spanId={item.span_id} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function History({
  workspaceId,
  projectId,
  assessment,
}: {
  workspaceId: string;
  projectId: string;
  assessment: ConflictAssessmentDetail;
}) {
  const history = useConflictHistory(workspaceId, projectId, assessment.id);
  return (
    <section aria-labelledby="history-heading" className="section">
      <h3 id="history-heading">History</h3>
      <QueryState query={history} what="history">
        {({ items }) => (
          <ol className="item-list">
            {items.map((revision) => {
              const status = CONFLICT_STATUS[revision.status];
              const current = revision.id === assessment.id;
              return (
                <li key={revision.id} className="item" aria-current={current ? "true" : undefined}>
                  <div className="item__meta">
                    <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                    {revision.conflict_type ? (
                      <span className="small">{CONFLICT_TYPE[revision.conflict_type]}</span>
                    ) : null}
                    <span className="muted small">
                      opened {formatDate(revision.created_at)}
                      {revision.decided_at ? ` · decided ${formatDate(revision.decided_at)}` : ""}
                    </span>
                    {current ? (
                      <strong className="small">This revision</strong>
                    ) : (
                      <Link
                        to={paths.conflict(workspaceId, projectId, revision.id)}
                        className="small"
                      >
                        Open this revision
                      </Link>
                    )}
                    {revision.is_current ? <span className="tag">current</span> : null}
                  </div>
                  {revision.decision ? <p className="no-margin">{revision.decision}</p> : null}
                  {revision.decision_rationale ? (
                    <p className="muted small no-margin">{revision.decision_rationale}</p>
                  ) : null}
                </li>
              );
            })}
          </ol>
        )}
      </QueryState>
    </section>
  );
}

type Action = "refresh" | "revise" | "start-review" | "assess" | "dismiss";

function Decide({
  workspaceId,
  projectId,
  assessment,
  onReload,
}: {
  workspaceId: string;
  projectId: string;
  assessment: ConflictAssessmentDetail;
  onReload: () => void;
}) {
  const api = useApi();
  const can = useCan(workspaceId);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [type, setType] = useState<ConflictType>(
    assessment.proposed_type ?? "insufficient_evidence",
  );
  const [decision, setDecision] = useState("");
  const [rationale, setRationale] = useState("");
  const [dismissal, setDismissal] = useState("");
  const path = { workspace_id: workspaceId, project_id: projectId, assessment_id: assessment.id };
  const expected_version = assessment.row_version;

  const act = useMutation({
    mutationFn: (action: Action): Promise<ConflictAssessmentDetail> => {
      const versioned = { params: { path }, body: { expected_version } };
      switch (action) {
        case "assess":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts/{assessment_id}/assess",
              {
                params: { path },
                body: {
                  expected_version,
                  conflict_type: type,
                  decision: decision.trim(),
                  rationale: rationale.trim() || null,
                },
              },
            ),
          );
        case "dismiss":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts/{assessment_id}/dismiss",
              { params: { path }, body: { expected_version, rationale: dismissal.trim() } },
            ),
          );
        case "refresh":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts/{assessment_id}/refresh",
              versioned,
            ),
          );
        case "revise":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts/{assessment_id}/revise",
              versioned,
            ),
          );
        case "start-review":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts/{assessment_id}/start-review",
              versioned,
            ),
          );
      }
    },
    onSuccess: (detail) => {
      void queryClient.invalidateQueries({ queryKey: keys.conflicts(workspaceId, projectId) });
      queryClient.setQueryData(keys.conflict(workspaceId, projectId, detail.id), detail);
      if (detail.id !== assessment.id)
        void navigate(paths.conflict(workspaceId, projectId, detail.id));
    },
  });
  const draft = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST(
          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/drafts/from-conflict",
          {
            params: { path: { workspace_id: workspaceId, project_id: projectId } },
            body: { assessment_id: assessment.id },
          },
        ),
      ),
    onSuccess: (hypothesis) => {
      void queryClient.invalidateQueries({ queryKey: keys.hypotheses(workspaceId, projectId) });
      void navigate(paths.hypothesis(workspaceId, projectId, hypothesis.id));
    },
  });

  function submit(action: "assess" | "dismiss") {
    return (event: FormEvent) => {
      event.preventDefault();
      act.mutate(action);
    };
  }

  const canWrite = can("write_claims");
  const canReview = can("review");
  const final = assessment.status === "assessed" || assessment.status === "dismissed";
  const busy = act.isPending;
  if (!assessment.is_current) {
    return (
      <Notice tone="info" title="A later revision replaced this assessment">
        It is kept unchanged as part of the history below.
      </Notice>
    );
  }
  if (!canWrite && !canReview) return null;
  return (
    <section aria-labelledby="decide-heading" className="section">
      <h3 id="decide-heading">Decide</h3>
      <ActionError error={act.error} onReload={reloading(act, onReload)} />
      <div className="actions">
        {canReview && assessment.status === "candidate" ? (
          <button
            type="button"
            className="button button--primary"
            disabled={busy}
            onClick={() => act.mutate("start-review")}
          >
            Start review
          </button>
        ) : null}
        {canWrite && !final ? (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => act.mutate("refresh")}
          >
            Analyse again with current data
          </button>
        ) : null}
        {canWrite && final ? (
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => act.mutate("revise")}
          >
            Revise this decision
          </button>
        ) : null}
        {canWrite ? (
          <button
            type="button"
            className="button"
            disabled={draft.isPending}
            onClick={() => draft.mutate()}
          >
            Draft a hypothesis that explains it
          </button>
        ) : null}
      </div>
      <ActionError error={draft.error} />
      {canReview && assessment.status === "under_review" ? (
        <form className="form card" onSubmit={submit("assess")} aria-label="Assess the conflict">
          <div className="field">
            <label htmlFor="assess-type">Conflict type</label>
            <select
              id="assess-type"
              value={type}
              onChange={(event) => setType(event.target.value as ConflictType)}
            >
              {CONFLICT_TYPES.map((option) => (
                <option key={option} value={option}>
                  {CONFLICT_TYPE[option]}
                  {option === assessment.proposed_type ? " (proposed by the rules)" : ""}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="assess-decision">Conclusion</label>
            <textarea
              id="assess-decision"
              rows={3}
              required
              value={decision}
              onChange={(event) => setDecision(event.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="assess-rationale">Rationale (optional)</label>
            <textarea
              id="assess-rationale"
              rows={3}
              value={rationale}
              onChange={(event) => setRationale(event.target.value)}
            />
          </div>
          <div className="actions">
            <button
              type="submit"
              className="button button--primary"
              disabled={busy || !decision.trim()}
            >
              Record the decision
            </button>
          </div>
        </form>
      ) : null}
      {canReview && !final ? (
        <form className="form card" onSubmit={submit("dismiss")} aria-label="Dismiss the candidate">
          <div className="field">
            <label htmlFor="dismiss-rationale">Why it is not worth assessing</label>
            <textarea
              id="dismiss-rationale"
              rows={2}
              required
              value={dismissal}
              onChange={(event) => setDismissal(event.target.value)}
            />
          </div>
          <div className="actions">
            <button type="submit" className="button" disabled={busy || !dismissal.trim()}>
              Dismiss
            </button>
          </div>
        </form>
      ) : null}
    </section>
  );
}

/**
 * One conflict assessment (requirements D1 to D4): the two sides, how their conditions compare,
 * what could explain the difference, the evidence of each side, the type the rules propose
 * next to the reviewer's, the decision and its history.
 */
export function ConflictPage() {
  const { workspaceId, project } = useProject();
  const { assessmentId = "" } = useParams();
  const conflict = useConflict(workspaceId, project.id, assessmentId);

  return (
    <section aria-labelledby="conflict-heading" className="section">
      <p className="small no-margin">
        <Link to={paths.conflicts(workspaceId, project.id)}>All conflicts</Link>
      </p>
      <QueryState query={conflict} what="conflict assessment">
        {(assessment) => {
          const a = sideSummary(assessment, "a");
          const b = sideSummary(assessment, "b");
          const status = CONFLICT_STATUS[assessment.status];
          const evidenceA = assessment.evidence.filter((item) => item.side === "a");
          const evidenceB = assessment.evidence.filter((item) => item.side === "b");
          return (
            <div className="stack">
              <h2 id="conflict-heading">
                {a.label} <span className="muted">versus</span> {b.label}
              </h2>
              <div className="item__meta">
                <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                <span className="muted small">
                  {CONFLICT_ORIGIN[assessment.origin]} · opened {formatDate(assessment.created_at)}
                  {assessment.revisions > 1 ? ` · revision ${assessment.revisions}` : ""}
                </span>
              </div>
              <dl className="conditions" aria-label="Conflict type">
                <div>
                  <dt>Proposed by the rules</dt>
                  <dd>
                    {assessment.proposed_type
                      ? CONFLICT_TYPE[assessment.proposed_type]
                      : "No proposal"}
                    {typeof assessment.analysis["rules"] === "string" ? (
                      <span className="muted small"> ({String(assessment.analysis["rules"])})</span>
                    ) : null}
                  </dd>
                </div>
                <div>
                  <dt>Decided by a reviewer</dt>
                  <dd>
                    {assessment.conflict_type
                      ? CONFLICT_TYPE[assessment.conflict_type]
                      : "Not decided yet"}
                  </dd>
                </div>
              </dl>
              {assessment.decision ? (
                <Notice
                  tone={assessment.status === "dismissed" ? "info" : "success"}
                  title={assessment.status === "dismissed" ? "Dismissed" : "Decision"}
                >
                  <p className="no-margin">{assessment.decision}</p>
                  {assessment.decision_rationale ? (
                    <p className="muted small no-margin">{assessment.decision_rationale}</p>
                  ) : null}
                  {assessment.decided_at ? (
                    <p className="muted small no-margin">{formatDate(assessment.decided_at)}</p>
                  ) : null}
                </Notice>
              ) : null}
              <div className="grid-2">
                <SideCard workspaceId={workspaceId} letter="A" side={a} />
                <SideCard workspaceId={workspaceId} letter="B" side={b} />
              </div>
              <section aria-labelledby="conditions-heading" className="section">
                <h3 id="conditions-heading">Conditions</h3>
                <ConditionTable assessment={assessment} />
              </section>
              <section aria-labelledby="explanations-heading" className="section">
                <h3 id="explanations-heading">What else could explain it</h3>
                {assessment.alternative_explanations.length === 0 ? (
                  <p className="muted">The rules found no other explanation to offer.</p>
                ) : (
                  <ul className="item-list">
                    {assessment.alternative_explanations.map((explanation, index) => (
                      <li key={`${explanation.kind}-${index}`} className="item">
                        <p className="no-margin">{explanation.text}</p>
                        <p className="muted small no-margin">{humanize(explanation.kind)}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
              <section aria-labelledby="evidence-heading" className="section">
                <h3 id="evidence-heading">Evidence</h3>
                <div className="grid-2">
                  <EvidenceList workspaceId={workspaceId} items={evidenceA} letter="A" />
                  <EvidenceList workspaceId={workspaceId} items={evidenceB} letter="B" />
                </div>
              </section>
              <Decide
                key={assessment.row_version}
                workspaceId={workspaceId}
                projectId={project.id}
                assessment={assessment}
                onReload={() => void conflict.refetch()}
              />
              <History workspaceId={workspaceId} projectId={project.id} assessment={assessment} />
            </div>
          );
        }}
      </QueryState>
    </section>
  );
}
