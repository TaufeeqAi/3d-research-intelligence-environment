import type {
  EvidenceRole,
  ExperimentProposal,
  HypothesisDetail,
  HypothesisEvidence,
  ReviewDecision,
} from "@research/api-client";
import {
  Badge,
  Button,
  cn,
  Notice,
  Progress,
  Spinner,
  StatusBadge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  toast,
  type BadgeTone,
} from "@research/ui";
import {
  Archive,
  BookOpen,
  CircleCheck,
  CircleDashed,
  ClipboardCheck,
  FlaskConical,
  Gavel,
  Info,
  ListChecks,
  PencilLine,
  Quote,
  ScanSearch,
  SearchCheck,
  Send,
  Target,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";
import { useState } from "react";
import { useParams } from "react-router";

import { EvidenceLink } from "../../components/EvidenceLink";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, humanize, plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useProject } from "../projects/hooks";
import { ComparabilityCell } from "../projects/ResultsTable";
import {
  reloading,
  type Target as HypothesisTarget,
  useHypothesis,
  useHypothesisAction,
} from "./hooks";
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
import { BackLink, Disclosure, Fact, Facts, Meta, Section } from "./parts";

/** A quiet button for removing one part of a hypothesis; its accessible name says which. */
const removeClass = "text-danger hover:bg-danger-soft hover:text-danger";

function Checklist({ hypothesis }: { hypothesis: HypothesisDetail }) {
  const missing = new Set(hypothesis.missing_for_review.map((item) => item.key));
  const done = REVIEW_REQUIREMENTS.filter((requirement) => !missing.has(requirement.key)).length;
  const total = REVIEW_REQUIREMENTS.length;
  return (
    <Section
      title="Before review"
      icon={ListChecks}
      description={
        done === total
          ? "Everything review asks for is in place."
          : `${done} of ${total} in place; review needs all of them.`
      }
    >
      <Progress
        value={done / total}
        label="Requirements for review in place"
        tone={done === total ? "success" : "warning"}
      />
      <ul className="m-0 mt-4 grid list-none gap-2.5 p-0">
        {REVIEW_REQUIREMENTS.map((requirement) => {
          const met = !missing.has(requirement.key);
          return (
            <li key={requirement.key} className="flex items-start gap-2.5 text-[0.8125rem]">
              {met ? (
                <CircleCheck aria-hidden="true" className="mt-px size-4 shrink-0 text-success" />
              ) : (
                <CircleDashed aria-hidden="true" className="mt-px size-4 shrink-0 text-warning" />
              )}
              <span className={met ? "text-fg" : "font-medium text-fg"}>
                {requirement.label}
                <span className="sr-only">{met ? " (done)" : " (missing)"}</span>
              </span>
            </li>
          );
        })}
      </ul>
    </Section>
  );
}

function Statement({ hypothesis }: { hypothesis: HypothesisDetail }) {
  const term = "text-xs font-medium tracking-wide text-fg-muted uppercase";
  const value = "m-0 mt-1 text-[0.8125rem] leading-relaxed break-words text-fg";
  const notStated = <span className="text-fg-subtle italic">Not stated yet</span>;
  return (
    <Section title="Definition" icon={BookOpen}>
      <dl className="m-0 grid gap-4 md:grid-cols-2">
        {hypothesis.motivation ? (
          <div className="md:col-span-2">
            <dt className={term}>Motivation</dt>
            <dd className={value}>{hypothesis.motivation}</dd>
          </div>
        ) : null}
        <div className="rounded-lg border border-border bg-surface-2/40 p-3">
          <dt className={term}>Null hypothesis</dt>
          <dd className={value}>
            {hypothesis.null_hypothesis ??
              (hypothesis.null_not_applicable_reason ? (
                <>None applies: {hypothesis.null_not_applicable_reason}</>
              ) : (
                notStated
              ))}
          </dd>
        </div>
        <div className="rounded-lg border border-border bg-surface-2/40 p-3">
          <dt className={term}>Predicted observation</dt>
          <dd className={value}>{hypothesis.predicted_observation ?? notStated}</dd>
        </div>
        <div className="md:col-span-2">
          <dt className={term}>Assumptions</dt>
          <dd className={value}>
            {hypothesis.assumptions.length > 0 ? (
              <ul className="m-0 grid list-disc gap-1 pl-5">
                {hypothesis.assumptions.map((assumption) => (
                  <li key={assumption}>{assumption}</li>
                ))}
              </ul>
            ) : (
              <span className="text-fg-subtle italic">None stated</span>
            )}
          </dd>
        </div>
      </dl>
    </Section>
  );
}

