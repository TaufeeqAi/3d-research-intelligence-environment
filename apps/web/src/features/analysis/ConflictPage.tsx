import type {
  ConditionRow,
  ConflictAssessmentDetail,
  ConflictEvidence,
  ConflictType,
} from "@research/api-client";
import {
  Badge,
  Button,
  cn,
  Field,
  Notice,
  Select,
  Spinner,
  StatusBadge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Textarea,
  toast,
  type BadgeTone,
} from "@research/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Ban,
  Bot,
  CircleCheck,
  CircleHelp,
  CircleX,
  FileText,
  Gavel,
  History as HistoryIcon,
  Lightbulb,
  ListChecks,
  PencilLine,
  Play,
  Quote,
  RefreshCw,
  Scale,
  UserCheck,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { EvidenceLink } from "../../components/EvidenceLink";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatDate, humanize, plural } from "../../lib/format";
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
import { BackLink, Fact, Facts, Meta, Passage, Section } from "./parts";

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
    <section
      aria-label={`Side ${letter}`}
      className="flex min-w-0 flex-col rounded-xl border border-border bg-surface shadow-card"
    >
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-5 py-3">
        <span
          aria-hidden="true"
          className="inline-flex size-6 items-center justify-center rounded-md bg-accent text-xs font-semibold text-accent-fg"
        >
          {letter}
        </span>
        <span className="text-xs font-medium tracking-wide text-fg-muted uppercase">
          Side {letter} · {humanize(side.type)}
        </span>
      </div>
      <div className="grid gap-3 px-5 py-4">
        <p className="m-0 text-[0.9375rem] leading-snug font-semibold break-words text-fg">
          {side.label}
        </p>
        {side.paperId && side.paperTitle ? (
          <p className="m-0 flex items-start gap-1.5 text-[0.8125rem]">
            <FileText aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
            <span className="min-w-0 break-words">
              <Link
                to={paths.paper(workspaceId, side.paperId, {
                  version: side.paperVersionId ?? undefined,
                })}
              >
                {side.paperTitle}
              </Link>
              {side.versionLabel ? (
                <span className="text-fg-subtle"> · {side.versionLabel}</span>
              ) : null}
            </span>
          </p>
        ) : (
          <p className="m-0 flex items-center gap-1.5 text-[0.8125rem] text-fg-muted">
            <UserRound aria-hidden="true" className="size-4 text-fg-subtle" />
            Asserted in this project
          </p>
        )}
        {side.details.length > 0 ? (
          <Facts className="border-t border-border pt-3">
            {side.details.map((detail) => (
              <Fact key={detail.label} label={detail.label}>
                {detail.value}
              </Fact>
            ))}
          </Facts>
        ) : null}
      </div>
    </section>
  );
}

type Comparison = "matching" | "differing" | "unknown";

const COMPARISON: Record<
  Comparison,
  { label: string; group: string; tone: BadgeTone; icon: LucideIcon; row?: string }
> = {
  differing: {
    label: "Differ",
    group: "Conditions that differ",
    tone: "danger",
    icon: CircleX,
    row: "bg-danger-soft/40",
  },
  unknown: {
    label: "Unknown on a side",
    group: "Conditions one side does not report",
    tone: "warning",
    icon: CircleHelp,
    row: "bg-warning-soft/30",
  },
  matching: {
    label: "Match",
    group: "Conditions that match",
    tone: "success",
    icon: CircleCheck,
  },
};

const COMPARISON_ORDER: Comparison[] = ["differing", "unknown", "matching"];

