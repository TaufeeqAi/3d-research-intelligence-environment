import type {
  EvidenceRole,
  ExperimentProposal,
  HypothesisDetail,
  HypothesisEvidence,
} from "@research/api-client";
import { Notice, StatusBadge } from "@research/ui";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { EvidenceLink } from "../../components/EvidenceLink";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, humanize, plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useProject } from "../projects/hooks";
import { ComparabilityCell } from "../projects/ResultsTable";
import { reloading, type Target, useHypothesis, useHypothesisAction } from "./hooks";
import { CriterionForm, EditForm, EvidenceForm, ProposalForm, ReviewForm } from "./HypothesisForms";
import { OriginTag } from "./HypothesesPage";
import {
  EVIDENCE_ROLE,
  HYPOTHESIS_STATUS,
  REVIEW_OUTCOME,
  REVIEW_REQUIREMENTS,
  conditionValueText,
  isCounterEvidence,
} from "./labels";

function Checklist({ hypothesis }: { hypothesis: HypothesisDetail }) {
  const missing = new Set(hypothesis.missing_for_review.map((item) => item.key));
  return (
    <section aria-labelledby="checklist-heading" className="section">
      <h3 id="checklist-heading">Before review</h3>
      <ul className="checks">
        {REVIEW_REQUIREMENTS.map((requirement) => {
          const met = !missing.has(requirement.key);
          return (
            <li key={requirement.key} className={`check ${met ? "check--ok" : "check--failed"}`}>
              {requirement.label}
              <span className="visually-hidden">{met ? " (done)" : " (missing)"}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Statement({ hypothesis }: { hypothesis: HypothesisDetail }) {
  return (
    <dl className="conditions">
      {hypothesis.motivation ? (
        <div>
          <dt>Motivation</dt>
          <dd>{hypothesis.motivation}</dd>
        </div>
      ) : null}
      <div>
        <dt>Null hypothesis</dt>
        <dd>
          {hypothesis.null_hypothesis ??
            (hypothesis.null_not_applicable_reason ? (
              <>None applies: {hypothesis.null_not_applicable_reason}</>
            ) : (
              <span className="muted">Not stated yet</span>
            ))}
        </dd>
      </div>
      <div>
        <dt>Predicted observation</dt>
        <dd>{hypothesis.predicted_observation ?? <span className="muted">Not stated yet</span>}</dd>
      </div>
      <div>
        <dt>Assumptions</dt>
        <dd>
          {hypothesis.assumptions.length > 0 ? (
            <ul className="plain-list">
              {hypothesis.assumptions.map((assumption) => (
                <li key={assumption}>{assumption}</li>
              ))}
            </ul>
          ) : (
            <span className="muted">None stated</span>
          )}
        </dd>
      </div>
    </dl>
  );
}

/** What was searched before the hypothesis was proposed, and what that does not cover. */
function Coverage({ hypothesis }: { hypothesis: HypothesisDetail }) {
  const coverage = hypothesis.coverage;
  return (
    <section aria-labelledby="coverage-heading" className="tray">
      <h3 id="coverage-heading" className="tray__title">
        What was searched
      </h3>
      {coverage ? (
        <>
          <dl className="conditions">
            <div>
              <dt>Papers considered</dt>
              <dd>{coverage.papers_considered}</dd>
            </div>
            <div>
              <dt>Searches</dt>
              <dd>
                {coverage.queries.length > 0
                  ? coverage.queries.map((query) => `“${query}”`).join(", ")
                  : "none recorded"}
                {coverage.retrieval_modes.length > 0
                  ? ` (${coverage.retrieval_modes.join(", ")})`
                  : ""}
              </dd>
            </div>
            <div>
              <dt>Other literature</dt>
              <dd>
                {coverage.external_sources.length === 0
                  ? "None: no source outside this project was searched."
                  : plural(coverage.external_sources.length, "external source")}
              </dd>
            </div>
            <div>
              <dt>Counter-evidence searched</dt>
              <dd>{formatDate(hypothesis.counterevidence_searched_at)}</dd>
            </div>
            <div>
              <dt>Corpus snapshot</dt>
              <dd className="mono small">{coverage.corpus_snapshot_id}</dd>
            </div>
          </dl>
          <p className="tray__text">{coverage.limitations}</p>
        </>
      ) : (
        <p className="tray__text">
          Nothing has been searched for this hypothesis yet. Search for counter-evidence to record
          what was searched and what was found.
        </p>
      )}
    </section>
  );
}

function EvidenceItem({
  workspaceId,
  item,
  canRemove,
  onRemove,
}: {
  workspaceId: string;
  item: HypothesisEvidence;
  canRemove: boolean;
  onRemove: () => void;
}) {
  const counter = isCounterEvidence(item);
  return (
    <li className="evidence-card">
      <p className="no-margin">
        {counter ? <span className="tag tag--warning">Counter-evidence</span> : null}{" "}
        {item.label ??
          (item.result_id ? "A reported result" : item.claim_id ? "A claim" : "A passage")}
      </p>
      {item.note ? <p className="muted small no-margin">{item.note}</p> : null}
      <div className="source__foot">
        <span className="muted small">
          {item.paper_title ?? ""}
          {item.version_label ? `, ${item.version_label}` : ""}
          {item.page_start ? `, page ${item.page_start}` : ""}
        </span>
        <span className="actions">
          {item.evidence_span_id ? (
            <EvidenceLink workspaceId={workspaceId} spanId={item.evidence_span_id} />
          ) : null}
          {canRemove ? (
            <button
              type="button"
              className="button button--quiet"
              onClick={onRemove}
              aria-label={`Remove the evidence ${item.label ?? item.id}`}
            >
              Remove
            </button>
          ) : null}
        </span>
      </div>
    </li>
  );
}

const ROLES: EvidenceRole[] = ["support", "refute", "context"];

function Evidence({
  workspaceId,
  hypothesis,
  target,
  editable,
  onReload,
}: {
  workspaceId: string;
  hypothesis: HypothesisDetail;
  target: Target;
  editable: boolean;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  const counter = hypothesis.evidence.filter(isCounterEvidence).length;
  function remove(linkId: string) {
    action.mutate((api) =>
      unwrap(
        api.DELETE(
          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/evidence/{link_id}",
          {
            params: {
              path: { ...target, link_id: linkId },
              query: { expected_version: hypothesis.row_version },
            },
          },
        ),
      ),
    );
  }
  return (
    <section aria-labelledby="evidence-heading" className="section">
      <h3 id="evidence-heading">Evidence</h3>
      {hypothesis.counterevidence_searched_at ? (
        <p className="muted small">
          {counter > 0
            ? `${plural(counter, "passage")} found by the counter-evidence search may contradict or qualify it.`
            : "The counter-evidence search found none in the searched scope."}
        </p>
      ) : null}
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
      {ROLES.map((role) => {
        const items = hypothesis.evidence.filter((item) => item.evidence_role === role);
        return (
          <section key={role} aria-label={EVIDENCE_ROLE[role]}>
            <h4 className="small-heading">
              {EVIDENCE_ROLE[role]} ({items.length})
            </h4>
            {items.length === 0 ? (
              <p className="muted small">None.</p>
            ) : (
              <ul className="evidence-list">
                {items.map((item) => (
                  <EvidenceItem
                    key={item.id}
                    workspaceId={workspaceId}
                    item={item}
                    canRemove={editable}
                    onRemove={() => remove(item.id)}
                  />
                ))}
              </ul>
            )}
          </section>
        );
      })}
      {editable ? (
        <details>
          <summary>Add evidence</summary>
          <EvidenceForm
            workspaceId={workspaceId}
            hypothesis={hypothesis}
            target={target}
            onReload={onReload}
          />
        </details>
      ) : null}
    </section>
  );
}

function Criteria({
  hypothesis,
  target,
  editable,
  onReload,
}: {
  hypothesis: HypothesisDetail;
  target: Target;
  editable: boolean;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  const proposals = new Map(hypothesis.proposals.map((item) => [item.id, item]));
  return (
    <section aria-labelledby="criteria-heading" className="section">
      <h3 id="criteria-heading">What would refute it</h3>
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
      {hypothesis.criteria.length === 0 ? (
        <p className="muted">No falsification criterion yet.</p>
      ) : (
        <ul className="item-list">
          {hypothesis.criteria.map((criterion) => (
            <li key={criterion.id} className="item">
              <p className="no-margin">
                <strong>If</strong> {criterion.observable_outcome}
              </p>
              <p className="no-margin">
                <strong>Then</strong> {criterion.decision_rule}
              </p>
              {criterion.experiment_proposal_id ? (
                <p className="muted small no-margin">
                  Tested by:{" "}
                  {proposals.get(criterion.experiment_proposal_id)?.design_summary ??
                    "an experiment proposal"}
                </p>
              ) : null}
              {editable ? (
                <button
                  type="button"
                  className="button button--quiet"
                  onClick={() =>
                    action.mutate((api) =>
                      unwrap(
                        api.DELETE(
                          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/criteria/{criterion_id}",
                          {
                            params: {
                              path: { ...target, criterion_id: criterion.id },
                              query: { expected_version: hypothesis.row_version },
                            },
                          },
                        ),
                      ),
                    )
                  }
                  aria-label={`Remove the criterion: ${criterion.observable_outcome}`}
                >
                  Remove
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {editable ? (
        <details>
          <summary>Add a falsification criterion</summary>
          <CriterionForm hypothesis={hypothesis} target={target} onReload={onReload} />
        </details>
      ) : null}
    </section>
  );
}

function namedItems(items: ExperimentProposal["datasets"]): string {
  return items
    .map((item) => {
      const name = typeof item["name"] === "string" ? item["name"] : "";
      const extra = [item["version"], item["protocol"]].filter(
        (value): value is string => typeof value === "string" && value !== "",
      );
      return extra.length > 0 ? `${name} (${extra.join(", ")})` : name;
    })
    .filter(Boolean)
    .join("; ");
}

function Proposal({
  proposal,
  version,
  target,
  editable,
  onReload,
}: {
  proposal: ExperimentProposal;
  /** The row version of the hypothesis on screen. */
  version: number;
  target: Target;
  editable: boolean;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  return (
    <li className="card stack-sm">
      <p className="card__title no-margin">{proposal.design_summary}</p>
      <dl className="conditions">
        <div>
          <dt>Datasets</dt>
          <dd>{namedItems(proposal.datasets) || <span className="muted">None named</span>}</dd>
        </div>
        <div>
          <dt>Metrics and protocols</dt>
          <dd>{namedItems(proposal.metrics) || <span className="muted">None named</span>}</dd>
        </div>
        <div>
          <dt>Planned conditions</dt>
          <dd>
            {proposal.planned_conditions.length > 0
              ? proposal.planned_conditions
                  .map(
                    (condition) =>
                      `${humanize(condition.key)}: ${conditionValueText({
                        value: condition.value_text,
                        unit: condition.unit,
                        source: condition.value_source,
                      })}`,
                  )
                  .join("; ")
              : "None planned"}
          </dd>
        </div>
        <div>
          <dt>Controls</dt>
          <dd>{proposal.controls.join("; ") || <span className="muted">None</span>}</dd>
        </div>
        <div>
          <dt>Seeds</dt>
          <dd>{proposal.seeds.join(", ") || <span className="muted">None</span>}</dd>
        </div>
      </dl>
      <h4 className="small-heading">Baselines</h4>
      {proposal.baselines.length === 0 ? (
        <p className="muted small no-margin">No baseline.</p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <caption className="visually-hidden">
              Baselines and whether their reported result is comparable with the planned conditions
            </caption>
            <thead>
              <tr>
                <th scope="col">Method</th>
                <th scope="col">Reported result</th>
                <th scope="col">Comparability with the plan</th>
              </tr>
            </thead>
            <tbody>
              {proposal.baselines.map((baseline) => (
                <tr key={baseline.id}>
                  <th scope="row">{baseline.entity_name ?? "A method"}</th>
                  <td>{baseline.result_label ?? <span className="muted">none</span>}</td>
                  <td>
                    {baseline.comparison ? (
                      <ComparabilityCell comparability={baseline.comparison} />
                    ) : (
                      <span className="muted small">No reported result to compare</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editable ? (
        <div className="actions">
          <button
            type="button"
            className="button button--quiet"
            onClick={() =>
              action.mutate((api) =>
                unwrap(
                  api.DELETE(
                    "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/proposals/{proposal_id}",
                    {
                      params: {
                        path: { ...target, proposal_id: proposal.id },
                        query: { expected_version: version },
                      },
                    },
                  ),
                ),
              )
            }
            aria-label={`Remove the proposal: ${proposal.design_summary}`}
          >
            Remove the proposal
          </button>
        </div>
      ) : null}
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </li>
  );
}

type Move = "counterevidence-search" | "propose" | "submit" | "archive";

function Actions({
  workspaceId,
  hypothesis,
  target,
  onEdit,
  onReload,
}: {
  workspaceId: string;
  hypothesis: HypothesisDetail;
  target: Target;
  onEdit: () => void;
  onReload: () => void;
}) {
  const can = useCan(workspaceId);
  const action = useHypothesisAction(target);
  const status = hypothesis.status;
  const editable = status === "draft" || status === "proposed";
  const canWrite = can("write_claims");
  const ready = hypothesis.missing_for_review.length === 0;

  function move(step: Move) {
    const body = { expected_version: hypothesis.row_version };
    action.mutate((api) => {
      switch (step) {
        case "counterevidence-search":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/counterevidence-search",
              { params: { path: target }, body },
            ),
          );
        case "propose":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/propose",
              { params: { path: target }, body },
            ),
          );
        case "submit":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/submit",
              { params: { path: target }, body },
            ),
          );
        case "archive":
          return unwrap(
            api.POST(
              "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/archive",
              { params: { path: target }, body },
            ),
          );
      }
    });
  }

  const busy = action.isPending;
  const buttons = [
    canWrite && editable ? (
      <button key="edit" type="button" className="button" onClick={onEdit}>
        Edit the text
      </button>
    ) : null,
    canWrite && editable ? (
      <button
        key="search"
        type="button"
        className="button"
        disabled={busy}
        onClick={() => move("counterevidence-search")}
      >
        {hypothesis.counterevidence_searched_at
          ? "Search for counter-evidence again"
          : "Search for counter-evidence"}
      </button>
    ) : null,
    canWrite && status === "draft" ? (
      <button
        key="propose"
        type="button"
        className="button"
        disabled={busy}
        onClick={() => move("propose")}
      >
        Propose
      </button>
    ) : null,
    canWrite && status === "proposed" ? (
      <button
        key="submit"
        type="button"
        className="button button--primary"
        disabled={busy || !ready}
        aria-describedby={ready ? undefined : "submit-blocked"}
        onClick={() => move("submit")}
      >
        Submit for review
      </button>
    ) : null,
    can("manage_projects") && status !== "archived" && status !== "under_review" ? (
      <button
        key="archive"
        type="button"
        className="button button--quiet"
        disabled={busy}
        onClick={() => move("archive")}
      >
        Archive
      </button>
    ) : null,
  ].filter(Boolean);
  if (buttons.length === 0) return null;
  return (
    <div className="stack-sm">
      <div className="actions">{buttons}</div>
      {canWrite && status === "proposed" && !ready ? (
        <p id="submit-blocked" className="muted small no-margin">
          Submitting needs everything under Before review.
        </p>
      ) : null}
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </div>
  );
}

/**
 * The hypothesis workbench (workflow E): the statement and what would refute it, the evidence
 * for and against it, the experiments that would test it, what was searched, and a person's
 * review. Nothing the system drafted is accepted until a reviewer accepts it (requirement E4).
 */
export function HypothesisPage() {
  const { workspaceId, project } = useProject();
  const { hypothesisId = "" } = useParams();
  const hypothesis = useHypothesis(workspaceId, project.id, hypothesisId);
  const can = useCan(workspaceId);
  const [editing, setEditing] = useState(false);
  const target: Target = {
    workspace_id: workspaceId,
    project_id: project.id,
    hypothesis_id: hypothesisId,
  };
  const reload = () => void hypothesis.refetch();

  return (
    <section aria-labelledby="hypothesis-heading" className="section">
      <p className="small no-margin">
        <Link to={paths.hypotheses(workspaceId, project.id)}>All hypotheses</Link>
      </p>
      <QueryState query={hypothesis} what="hypothesis">
        {(data) => {
          const status = HYPOTHESIS_STATUS[data.status];
          const editable =
            can("write_claims") && (data.status === "draft" || data.status === "proposed");
          const basis = typeof data.basis["kind"] === "string" ? String(data.basis["kind"]) : null;
          return (
            <div className="stack">
              <h2 id="hypothesis-heading">{data.statement}</h2>
              <div className="item__meta">
                <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                <OriginTag hypothesis={data} />
                <span className="muted small">
                  {formatDate(data.created_at)}
                  {data.updated_at ? ` · changed ${formatDate(data.updated_at)}` : ""}
                </span>
              </div>
              {data.origin === "system_generated" &&
              (data.status === "draft" || data.status === "proposed") ? (
                <Notice tone="warning" title="Drafted by the system">
                  Written from{" "}
                  {basis === "conflict"
                    ? "a conflict assessment"
                    : basis === "gap"
                      ? "a gap analysis"
                      : "the project's records"}{" "}
                  by fixed rules. It is a proposal, not a finding: a person checks it, and only a
                  reviewer accepts it.
                </Notice>
              ) : null}
              <Actions
                workspaceId={workspaceId}
                hypothesis={data}
                target={target}
                onEdit={() => setEditing(true)}
                onReload={reload}
              />
              {editing && editable ? (
                <EditForm
                  key={data.row_version}
                  hypothesis={data}
                  target={target}
                  onDone={() => setEditing(false)}
                  onReload={reload}
                />
              ) : (
                <Statement hypothesis={data} />
              )}
              <Checklist hypothesis={data} />
              <Coverage hypothesis={data} />
              <Criteria hypothesis={data} target={target} editable={editable} onReload={reload} />
              <Evidence
                workspaceId={workspaceId}
                hypothesis={data}
                target={target}
                editable={editable}
                onReload={reload}
              />
              <section aria-labelledby="proposals-heading" className="section">
                <h3 id="proposals-heading">Experiments that would test it</h3>
                {data.proposals.length === 0 ? (
                  <p className="muted">No experiment proposal yet.</p>
                ) : (
                  <ul className="card-list plain-list">
                    {data.proposals.map((proposal) => (
                      <Proposal
                        key={proposal.id}
                        proposal={proposal}
                        version={data.row_version}
                        target={target}
                        editable={editable}
                        onReload={reload}
                      />
                    ))}
                  </ul>
                )}
                {editable ? (
                  <details>
                    <summary>Propose an experiment</summary>
                    <ProposalForm
                      workspaceId={workspaceId}
                      hypothesis={data}
                      target={target}
                      onReload={reload}
                    />
                  </details>
                ) : null}
              </section>
              <section aria-labelledby="reviews-heading" className="section">
                <h3 id="reviews-heading">Review</h3>
                {data.reviews.length === 0 ? (
                  <p className="muted">Not reviewed yet.</p>
                ) : (
                  <ol className="item-list">
                    {data.reviews.map((review) => (
                      <li key={review.id} className="item">
                        <strong>{REVIEW_OUTCOME[review.decision]}</strong>
                        <span className="muted small"> · {formatDate(review.created_at)}</span>
                        {review.rationale ? <p className="no-margin">{review.rationale}</p> : null}
                      </li>
                    ))}
                  </ol>
                )}
                {data.status === "under_review" && can("review") ? (
                  <ReviewForm
                    key={data.row_version}
                    hypothesis={data}
                    target={target}
                    onReload={reload}
                  />
                ) : null}
              </section>
            </div>
          );
        }}
      </QueryState>
    </section>
  );
}