/** What was searched before the hypothesis was proposed, and what that does not cover. */
function Coverage({ hypothesis }: { hypothesis: HypothesisDetail }) {
  const coverage = hypothesis.coverage;
  return (
    <Section title="What was searched" icon={ScanSearch} tone="notice">
      {coverage ? (
        <div className="grid gap-4">
          <Facts stacked>
            <Fact label="Papers considered">{coverage.papers_considered}</Fact>
            <Fact label="Searches">
              {coverage.queries.length > 0
                ? coverage.queries.map((query) => `“${query}”`).join(", ")
                : "none recorded"}
              {coverage.retrieval_modes.length > 0
                ? ` (${coverage.retrieval_modes.join(", ")})`
                : ""}
            </Fact>
            <Fact label="Other literature">
              {coverage.external_sources.length === 0
                ? "None: no source outside this project was searched."
                : plural(coverage.external_sources.length, "external source")}
            </Fact>
            <Fact label="Counter-evidence searched">
              {formatDate(hypothesis.counterevidence_searched_at)}
            </Fact>
            <Fact label="Corpus snapshot">
              <code className="font-mono text-xs break-all text-fg-muted">
                {coverage.corpus_snapshot_id}
              </code>
            </Fact>
          </Facts>
          <p className="m-0 flex items-start gap-2 rounded-lg border border-warning/30 bg-warning-soft/50 px-3 py-2 text-xs leading-relaxed text-fg-muted">
            <TriangleAlert aria-hidden="true" className="mt-px size-4 shrink-0 text-warning" />
            <span>{coverage.limitations}</span>
          </p>
        </div>
      ) : (
        <p className="m-0 text-[0.8125rem] text-fg-muted">
          Nothing has been searched for this hypothesis yet. Search for counter-evidence to record
          what was searched and what was found.
        </p>
      )}
    </Section>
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
    <li
      className={cn(
        "grid gap-2 rounded-lg border p-3",
        counter ? "border-warning/35 bg-warning-soft/25" : "border-border bg-surface",
      )}
    >
      <div className="flex flex-wrap items-start gap-2">
        {counter ? (
          <Badge tone="warning">
            <TriangleAlert aria-hidden="true" />
            Counter-evidence
          </Badge>
        ) : null}
        <p className="m-0 min-w-0 flex-1 text-[0.8125rem] font-medium break-words text-fg">
          {item.label ??
            (item.result_id ? "A reported result" : item.claim_id ? "A claim" : "A passage")}
        </p>
      </div>
      {item.note ? <p className="m-0 text-xs break-words text-fg-muted">{item.note}</p> : null}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Meta className="min-w-0 break-words">
          {item.paper_title ?? ""}
          {item.version_label ? `, ${item.version_label}` : ""}
          {item.page_start ? `, page ${item.page_start}` : ""}
        </Meta>
        <span className="flex items-center gap-2">
          {item.evidence_span_id ? (
            <EvidenceLink workspaceId={workspaceId} spanId={item.evidence_span_id} />
          ) : null}
          {canRemove ? (
            <Button
              variant="ghost"
              size="sm"
              className={removeClass}
              onClick={onRemove}
              aria-label={`Remove the evidence ${item.label ?? item.id}`}
            >
              <Trash2 />
              Remove
            </Button>
          ) : null}
        </span>
      </div>
    </li>
  );
}