function ConditionTable({ assessment }: { assessment: ConflictAssessmentDetail }) {
  const groups: Record<Comparison, ConditionRow[]> = {
    differing: assessment.differing_conditions,
    unknown: assessment.unknown_conditions,
    matching: assessment.matching_conditions,
  };
  const total = COMPARISON_ORDER.reduce((sum, key) => sum + groups[key].length, 0);
  if (total === 0) {
    return (
      <p className="m-0 px-5 py-4 text-[0.8125rem] text-fg-muted">
        Neither side records a condition the rules compare.
      </p>
    );
  }
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-5 py-3">
        {COMPARISON_ORDER.map((key) => {
          const { icon: Icon, tone, group } = COMPARISON[key];
          return (
            <Badge key={key} tone={groups[key].length > 0 ? tone : "outline"}>
              <Icon aria-hidden="true" />
              {group}: {groups[key].length}
            </Badge>
          );
        })}
      </div>
      <Table>
        <caption className="sr-only">
          Conditions of the two sides: which match, which differ and which one side does not report
        </caption>
        <TableHeader>
          <tr>
            <TableHead scope="col">Condition</TableHead>
            <TableHead scope="col">Side A</TableHead>
            <TableHead scope="col">Side B</TableHead>
            <TableHead scope="col">Comparison</TableHead>
          </tr>
        </TableHeader>
        {COMPARISON_ORDER.filter((key) => groups[key].length > 0).map((key) => {
          const { label, group, tone, icon: Icon, row: rowClass } = COMPARISON[key];
          return (
            <TableBody key={key}>
              <tr className="border-b border-border bg-surface-2/60">
                <th
                  scope="rowgroup"
                  colSpan={4}
                  className="px-5 py-1.5 text-left text-xs font-semibold text-fg-muted"
                >
                  {group} ({groups[key].length})
                </th>
              </tr>
              {groups[key].map((row) => (
                <TableRow key={`${key}-${row.key}`} className={rowClass}>
                  <TableHead
                    scope="row"
                    className="h-auto py-2.5 align-top text-[0.8125rem] font-medium whitespace-normal text-fg capitalize"
                  >
                    {humanize(row.key)}
                    {row.key_condition ? (
                      <Badge tone="accent" className="ml-2 normal-case">
                        key
                      </Badge>
                    ) : null}
                  </TableHead>
                  <TableCell className="align-top break-words">
                    {conditionValueText(row.a)}
                  </TableCell>
                  <TableCell className="align-top break-words">
                    {conditionValueText(row.b)}
                  </TableCell>
                  <TableCell className="align-top">
                    <Badge tone={tone}>
                      <Icon aria-hidden="true" />
                      {label}
                    </Badge>
                    {row.inferred_difference ? (
                      <div className="mt-1 text-xs text-fg-subtle">
                        Inferred values differ; inferred values never decide.
                      </div>
                    ) : null}
                    {row.confirmed === false ? (
                      <div className="mt-1 text-xs text-fg-subtle">
                        Not confirmed by a reviewer.
                      </div>
                    ) : null}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          );
        })}
      </Table>
    </>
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
    <section aria-label={`Evidence of side ${letter}`} className="min-w-0">
      <h4 className="m-0 mb-3 flex items-center gap-2 text-xs font-semibold tracking-wide text-fg-muted uppercase">
        <span
          aria-hidden="true"
          className="inline-flex size-5 items-center justify-center rounded bg-surface-3 text-[0.6875rem] text-fg"
        >
          {letter}
        </span>
        Side {letter}
      </h4>
      {items.length === 0 ? (
        <p className="m-0 text-[0.8125rem] text-fg-muted">No evidence span is linked.</p>
      ) : (
        <ul className="m-0 grid list-none gap-3 p-0">
          {items.map((item) => (
            <li key={item.id} className="grid gap-2 rounded-lg border border-border p-3">
              <Passage>{item.exact_text ?? "Passage not available"}</Passage>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Meta className="min-w-0 break-words">
                  {item.evidence_role === "support" ? "States this side" : "States a condition"}
                  {item.paper_title ? ` · ${item.paper_title}` : ""}
                  {item.version_label ? `, ${item.version_label}` : ""}
                  {item.page_start ? `, page ${item.page_start}` : ""}
                </Meta>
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
    <Section
      title="History"
      icon={HistoryIcon}
      description="Every revision is kept; a revised decision opens a new one."
    >
      <QueryState query={history} what="history">
        {({ items }) => (
          <ol className="relative m-0 grid list-none gap-5 border-l border-border p-0 pl-6">
            {items.map((revision) => {
              const status = CONFLICT_STATUS[revision.status];
              const current = revision.id === assessment.id;
              return (
                <li
                  key={revision.id}
                  className="relative min-w-0"
                  aria-current={current ? "true" : undefined}
                >
                  <span
                    aria-hidden="true"
                    className={cn(
                      "absolute top-1 -left-[1.9rem] size-3 rounded-full border-2 border-surface",
                      current ? "bg-accent" : "bg-border-strong",
                    )}
                  />
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                    {revision.conflict_type ? (
                      <span className="text-[0.8125rem] font-medium text-fg">
                        {CONFLICT_TYPE[revision.conflict_type]}
                      </span>
                    ) : null}
                    {revision.is_current ? <Badge tone="accent">current</Badge> : null}
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
                    <Meta>
                      opened {formatDate(revision.created_at)}
                      {revision.decided_at ? ` · decided ${formatDate(revision.decided_at)}` : ""}
                    </Meta>
                    {current ? (
                      <strong className="text-xs font-semibold text-fg">This revision</strong>
                    ) : (
                      <Link
                        to={paths.conflict(workspaceId, projectId, revision.id)}
                        className="text-xs font-medium"
                      >
                        Open this revision
                      </Link>
                    )}
                  </div>
                  {revision.decision ? (
                    <p className="m-0 mt-2 text-[0.8125rem] break-words text-fg">
                      {revision.decision}
                    </p>
                  ) : null}
                  {revision.decision_rationale ? (
                    <p className="m-0 mt-1 text-xs break-words text-fg-muted">
                      {revision.decision_rationale}
                    </p>
                  ) : null}
                </li>
              );
            })}
          </ol>
        )}
      </QueryState>
    </Section>
  );
}

type Action = "refresh" | "revise" | "start-review" | "assess" | "dismiss";

const DONE: Record<Action, string> = {
  refresh: "Analysed again with current data",
  revise: "A new revision is open for review",
  "start-review": "Review started",
  assess: "Decision recorded",
  dismiss: "Candidate dismissed",
};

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
    onSuccess: (detail, action) => {
      void queryClient.invalidateQueries({ queryKey: keys.conflicts(workspaceId, projectId) });
      queryClient.setQueryData(keys.conflict(workspaceId, projectId, detail.id), detail);
      toast.success(DONE[action]);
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
      toast.success("Hypothesis drafted", { description: "A person checks it before review." });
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
  const pending = (action: Action) => busy && act.variables === action;
  if (!assessment.is_current) {
    return (
      <Notice tone="info" title="A later revision replaced this assessment">
        It is kept unchanged as part of the history below.
      </Notice>
    );
  }
  if (!canWrite && !canReview) return null;
  const assessing = canReview && assessment.status === "under_review";
  const dismissing = canReview && !final;
  return (
    <Section
      title="Decide"
      icon={Gavel}
      description={
        final
          ? "The decision is recorded. Revising it opens a new revision and keeps this one."
          : "A reviewer decides the type and writes the conclusion; the rules only propose."
      }
    >
      <div className="grid gap-4">
        <ActionError error={act.error} onReload={reloading(act, onReload)} />
        <div className="flex flex-wrap items-center gap-2">
          {canReview && assessment.status === "candidate" ? (
            <Button variant="primary" disabled={busy} onClick={() => act.mutate("start-review")}>
              {pending("start-review") ? <Spinner className="text-current" /> : <Play />}
              Start review
            </Button>
          ) : null}
          {canWrite && !final ? (
            <Button disabled={busy} onClick={() => act.mutate("refresh")}>
              {pending("refresh") ? <Spinner /> : <RefreshCw />}
              Analyse again with current data
            </Button>
          ) : null}
          {canWrite && final ? (
            <Button disabled={busy} onClick={() => act.mutate("revise")}>
              {pending("revise") ? <Spinner /> : <PencilLine />}
              Revise this decision
            </Button>
          ) : null}
          {canWrite ? (
            <Button variant="soft" disabled={draft.isPending} onClick={() => draft.mutate()}>
              {draft.isPending ? <Spinner className="text-current" /> : <Lightbulb />}
              Draft a hypothesis that explains it
            </Button>
          ) : null}
        </div>
        <ActionError error={draft.error} />
        {assessing || dismissing ? (
          <div className={cn("grid gap-4", assessing && dismissing && "lg:grid-cols-[3fr_2fr]")}>
            {assessing ? (
              <form
                className="grid content-start gap-4 rounded-lg border border-border bg-surface-2/40 p-4"
                onSubmit={submit("assess")}
                aria-label="Assess the conflict"
              >
                <p className="m-0 flex items-center gap-2 text-[0.8125rem] font-semibold text-fg">
                  <Scale aria-hidden="true" className="size-4 text-accent" />
                  Record a decision
                </p>
                <Field id="assess-type" label="Conflict type">
                  <Select
                    value={type}
                    onChange={(event) => setType(event.target.value as ConflictType)}
                  >
                    {CONFLICT_TYPES.map((option) => (
                      <option key={option} value={option}>
                        {CONFLICT_TYPE[option]}
                        {option === assessment.proposed_type ? " (proposed by the rules)" : ""}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field id="assess-decision" label="Conclusion">
                  <Textarea
                    rows={3}
                    required
                    value={decision}
                    onChange={(event) => setDecision(event.target.value)}
                  />
                </Field>
                <Field id="assess-rationale" label="Rationale (optional)">
                  <Textarea
                    rows={3}
                    value={rationale}
                    onChange={(event) => setRationale(event.target.value)}
                  />
                </Field>
                <div className="flex flex-wrap items-center gap-2">
                  <Button type="submit" variant="primary" disabled={busy || !decision.trim()}>
                    {pending("assess") ? <Spinner className="text-current" /> : <Gavel />}
                    Record the decision
                  </Button>
                </div>
              </form>
            ) : null}
            {dismissing ? (
              <form
                className="grid content-start gap-4 rounded-lg border border-danger/25 bg-danger-soft/30 p-4"
                onSubmit={submit("dismiss")}
                aria-label="Dismiss the candidate"
              >
                <p className="m-0 flex items-center gap-2 text-[0.8125rem] font-semibold text-fg">
                  <Ban aria-hidden="true" className="size-4 text-danger" />
                  Not worth a decision?
                </p>
                <Field id="dismiss-rationale" label="Why it is not worth assessing">
                  <Textarea
                    rows={2}
                    required
                    value={dismissal}
                    onChange={(event) => setDismissal(event.target.value)}
                  />
                </Field>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="submit"
                    variant="danger-outline"
                    disabled={busy || !dismissal.trim()}
                  >
                    {pending("dismiss") ? <Spinner className="text-current" /> : <Ban />}
                    Dismiss
                  </Button>
                </div>
              </form>
            ) : null}
          </div>
        ) : null}
      </div>
    </Section>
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
    <section aria-labelledby="conflict-heading" className="grid gap-6">
      <BackLink to={paths.conflicts(workspaceId, project.id)}>All conflicts</BackLink>
      <QueryState query={conflict} what="conflict assessment">
        {(assessment) => {
          const a = sideSummary(assessment, "a");
          const b = sideSummary(assessment, "b");
          const status = CONFLICT_STATUS[assessment.status];
          const evidenceA = assessment.evidence.filter((item) => item.side === "a");
          const evidenceB = assessment.evidence.filter((item) => item.side === "b");
          const rules =
            typeof assessment.analysis["rules"] === "string"
              ? String(assessment.analysis["rules"])
              : null;
          const OriginIcon = assessment.origin === "system_detected" ? Bot : UserRound;
          return (
            <div className="grid gap-6">
              <div className="grid gap-2">
                <h2
                  id="conflict-heading"
                  className="m-0 line-clamp-3 text-lg leading-snug font-semibold tracking-tight break-words text-fg"
                >
                  {a.label} <span className="font-normal text-fg-subtle">versus</span> {b.label}
                </h2>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                  <Badge tone="outline">
                    <OriginIcon aria-hidden="true" />
                    {CONFLICT_ORIGIN[assessment.origin]}
                  </Badge>
                  <Meta>
                    opened {formatDate(assessment.created_at)}
                    {assessment.revisions > 1 ? ` · revision ${assessment.revisions}` : ""}
                  </Meta>
                </div>
              </div>
              <dl aria-label="Conflict type" className="m-0 grid gap-4 sm:grid-cols-2">
                <div className="flex items-start gap-3 rounded-xl border border-border bg-surface px-4 py-3 shadow-card">
                  <Bot aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-fg-subtle" />
                  <div className="min-w-0">
                    <dt className="text-xs font-medium text-fg-muted">Proposed by the rules</dt>
                    <dd className="m-0 mt-0.5 text-[0.9375rem] font-semibold break-words text-fg">
                      {assessment.proposed_type
                        ? CONFLICT_TYPE[assessment.proposed_type]
                        : "No proposal"}
                      {rules ? (
                        <span className="text-xs font-normal text-fg-subtle"> ({rules})</span>
                      ) : null}
                    </dd>
                  </div>
                </div>
                <div
                  className={cn(
                    "flex items-start gap-3 rounded-xl border px-4 py-3 shadow-card",
                    assessment.conflict_type
                      ? "border-success/30 bg-success-soft/50"
                      : "border-dashed border-border-strong bg-surface",
                  )}
                >
                  <UserCheck
                    aria-hidden="true"
                    className={cn(
                      "mt-0.5 size-5 shrink-0",
                      assessment.conflict_type ? "text-success" : "text-fg-subtle",
                    )}
                  />
                  <div className="min-w-0">
                    <dt className="text-xs font-medium text-fg-muted">Decided by a reviewer</dt>
                    <dd className="m-0 mt-0.5 text-[0.9375rem] font-semibold break-words text-fg">
                      {assessment.conflict_type
                        ? CONFLICT_TYPE[assessment.conflict_type]
                        : "Not decided yet"}
                    </dd>
                  </div>
                </div>
              </dl>
              {assessment.decision ? (
                <Notice
                  tone={assessment.status === "dismissed" ? "info" : "success"}
                  title={assessment.status === "dismissed" ? "Dismissed" : "Decision"}
                >
                  <p className="m-0 break-words text-fg">{assessment.decision}</p>
                  {assessment.decision_rationale ? (
                    <p className="m-0 mt-1 text-[0.8125rem] break-words">
                      {assessment.decision_rationale}
                    </p>
                  ) : null}
                  {assessment.decided_at ? (
                    <p className="m-0 mt-1 text-xs text-fg-subtle">
                      {formatDate(assessment.decided_at)}
                    </p>
                  ) : null}
                </Notice>
              ) : null}
              <div className="grid gap-6 lg:grid-cols-2">
                <SideCard workspaceId={workspaceId} letter="A" side={a} />
                <SideCard workspaceId={workspaceId} letter="B" side={b} />
              </div>
              <Section
                title="Conditions"
                icon={ListChecks}
                description="How the settings of the two sides compare. A difference in a key condition can explain a disagreement."
                flush
              >
                <ConditionTable assessment={assessment} />
              </Section>
              <Section
                title="What else could explain it"
                icon={Lightbulb}
                description={
                  assessment.alternative_explanations.length > 0
                    ? `${plural(assessment.alternative_explanations.length, "explanation")} offered by the rules.`
                    : undefined
                }
                flush={assessment.alternative_explanations.length > 0}
              >
                {assessment.alternative_explanations.length === 0 ? (
                  <p className="m-0 text-[0.8125rem] text-fg-muted">
                    The rules found no other explanation to offer.
                  </p>
                ) : (
                  <ul className="m-0 list-none divide-y divide-border p-0">
                    {assessment.alternative_explanations.map((explanation, index) => (
                      <li
                        key={`${explanation.kind}-${index}`}
                        className="flex items-start gap-3 px-5 py-3"
                      >
                        <span
                          aria-hidden="true"
                          className="mt-0.5 inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-surface-2 text-xs font-semibold text-fg-muted"
                        >
                          {index + 1}
                        </span>
                        <div className="min-w-0 flex-1">
                          <p className="m-0 text-[0.8125rem] break-words text-fg">
                            {explanation.text}
                          </p>
                          <Badge tone="neutral" className="mt-1.5">
                            {humanize(explanation.kind)}
                          </Badge>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </Section>
              <Section
                title="Evidence"
                icon={Quote}
                description="The passages each side rests on, with a link to the highlighted span in the PDF."
              >
                <div className="grid gap-6 lg:grid-cols-2">
                  <EvidenceList workspaceId={workspaceId} items={evidenceA} letter="A" />
                  <EvidenceList workspaceId={workspaceId} items={evidenceB} letter="B" />
                </div>
              </Section>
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
