import type {
  EvidenceRole,
  HypothesisDetail,
  HypothesisUpdate,
  ProjectResult,
  ProposalRequest,
  ReviewDecision,
} from "@research/api-client";
import { useState, type FormEvent } from "react";

import { ActionError } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { ClaimLimitNote, ClaimPicker } from "./ClaimPicker";
import {
  reloading,
  type Target,
  useHypothesisAction,
  useProjectClaims,
  useProjectResults,
} from "./hooks";
import { EVIDENCE_ROLE, REVIEW_DECISION } from "./labels";

function lines(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

function resultLabel(row: ProjectResult): string {
  const method = row.subject?.canonical_name ?? "Method not named";
  return `${method}: ${row.metric?.canonical_name ?? "value"} ${row.value_text}${row.unit ? ` ${row.unit}` : ""} (${row.paper_title}, ${row.version_label})`;
}

/** A reported result of the project, chosen by metric then by row. */
function ResultPicker({
  workspaceId,
  projectId,
  idPrefix,
  label,
  value,
  onChange,
}: {
  workspaceId: string;
  projectId: string;
  idPrefix: string;
  label: string;
  value: ProjectResult | null;
  onChange: (row: ProjectResult | null) => void;
}) {
  const [metricId, setMetricId] = useState<string | null>(null);
  const table = useProjectResults(workspaceId, projectId, metricId);
  const rows = table.data?.items ?? [];
  return (
    <div className="form--inline">
      <div className="field">
        <label htmlFor={`${idPrefix}-metric`}>Metric</label>
        <select
          id={`${idPrefix}-metric`}
          value={metricId ?? table.data?.metric?.id ?? ""}
          onChange={(event) => {
            setMetricId(event.target.value || null);
            onChange(null);
          }}
        >
          {(table.data?.metrics ?? []).map((usage) => (
            <option key={usage.metric.id} value={usage.metric.id}>
              {usage.metric.canonical_name}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor={`${idPrefix}-result`}>{label}</label>
        <select
          id={`${idPrefix}-result`}
          value={value?.id ?? ""}
          onChange={(event) => onChange(rows.find((row) => row.id === event.target.value) ?? null)}
        >
          <option value="">{rows.length === 0 ? "No reported result" : "Choose a result"}</option>
          {rows.map((row) => (
            <option key={row.id} value={row.id}>
              {resultLabel(row)}
            </option>
          ))}
        </select>
      </div>
    </div>
  );
}

const TEXT_FIELDS = [
  "statement",
  "motivation",
  "null_hypothesis",
  "null_not_applicable_reason",
  "predicted_observation",
] as const;

type TextField = (typeof TEXT_FIELDS)[number];

const TEXT_LABEL: Record<TextField, string> = {
  statement: "Statement",
  motivation: "Motivation",
  null_hypothesis: "Null hypothesis",
  null_not_applicable_reason: "Why no null hypothesis applies",
  predicted_observation: "Predicted observation",
};

/** The text of a draft or proposed hypothesis; only what changed is sent. */
export function EditForm({
  hypothesis,
  target,
  onDone,
  onReload,
}: {
  hypothesis: HypothesisDetail;
  target: Target;
  onDone: () => void;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  const [values, setValues] = useState<Record<TextField, string>>(() => ({
    statement: hypothesis.statement,
    motivation: hypothesis.motivation ?? "",
    null_hypothesis: hypothesis.null_hypothesis ?? "",
    null_not_applicable_reason: hypothesis.null_not_applicable_reason ?? "",
    predicted_observation: hypothesis.predicted_observation ?? "",
  }));
  const [assumptions, setAssumptions] = useState(hypothesis.assumptions.join("\n"));

  function submit(event: FormEvent) {
    event.preventDefault();
    const body: HypothesisUpdate = { expected_version: hypothesis.row_version };
    for (const field of TEXT_FIELDS) {
      const next = values[field].trim();
      const current = (hypothesis[field] ?? "").trim();
      if (next !== current) body[field] = next || null;
    }
    const nextAssumptions = lines(assumptions);
    if (nextAssumptions.join("\n") !== hypothesis.assumptions.join("\n")) {
      body.assumptions = nextAssumptions;
    }
    action.mutate(
      (api) =>
        unwrap(
          api.PATCH(
            "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}",
            { params: { path: target }, body },
          ),
        ),
      { onSuccess: onDone },
    );
  }

  const searched = hypothesis.coverage_record_id !== null;
  return (
    <form className="form card" onSubmit={submit} aria-label="Edit the hypothesis">
      {TEXT_FIELDS.map((field) => (
        <div className="field" key={field}>
          <label htmlFor={`edit-${field}`}>{TEXT_LABEL[field]}</label>
          <textarea
            id={`edit-${field}`}
            rows={field === "statement" || field === "predicted_observation" ? 2 : 3}
            required={field === "statement"}
            value={values[field]}
            onChange={(event) => setValues({ ...values, [field]: event.target.value })}
          />
        </div>
      ))}
      <div className="field">
        <label htmlFor="edit-assumptions">Assumptions (one per line)</label>
        <textarea
          id="edit-assumptions"
          rows={3}
          value={assumptions}
          onChange={(event) => setAssumptions(event.target.value)}
        />
      </div>
      {searched ? (
        <p className="muted small no-margin">
          Changing the statement or the prediction clears the record of what was searched; search
          for counter-evidence again afterwards.
        </p>
      ) : null}
      <div className="actions">
        <button type="submit" className="button button--primary" disabled={action.isPending}>
          Save
        </button>
        <button type="button" className="button button--quiet" onClick={onDone}>
          Cancel
        </button>
      </div>
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </form>
  );
}

export function EvidenceForm({
  workspaceId,
  hypothesis,
  target,
  onReload,
}: {
  workspaceId: string;
  hypothesis: HypothesisDetail;
  target: Target;
  onReload: () => void;
}) {
  const projectId = hypothesis.project_id;
  const action = useHypothesisAction(target);
  const claims = useProjectClaims(workspaceId, projectId);
  const [role, setRole] = useState<EvidenceRole>("support");
  const [kind, setKind] = useState<"result" | "claim">("result");
  const [row, setRow] = useState<ProjectResult | null>(null);
  const [claimId, setClaimId] = useState("");
  const [note, setNote] = useState("");
  const claimItems = claims.data?.items ?? [];
  const chosen = kind === "result" ? row !== null : claimId !== "";

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!chosen) return;
    const source = kind === "result" ? { result_id: row!.id } : { claim_id: claimId };
    action.mutate(
      (api) =>
        unwrap(
          api.POST(
            "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/evidence",
            {
              params: { path: target },
              body: {
                expected_version: hypothesis.row_version,
                evidence_role: role,
                ...source,
                note: note.trim() || null,
              },
            },
          ),
        ),
      {
        onSuccess: () => {
          setRow(null);
          setClaimId("");
          setNote("");
        },
      },
    );
  }

  return (
    <form className="form card" onSubmit={submit} aria-label="Add evidence">
      <div className="field">
        <label htmlFor="evidence-role">Role</label>
        <select
          id="evidence-role"
          value={role}
          onChange={(event) => setRole(event.target.value as EvidenceRole)}
        >
          {(Object.keys(EVIDENCE_ROLE) as EvidenceRole[]).map((option) => (
            <option key={option} value={option}>
              {EVIDENCE_ROLE[option]}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor="evidence-kind">Evidence</label>
        <select
          id="evidence-kind"
          value={kind}
          onChange={(event) => setKind(event.target.value as "result" | "claim")}
        >
          <option value="result">A reported result</option>
          <option value="claim" disabled={claimItems.length === 0}>
            A claim of this project or its papers
          </option>
        </select>
      </div>
      {kind === "result" ? (
        <ResultPicker
          workspaceId={workspaceId}
          projectId={projectId}
          idPrefix="evidence"
          label="Reported result"
          value={row}
          onChange={setRow}
        />
      ) : (
        <>
          <ClaimPicker
            workspaceId={workspaceId}
            id="evidence-claim"
            label="Claim"
            claims={claimItems}
            value={claimId}
            onChange={setClaimId}
          />
          <ClaimLimitNote truncated={claims.data?.truncated ?? false} />
        </>
      )}
      <div className="field">
        <label htmlFor="evidence-note">Note (optional)</label>
        <input id="evidence-note" value={note} onChange={(event) => setNote(event.target.value)} />
      </div>
      <div className="actions">
        <button type="submit" className="button" disabled={!chosen || action.isPending}>
          Add the evidence
        </button>
      </div>
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </form>
  );
}

export function CriterionForm({
  hypothesis,
  target,
  onReload,
}: {
  hypothesis: HypothesisDetail;
  target: Target;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  const [outcome, setOutcome] = useState("");
  const [rule, setRule] = useState("");
  const [proposal, setProposal] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    action.mutate(
      (api) =>
        unwrap(
          api.POST(
            "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/criteria",
            {
              params: { path: target },
              body: {
                expected_version: hypothesis.row_version,
                observable_outcome: outcome.trim(),
                decision_rule: rule.trim(),
                experiment_proposal_id: proposal || null,
              },
            },
          ),
        ),
      {
        onSuccess: () => {
          setOutcome("");
          setRule("");
          setProposal("");
        },
      },
    );
  }

  return (
    <form className="form card" onSubmit={submit} aria-label="Add a falsification criterion">
      <div className="field">
        <label htmlFor="criterion-outcome">Observable outcome</label>
        <textarea
          id="criterion-outcome"
          rows={2}
          required
          value={outcome}
          onChange={(event) => setOutcome(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="criterion-rule">Decision rule that would refute the hypothesis</label>
        <textarea
          id="criterion-rule"
          rows={2}
          required
          value={rule}
          onChange={(event) => setRule(event.target.value)}
        />
      </div>
      {hypothesis.proposals.length > 0 ? (
        <div className="field">
          <label htmlFor="criterion-proposal">Tested by (optional)</label>
          <select
            id="criterion-proposal"
            value={proposal}
            onChange={(event) => setProposal(event.target.value)}
          >
            <option value="">No experiment proposal</option>
            {hypothesis.proposals.map((item) => (
              <option key={item.id} value={item.id}>
                {item.design_summary}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      <div className="actions">
        <button
          type="submit"
          className="button"
          disabled={!outcome.trim() || !rule.trim() || action.isPending}
        >
          Add the criterion
        </button>
      </div>
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </form>
  );
}

function planned(text: string): NonNullable<ProposalRequest["planned_conditions"]> {
  return lines(text).map((line) => {
    const colon = line.indexOf(":", line.startsWith("custom:") ? 7 : 0);
    const key = (colon < 0 ? line : line.slice(0, colon)).trim();
    return { key, value_text: colon < 0 ? "" : line.slice(colon + 1).trim() };
  });
}

function named(text: string): NonNullable<ProposalRequest["metrics"]> {
  return lines(text).map((line) => {
    const colon = line.indexOf(":");
    if (colon < 0) return { name: line };
    return { name: line.slice(0, colon).trim(), protocol: line.slice(colon + 1).trim() || null };
  });
}

export function ProposalForm({
  workspaceId,
  hypothesis,
  target,
  onReload,
}: {
  workspaceId: string;
  hypothesis: HypothesisDetail;
  target: Target;
  onReload: () => void;
}) {
  const projectId = hypothesis.project_id;
  const action = useHypothesisAction(target);
  const [summary, setSummary] = useState("");
  const [datasets, setDatasets] = useState("");
  const [metrics, setMetrics] = useState("");
  const [conditions, setConditions] = useState("");
  const [controls, setControls] = useState("");
  const [seeds, setSeeds] = useState("");
  const [baseline, setBaseline] = useState<ProjectResult | null>(null);
  const [baselines, setBaselines] = useState<ProjectResult[]>([]);

  const seedList = seeds
    .split(/[\s,]+/)
    .filter(Boolean)
    .map((value) => Number(value));
  const seedsValid = seedList.every((value) => Number.isInteger(value) && value >= 0);

  function submit(event: FormEvent) {
    event.preventDefault();
    const body: ProposalRequest = {
      expected_version: hypothesis.row_version,
      design_summary: summary.trim(),
      datasets: named(datasets),
      metrics: named(metrics),
      controls: lines(controls),
      seeds: seedList,
      planned_conditions: planned(conditions),
      compute_estimate: {},
      baselines: baselines.map((row) => ({
        entity_id: row.subject!.id,
        reported_result_id: row.id,
      })),
    };
    action.mutate(
      (api) =>
        unwrap(
          api.POST(
            "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/proposals",
            { params: { path: target }, body },
          ),
        ),
      {
        onSuccess: () => {
          setSummary("");
          setDatasets("");
          setMetrics("");
          setConditions("");
          setControls("");
          setSeeds("");
          setBaselines([]);
        },
      },
    );
  }

  return (
    <form className="form card" onSubmit={submit} aria-label="Propose an experiment">
      <div className="field">
        <label htmlFor="proposal-summary">Design</label>
        <textarea
          id="proposal-summary"
          rows={3}
          required
          value={summary}
          onChange={(event) => setSummary(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="proposal-datasets">Datasets (one per line; “name: version” allowed)</label>
        <textarea
          id="proposal-datasets"
          rows={2}
          value={datasets}
          onChange={(event) => setDatasets(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="proposal-metrics">Metrics (one per line, “name: protocol”)</label>
        <textarea
          id="proposal-metrics"
          rows={2}
          value={metrics}
          onChange={(event) => setMetrics(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="proposal-conditions">Planned conditions (one per line, “key: value”)</label>
        <textarea
          id="proposal-conditions"
          rows={3}
          value={conditions}
          onChange={(event) => setConditions(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="proposal-controls">Controls (one per line)</label>
        <textarea
          id="proposal-controls"
          rows={2}
          value={controls}
          onChange={(event) => setControls(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor="proposal-seeds">Seeds (separated by commas)</label>
        <input
          id="proposal-seeds"
          value={seeds}
          onChange={(event) => setSeeds(event.target.value)}
          aria-invalid={!seedsValid}
        />
      </div>
      <fieldset className="stack-sm">
        <legend>Baselines</legend>
        <ResultPicker
          workspaceId={workspaceId}
          projectId={projectId}
          idPrefix="baseline"
          label="Reported result of the baseline method"
          value={baseline}
          onChange={setBaseline}
        />
        <div className="actions">
          <button
            type="button"
            className="button"
            disabled={!baseline?.subject || baselines.some((row) => row.id === baseline.id)}
            onClick={() => {
              if (baseline?.subject) setBaselines([...baselines, baseline]);
              setBaseline(null);
            }}
          >
            Add the baseline
          </button>
        </div>
        {baselines.length > 0 ? (
          <ul className="plain-list small">
            {baselines.map((row) => (
              <li key={row.id}>
                {resultLabel(row)}{" "}
                <button
                  type="button"
                  className="button button--quiet"
                  onClick={() => setBaselines(baselines.filter((item) => item.id !== row.id))}
                  aria-label={`Remove the baseline ${resultLabel(row)}`}
                >
                  Remove
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted small no-margin">
            A baseline is a method with a reported result; its comparability with the planned
            conditions is worked out when the proposal is saved.
          </p>
        )}
      </fieldset>
      <div className="actions">
        <button
          type="submit"
          className="button"
          disabled={!summary.trim() || !seedsValid || action.isPending}
        >
          Add the proposal
        </button>
      </div>
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </form>
  );
}

export function ReviewForm({
  hypothesis,
  target,
  onReload,
}: {
  hypothesis: HypothesisDetail;
  target: Target;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  const [decision, setDecision] = useState<ReviewDecision>("approved");
  const [rationale, setRationale] = useState("");
  const needsReason = decision !== "approved";

  function submit(event: FormEvent) {
    event.preventDefault();
    action.mutate((api) =>
      unwrap(
        api.POST(
          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}/review",
          {
            params: { path: target },
            body: {
              expected_version: hypothesis.row_version,
              decision,
              rationale: rationale.trim() || null,
            },
          },
        ),
      ),
    );
  }

  return (
    <form className="form card" onSubmit={submit} aria-label="Review the hypothesis">
      <fieldset className="stack-sm">
        <legend>Decision</legend>
        {(Object.keys(REVIEW_DECISION) as ReviewDecision[]).map((option) => (
          <label key={option} className="field--inline">
            <input
              type="radio"
              name="review-decision"
              value={option}
              checked={decision === option}
              onChange={() => setDecision(option)}
            />
            {REVIEW_DECISION[option]}
          </label>
        ))}
      </fieldset>
      <div className="field">
        <label htmlFor="review-rationale">
          Rationale{needsReason ? "" : " (optional when accepting)"}
        </label>
        <textarea
          id="review-rationale"
          rows={3}
          required={needsReason}
          value={rationale}
          onChange={(event) => setRationale(event.target.value)}
        />
      </div>
      <div className="actions">
        <button
          type="submit"
          className="button button--primary"
          disabled={action.isPending || (needsReason && !rationale.trim())}
        >
          Record the review
        </button>
      </div>
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </form>
  );
}