const ROLES: { role: EvidenceRole; icon: LucideIcon; colour: string }[] = [
  { role: "support", icon: ThumbsUp, colour: "text-success" },
  { role: "refute", icon: ThumbsDown, colour: "text-danger" },
  { role: "context", icon: Info, colour: "text-info" },
];

function Evidence({
  workspaceId,
  hypothesis,
  target,
  editable,
  onReload,
}: {
  workspaceId: string;
  hypothesis: HypothesisDetail;
  target: HypothesisTarget;
  editable: boolean;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  const counter = hypothesis.evidence.filter(isCounterEvidence).length;
  function remove(linkId: string) {
    action.mutate(
      (api) =>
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
      { onSuccess: () => toast.success("Evidence removed") },
    );
  }
  return (
    <Section
      title="Evidence"
      icon={Quote}
      description="Results and claims that support it, refute it or set its context, each with its source."
    >
      <div className="grid gap-5">
        {hypothesis.counterevidence_searched_at ? (
          <p
            className={cn(
              "m-0 flex items-start gap-2 rounded-lg px-3 py-2 text-xs",
              counter > 0 ? "bg-warning-soft/60 text-fg" : "bg-surface-2 text-fg-muted",
            )}
          >
            {counter > 0 ? (
              <TriangleAlert aria-hidden="true" className="mt-px size-4 shrink-0 text-warning" />
            ) : (
              <CircleCheck aria-hidden="true" className="mt-px size-4 shrink-0 text-success" />
            )}
            {counter > 0
              ? `${plural(counter, "passage")} found by the counter-evidence search may contradict or qualify it.`
              : "The counter-evidence search found none in the searched scope."}
          </p>
        ) : null}
        <ActionError error={action.error} onReload={reloading(action, onReload)} />
        {ROLES.map(({ role, icon: Icon, colour }) => {
          const items = hypothesis.evidence.filter((item) => item.evidence_role === role);
          return (
            <section key={role} aria-label={EVIDENCE_ROLE[role]} className="grid gap-2.5">
              <h4 className="m-0 flex items-center gap-2 text-[0.8125rem] font-semibold text-fg">
                <Icon aria-hidden="true" className={cn("size-4", colour)} />
                {EVIDENCE_ROLE[role]} ({items.length})
              </h4>
              {items.length === 0 ? (
                <p className="m-0 text-xs text-fg-subtle">None.</p>
              ) : (
                <ul className="m-0 grid list-none gap-2.5 p-0">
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
          <Disclosure summary="Add evidence">
            <EvidenceForm
              workspaceId={workspaceId}
              hypothesis={hypothesis}
              target={target}
              onReload={onReload}
            />
          </Disclosure>
        ) : null}
      </div>
    </Section>
  );
}

function Criteria({
  hypothesis,
  target,
  editable,
  onReload,
}: {
  hypothesis: HypothesisDetail;
  target: HypothesisTarget;
  editable: boolean;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  const proposals = new Map(hypothesis.proposals.map((item) => [item.id, item]));
  return (
    <Section
      title="What would refute it"
      icon={Target}
      description="Falsification criteria: an observable outcome and the rule that would refute the hypothesis."
    >
      <div className="grid gap-4">
        <ActionError error={action.error} onReload={reloading(action, onReload)} />
        {hypothesis.criteria.length === 0 ? (
          <p className="m-0 text-[0.8125rem] text-fg-muted">No falsification criterion yet.</p>
        ) : (
          <ol className="m-0 grid list-none gap-3 p-0">
            {hypothesis.criteria.map((criterion) => (
              <li key={criterion.id} className="grid gap-2 rounded-lg border border-border p-3">
                <div className="flex items-start gap-3">
                  <dl className="m-0 grid min-w-0 flex-1 grid-cols-[3.25rem_minmax(0,1fr)] items-baseline gap-x-2 gap-y-2">
                    <dt>
                      <Badge tone="info">If</Badge>
                    </dt>
                    <dd className="m-0 text-[0.8125rem] break-words text-fg">
                      {criterion.observable_outcome}
                    </dd>
                    <dt>
                      <Badge tone="danger">Then</Badge>
                    </dt>
                    <dd className="m-0 text-[0.8125rem] break-words text-fg">
                      {criterion.decision_rule}
                    </dd>
                  </dl>
                  {editable ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      className={removeClass}
                      onClick={() =>
                        action.mutate(
                          (api) =>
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
                          { onSuccess: () => toast.success("Criterion removed") },
                        )
                      }
                      aria-label={`Remove the criterion: ${criterion.observable_outcome}`}
                    >
                      <Trash2 />
                      Remove
                    </Button>
                  ) : null}
                </div>
                {criterion.experiment_proposal_id ? (
                  <p className="m-0 flex items-center gap-1.5 text-xs text-fg-muted">
                    <FlaskConical aria-hidden="true" className="size-3.5 shrink-0" />
                    Tested by:{" "}
                    {proposals.get(criterion.experiment_proposal_id)?.design_summary ??
                      "an experiment proposal"}
                  </p>
                ) : null}
              </li>
            ))}
          </ol>
        )}
        {editable ? (
          <Disclosure summary="Add a falsification criterion">
            <CriterionForm hypothesis={hypothesis} target={target} onReload={onReload} />
          </Disclosure>
        ) : null}
      </div>
    </Section>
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
  target: HypothesisTarget;
  editable: boolean;
  onReload: () => void;
}) {
  const action = useHypothesisAction(target);
  const none = (text: string) => <span className="text-fg-subtle italic">{text}</span>;
  return (
    <li className="rounded-lg border border-border bg-surface">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-4 py-3">
        <p className="m-0 min-w-0 flex-1 text-[0.875rem] font-semibold break-words text-fg">
          {proposal.design_summary}
        </p>
        {editable ? (
          <Button
            variant="danger-outline"
            size="sm"
            disabled={action.isPending}
            onClick={() =>
              action.mutate(
                (api) =>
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
                { onSuccess: () => toast.success("Proposal removed") },
              )
            }
            aria-label={`Remove the proposal: ${proposal.design_summary}`}
          >
            <Trash2 />
            Remove the proposal
          </Button>
        ) : null}
      </div>
      <div className="grid gap-4 px-4 py-3">
        <Facts>
          <Fact label="Datasets">{namedItems(proposal.datasets) || none("None named")}</Fact>
          <Fact label="Metrics and protocols">
            {namedItems(proposal.metrics) || none("None named")}
          </Fact>
          <Fact label="Planned conditions">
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
          </Fact>
          <Fact label="Controls">{proposal.controls.join("; ") || none("None")}</Fact>
          <Fact label="Seeds">{proposal.seeds.join(", ") || none("None")}</Fact>
        </Facts>
        <div className="grid gap-2">
          <h4 className="m-0 text-xs font-semibold tracking-wide text-fg-muted uppercase">
            Baselines
          </h4>
          {proposal.baselines.length === 0 ? (
            <p className="m-0 text-xs text-fg-subtle">No baseline.</p>
          ) : (
            <Table frameClassName="rounded-lg border border-border">
              <caption className="sr-only">
                Baselines and whether their reported result is comparable with the planned
                conditions
              </caption>
              <TableHeader>
                <tr>
                  <TableHead scope="col">Method</TableHead>
                  <TableHead scope="col">Reported result</TableHead>
                  <TableHead scope="col">Comparability with the plan</TableHead>
                </tr>
              </TableHeader>
              <TableBody>
                {proposal.baselines.map((baseline) => (
                  <TableRow key={baseline.id}>
                    <TableHead
                      scope="row"
                      className="h-auto py-2.5 align-top text-[0.8125rem] font-medium whitespace-normal text-fg"
                    >
                      {baseline.entity_name ?? "A method"}
                    </TableHead>
                    <TableCell className="align-top break-words">
                      {baseline.result_label ?? <span className="text-fg-subtle">none</span>}
                    </TableCell>
                    <TableCell className="align-top">
                      {baseline.comparison ? (
                        <ComparabilityCell comparability={baseline.comparison} />
                      ) : (
                        <span className="text-xs text-fg-subtle">
                          No reported result to compare
                        </span>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </div>
        <ActionError error={action.error} onReload={reloading(action, onReload)} />
      </div>
    </li>
  );
}

type Move = "counterevidence-search" | "propose" | "submit" | "archive";

const MOVED: Record<Move, string> = {
  "counterevidence-search": "Counter-evidence search finished",
  propose: "Hypothesis proposed",
  submit: "Sent to a reviewer",
  archive: "Hypothesis archived",
};

function Actions({
  workspaceId,
  hypothesis,
  target,
  onEdit,
  onReload,
}: {
  workspaceId: string;
  hypothesis: HypothesisDetail;
  target: HypothesisTarget;
  onEdit: () => void;
  onReload: () => void;
}) {
  const can = useCan(workspaceId);
  const action = useHypothesisAction(target);
  const [last, setLast] = useState<Move | null>(null);
  const status = hypothesis.status;
  const editable = status === "draft" || status === "proposed";
  const canWrite = can("write_claims");
  const ready = hypothesis.missing_for_review.length === 0;

  function move(step: Move) {
    const body = { expected_version: hypothesis.row_version };
    setLast(step);
    action.mutate(
      (api) => {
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
      },
      { onSuccess: () => toast.success(MOVED[step]) },
    );
  }

  const busy = action.isPending;
  const icon = (step: Move, Icon: LucideIcon, onAccent = false) =>
    busy && last === step ? (
      <Spinner className={onAccent ? "text-current" : undefined} />
    ) : (
      <Icon />
    );
  const buttons = [
    canWrite && editable ? (
      <Button key="edit" onClick={onEdit}>
        <PencilLine />
        Edit the text
      </Button>
    ) : null,
    canWrite && editable ? (
      <Button key="search" disabled={busy} onClick={() => move("counterevidence-search")}>
        {icon("counterevidence-search", SearchCheck)}
        {hypothesis.counterevidence_searched_at
          ? "Search for counter-evidence again"
          : "Search for counter-evidence"}
      </Button>
    ) : null,
    canWrite && status === "draft" ? (
      <Button key="propose" variant="primary" disabled={busy} onClick={() => move("propose")}>
        {icon("propose", Send, true)}
        Propose
      </Button>
    ) : null,
    canWrite && status === "proposed" ? (
      <Button
        key="submit"
        variant="primary"
        disabled={busy || !ready}
        aria-describedby={ready ? undefined : "submit-blocked"}
        onClick={() => move("submit")}
      >
        {icon("submit", ClipboardCheck, true)}
        Submit for review
      </Button>
    ) : null,
    can("manage_projects") && status !== "archived" && status !== "under_review" ? (
      <Button
        key="archive"
        variant="danger-outline"
        className="sm:ml-auto"
        disabled={busy}
        onClick={() => move("archive")}
      >
        {icon("archive", Archive)}
        Archive
      </Button>
    ) : null,
  ].filter(Boolean);
  if (buttons.length === 0) return null;
  return (
    <div className="grid gap-3 rounded-xl border border-border bg-surface px-4 py-3 shadow-card">
      <div className="flex flex-wrap items-center gap-2">{buttons}</div>
      {canWrite && status === "proposed" && !ready ? (
        <p id="submit-blocked" className="m-0 flex items-center gap-1.5 text-xs text-fg-muted">
          <Info aria-hidden="true" className="size-3.5 shrink-0 text-warning" />
          Submitting needs everything under Before review.
        </p>
      ) : null}
      <ActionError error={action.error} onReload={reloading(action, onReload)} />
    </div>
  );
}

const OUTCOME_TONE: Record<ReviewDecision, BadgeTone> = {
  approved: "success",
  changes_requested: "warning",
  rejected: "danger",
};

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
  const target: HypothesisTarget = {
    workspace_id: workspaceId,
    project_id: project.id,
    hypothesis_id: hypothesisId,
  };
  const reload = () => void hypothesis.refetch();

  return (
    <section aria-labelledby="hypothesis-heading" className="grid gap-6">
      <BackLink to={paths.hypotheses(workspaceId, project.id)}>All hypotheses</BackLink>
      <QueryState query={hypothesis} what="hypothesis">
        {(data) => {
          const status = HYPOTHESIS_STATUS[data.status];
          const editable =
            can("write_claims") && (data.status === "draft" || data.status === "proposed");
          const basis = typeof data.basis["kind"] === "string" ? String(data.basis["kind"]) : null;
          return (
            <div className="grid gap-6">
              <div className="grid gap-2">
                <h2
                  id="hypothesis-heading"
                  className="m-0 max-w-[90ch] text-xl leading-snug font-semibold tracking-tight break-words text-fg"
                >
                  {data.statement}
                </h2>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                  <OriginTag hypothesis={data} />
                  <Meta>
                    {formatDate(data.created_at)}
                    {data.updated_at ? ` · changed ${formatDate(data.updated_at)}` : ""}
                  </Meta>
                </div>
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
              <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_22rem]">
                <aside className="grid min-w-0 gap-6 xl:col-start-2 xl:row-start-1">
                  <Checklist hypothesis={data} />
                  <Coverage hypothesis={data} />
                </aside>
                <div className="grid min-w-0 gap-6 xl:col-start-1 xl:row-start-1">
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
                  <Criteria
                    hypothesis={data}
                    target={target}
                    editable={editable}
                    onReload={reload}
                  />
                  <Evidence
                    workspaceId={workspaceId}
                    hypothesis={data}
                    target={target}
                    editable={editable}
                    onReload={reload}
                  />
                  <Section
                    title="Experiments that would test it"
                    icon={FlaskConical}
                    description="Designs with datasets, metrics, planned conditions and baselines whose comparability is worked out."
                  >
                    <div className="grid gap-4">
                      {data.proposals.length === 0 ? (
                        <p className="m-0 text-[0.8125rem] text-fg-muted">
                          No experiment proposal yet.
                        </p>
                      ) : (
                        <ul className="m-0 grid list-none gap-4 p-0">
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
                        <Disclosure summary="Propose an experiment" icon={FlaskConical}>
                          <ProposalForm
                            workspaceId={workspaceId}
                            hypothesis={data}
                            target={target}
                            onReload={reload}
                          />
                        </Disclosure>
                      ) : null}
                    </div>
                  </Section>
                  <Section
                    title="Review"
                    icon={Gavel}
                    description="Only a reviewer accepts a hypothesis; every review is kept."
                  >
                    <div className="grid gap-4">
                      {data.reviews.length === 0 ? (
                        <p className="m-0 text-[0.8125rem] text-fg-muted">Not reviewed yet.</p>
                      ) : (
                        <ol className="m-0 grid list-none gap-3 p-0">
                          {data.reviews.map((review) => (
                            <li
                              key={review.id}
                              className="grid gap-1.5 rounded-lg border border-border p-3"
                            >
                              <div className="flex flex-wrap items-center gap-2">
                                <Badge tone={OUTCOME_TONE[review.decision]}>
                                  {REVIEW_OUTCOME[review.decision]}
                                </Badge>
                                <Meta>{formatDate(review.created_at)}</Meta>
                              </div>
                              {review.rationale ? (
                                <p className="m-0 text-[0.8125rem] break-words text-fg">
                                  {review.rationale}
                                </p>
                              ) : null}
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
                    </div>
                  </Section>
                </div>
              </div>
            </div>
          );
        }}
      </QueryState>
    </section>
  );
}
