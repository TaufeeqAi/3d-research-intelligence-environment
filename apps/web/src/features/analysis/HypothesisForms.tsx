import type {
  EvidenceRole,
  HypothesisDetail,
  HypothesisUpdate,
  ProjectResult,
  ProposalRequest,
  ReviewDecision,
} from "@research/api-client";
import { Button, cn, Field, Input, Select, Spinner, Textarea, toast } from "@research/ui";
import { Ban, CircleCheck, Gavel, PencilLine, Plus, Save, Trash2, X } from "lucide-react";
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

/** A form set apart in a card of its own. */
const formCard = "grid gap-4 rounded-xl border border-border bg-surface p-5 shadow-card";
/** A form inside a section that already has a card. */
const formPlain = "grid gap-4";
const formActions = "flex flex-wrap items-center gap-2";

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
    <div className="grid gap-4 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)]">
      <Field id={`${idPrefix}-metric`} label="Metric">
        <Select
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
        </Select>
      </Field>
      <Field id={`${idPrefix}-result`} label={label}>
        <Select
          value={value?.id ?? ""}
          onChange={(event) => onChange(rows.find((row) => row.id === event.target.value) ?? null)}
        >
          <option value="">{rows.length === 0 ? "No reported result" : "Choose a result"}</option>
          {rows.map((row) => (
            <option key={row.id} value={row.id}>
              {resultLabel(row)}
            </option>
          ))}
        </Select>
      </Field>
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
      {
        onSuccess: () => {
          toast.success("Changes saved");
          onDone();
        },
      },
    );
  }

  const searched = hypothesis.coverage_record_id !== null;
  return (
    <form className={formCard} onSubmit={submit} aria-label="Edit the hypothesis">
      <p className="m-0 flex items-center gap-2 text-[0.9375rem] font-semibold text-fg">
        <PencilLine aria-hidden="true" className="size-4 text-accent" />
        Edit the text
      </p>
      <div className="grid gap-4 md:grid-cols-2">
        {TEXT_FIELDS.map((field) => (
          <Field
            key={field}
            id={`edit-${field}`}
            label={TEXT_LABEL[field]}
            className={
              field === "statement" || field === "motivation" ? "md:col-span-2" : undefined
            }
          >
            <Textarea
              rows={field === "statement" || field === "predicted_observation" ? 2 : 3}
              required={field === "statement"}
              value={values[field]}
              onChange={(event) => setValues({ ...values, [field]: event.target.value })}
            />
          </Field>
        ))}
        <Field id="edit-assumptions" label="Assumptions (one per line)" className="md:col-span-2">
          <Textarea
            rows={3}
            value={assumptions}
            onChange={(event) => setAssumptions(event.target.value)}
          />
        </Field>
      </div>
      {searched ? (
        <p className="m-0 text-xs text-warning">
          Changing the statement or the prediction clears the record of what was searched; search
          for counter-evidence again afterwards.
        </p>
      ) : null}
      <div className={formActions}>
        <Button type="submit" variant="primary" disabled={action.isPending}>
          {action.isPending ? <Spinner className="text-current" /> : <Save />}
          Save
        </Button>
        <Button variant="ghost" onClick={onDone}>
          <X />
          Cancel
        </Button>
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
          toast.success("Evidence added");
        },
      },
    );
  }

  return (
    <form className={formPlain} onSubmit={submit} aria-label="Add evidence">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id="evidence-role" label="Role">
          <Select value={role} onChange={(event) => setRole(event.target.value as EvidenceRole)}>
            {(Object.keys(EVIDENCE_ROLE) as EvidenceRole[]).map((option) => (
              <option key={option} value={option}>
                {EVIDENCE_ROLE[option]}
              </option>
            ))}
          </Select>
        </Field>
        <Field id="evidence-kind" label="Evidence">
          <Select
            value={kind}
            onChange={(event) => setKind(event.target.value as "result" | "claim")}
          >
            <option value="result">A reported result</option>
            <option value="claim" disabled={claimItems.length === 0}>
              A claim of this project or its papers
            </option>
          </Select>
        </Field>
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
      <Field id="evidence-note" label="Note (optional)">
        <Input value={note} onChange={(event) => setNote(event.target.value)} />
      </Field>
      <div className={formActions}>
        <Button type="submit" variant="primary" disabled={!chosen || action.isPending}>
          {action.isPending ? <Spinner className="text-current" /> : <Plus />}
          Add the evidence
        </Button>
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
          toast.success("Criterion added");
        },
      },
    );
  }

  return (
    <form className={formPlain} onSubmit={submit} aria-label="Add a falsification criterion">
      <div className="grid gap-4 md:grid-cols-2">
        <Field id="criterion-outcome" label="Observable outcome">
          <Textarea
            rows={2}
            required
            value={outcome}
            onChange={(event) => setOutcome(event.target.value)}
          />
        </Field>
        <Field id="criterion-rule" label="Decision rule that would refute the hypothesis">
          <Textarea
            rows={2}
            required
            value={rule}
            onChange={(event) => setRule(event.target.value)}
          />
        </Field>
      </div>
      {hypothesis.proposals.length > 0 ? (
        <Field id="criterion-proposal" label="Tested by (optional)">
          <Select value={proposal} onChange={(event) => setProposal(event.target.value)}>
            <option value="">No experiment proposal</option>
            {hypothesis.proposals.map((item) => (
              <option key={item.id} value={item.id}>
                {item.design_summary}
              </option>
            ))}
          </Select>
        </Field>
      ) : null}
      <div className={formActions}>
        <Button
          type="submit"
          variant="primary"
          disabled={!outcome.trim() || !rule.trim() || action.isPending}
        >
          {action.isPending ? <Spinner className="text-current" /> : <Plus />}
          Add the criterion
        </Button>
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
          toast.success("Experiment proposal added");
        },
      },
    );
  }

  return (
    <form className={formPlain} onSubmit={submit} aria-label="Propose an experiment">
      <Field id="proposal-summary" label="Design">
        <Textarea
          rows={3}
          required
          value={summary}
          onChange={(event) => setSummary(event.target.value)}
        />
      </Field>
      <div className="grid gap-4 md:grid-cols-2">
        <Field id="proposal-datasets" label="Datasets (one per line; “name: version” allowed)">
          <Textarea
            rows={2}
            value={datasets}
            onChange={(event) => setDatasets(event.target.value)}
          />
        </Field>
        <Field id="proposal-metrics" label="Metrics (one per line, “name: protocol”)">
          <Textarea rows={2} value={metrics} onChange={(event) => setMetrics(event.target.value)} />
        </Field>
        <Field id="proposal-conditions" label="Planned conditions (one per line, “key: value”)">
          <Textarea
            rows={3}
            value={conditions}
            onChange={(event) => setConditions(event.target.value)}
          />
        </Field>
        <Field id="proposal-controls" label="Controls (one per line)">
          <Textarea
            rows={3}
            value={controls}
            onChange={(event) => setControls(event.target.value)}
          />
        </Field>
      </div>
      <Field
        id="proposal-seeds"
        label="Seeds (separated by commas)"
        className="sm:max-w-xs"
        error={seedsValid ? undefined : "Seeds are whole numbers, zero or more."}
      >
        <Input value={seeds} onChange={(event) => setSeeds(event.target.value)} />
      </Field>
      <fieldset className="m-0 grid min-w-0 gap-3 rounded-lg border border-border p-4">
        <legend className="px-1 text-[0.8125rem] font-semibold text-fg">Baselines</legend>
        <ResultPicker
          workspaceId={workspaceId}
          projectId={projectId}
          idPrefix="baseline"
          label="Reported result of the baseline method"
          value={baseline}
          onChange={setBaseline}
        />
        <div className={formActions}>
          <Button
            size="sm"
            disabled={!baseline?.subject || baselines.some((row) => row.id === baseline.id)}
            onClick={() => {
              if (baseline?.subject) setBaselines([...baselines, baseline]);
              setBaseline(null);
            }}
          >
            <Plus />
            Add the baseline
          </Button>
        </div>
        {baselines.length > 0 ? (
          <ul className="m-0 grid list-none gap-2 p-0">
            {baselines.map((row) => (
              <li
                key={row.id}
                className="flex items-start justify-between gap-2 rounded-md bg-surface-2/60 px-3 py-2 text-[0.8125rem]"
              >
                <span className="min-w-0 break-words text-fg">{resultLabel(row)}</span>
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-danger hover:bg-danger-soft hover:text-danger"
                  onClick={() => setBaselines(baselines.filter((item) => item.id !== row.id))}
                  aria-label={`Remove the baseline ${resultLabel(row)}`}
                >
                  <Trash2 />
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="m-0 text-xs text-fg-subtle">
            A baseline is a method with a reported result; its comparability with the planned
            conditions is worked out when the proposal is saved.
          </p>
        )}
      </fieldset>
      <div className={formActions}>
        <Button
          type="submit"
          variant="primary"
          disabled={!summary.trim() || !seedsValid || action.isPending}
        >
          {action.isPending ? <Spinner className="text-current" /> : <Plus />}
          Add the proposal
        </Button>
      </div>
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </form>
  );
}

const DECISION_LOOK: Record<ReviewDecision, { icon: typeof Gavel; colour: string }> = {
  approved: { icon: CircleCheck, colour: "text-success" },
  changes_requested: { icon: PencilLine, colour: "text-warning" },
  rejected: { icon: Ban, colour: "text-danger" },
};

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
    action.mutate(
      (api) =>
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
      { onSuccess: () => toast.success("Review recorded") },
    );
  }

  return (
    <form
      className="grid gap-4 rounded-lg border border-accent/30 bg-accent-soft/20 p-4"
      onSubmit={submit}
      aria-label="Review the hypothesis"
    >
      <fieldset className="m-0 grid min-w-0 gap-2 border-0 p-0">
        <legend className="mb-2 p-0 text-[0.8125rem] font-semibold text-fg">Decision</legend>
        <div className="grid gap-2 sm:grid-cols-3">
          {(Object.keys(REVIEW_DECISION) as ReviewDecision[]).map((option) => {
            const { icon: Icon, colour } = DECISION_LOOK[option];
            const chosen = decision === option;
            return (
              <label
                key={option}
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2.5 text-[0.8125rem] font-medium transition-colors",
                  chosen
                    ? "border-accent bg-surface text-fg shadow-xs ring-1 ring-accent/40"
                    : "border-border bg-surface text-fg-muted hover:border-border-strong hover:text-fg",
                )}
              >
                <input
                  type="radio"
                  name="review-decision"
                  value={option}
                  checked={chosen}
                  onChange={() => setDecision(option)}
                  className="size-4 accent-[var(--accent)]"
                />
                <Icon aria-hidden="true" className={cn("size-4", colour)} />
                {REVIEW_DECISION[option]}
              </label>
            );
          })}
        </div>
      </fieldset>
      <Field
        id="review-rationale"
        label={<>Rationale{needsReason ? "" : " (optional when accepting)"}</>}
        hint={needsReason ? "Say why, so the authors know what to change." : undefined}
      >
        <Textarea
          rows={3}
          required={needsReason}
          value={rationale}
          onChange={(event) => setRationale(event.target.value)}
        />
      </Field>
      <div className={formActions}>
        <Button
          type="submit"
          variant={decision === "rejected" ? "danger" : "primary"}
          disabled={action.isPending || (needsReason && !rationale.trim())}
        >
          {action.isPending ? <Spinner className="text-current" /> : <Gavel />}
          Record the review
        </Button>
      </div>
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </form>
  );
}
