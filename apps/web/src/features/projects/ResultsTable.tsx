import type { Comparability, ProjectResult, ProjectResultTable } from "@research/api-client";
import {
  Badge,
  Button,
  Card,
  CardDescription,
  CardHeader,
  CardTitle,
  Checkbox,
  cn,
  EmptyState,
  Field,
  Select,
  Spinner,
  StatusBadge,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  toast,
  type StatusTone,
} from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Crosshair, Download, FileCode2, GitCompareArrows, Table2, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { ReviewBadge } from "../../components/Badges";
import { EvidenceLinks } from "../../components/EvidenceLink";
import { ActionError, QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import {
  conditionKeys,
  downloadText,
  fileStem,
  resultRows,
  toCsv,
  toLatex,
} from "../../lib/export";
import { conditionText, humanize } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProject } from "./hooks";

const LEVEL: Record<Comparability["level"], { label: string; tone: StatusTone }> = {
  comparable: { label: "Comparable", tone: "ok" },
  comparable_with_caveats: { label: "Comparable with caveats", tone: "warning" },
  not_comparable: { label: "Not comparable", tone: "error" },
};

const FLAG: Record<string, string> = {
  copied_baseline: "The value was copied from a cited work, not measured by the authors.",
  conditions_unreviewed: "Some conditions have not been reviewed by a person yet.",
};

function names(keys: readonly string[]): string {
  return keys.map(humanize).join(", ");
}

/** Why a row is or is not comparable with the reference: the conditions that decided it. */
export function ComparabilityCell({ comparability }: { comparability: Comparability }) {
  const level = LEVEL[comparability.level];
  const reasons: string[] = [];
  if (!comparability.same_metric) reasons.push("A different metric.");
  if (comparability.differing.length > 0)
    reasons.push(`Differs in ${names(comparability.differing)}.`);
  if (comparability.unconfirmed.length > 0)
    reasons.push(`Not confirmed: ${names(comparability.unconfirmed)}.`);
  if (comparability.inferred_differences.length > 0) {
    reasons.push(
      `Inferred values differ (${names(comparability.inferred_differences)}); inferred values never decide.`,
    );
  }
  if (comparability.non_key_differences.length > 0) {
    reasons.push(`Other differences: ${names(comparability.non_key_differences)}.`);
  }
  for (const flag of comparability.flags) reasons.push(FLAG[flag] ?? humanize(flag));
  return (
    <div className="grid justify-items-start gap-1.5">
      <StatusBadge tone={level.tone}>{level.label}</StatusBadge>
      {reasons.length > 0 ? (
        <ul className="m-0 grid list-disc gap-0.5 pl-4 text-xs leading-snug text-fg-muted marker:text-fg-subtle">
          {reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function directionText(table: ProjectResultTable): string | null {
  const direction = table.items[0]?.direction;
  if (direction === "lower_is_better") return "lower is better";
  if (direction === "higher_is_better") return "higher is better";
  return null;
}

/** Two results chosen to be assessed for a conflict (workflow D); absent without permission. */
interface Selection {
  ids: readonly string[];
  toggle: (id: string) => void;
}

interface RowProps {
  workspaceId: string;
  row: ProjectResult;
  keys: string[];
  isReference: boolean;
  onReference: (id: string | null) => void;
  selection?: Selection | undefined;
}

function rowName(row: ProjectResult): string {
  return `${row.paper_title}${row.subject ? `, ${row.subject.canonical_name}` : ""}`;
}

const CONDITION_STATE = {
  differs: "bg-danger-soft/70 text-danger",
  unconfirmed: "bg-warning-soft/70 text-warning",
} as const;

function ResultRow({ workspaceId, row, keys, isReference, onReference, selection }: RowProps) {
  const conditions = new Map(
    row.experiment.conditions.map((condition) => [condition.key, condition]),
  );
  const differing = new Set(row.comparability?.differing ?? []);
  const unconfirmed = new Set(row.comparability?.unconfirmed ?? []);
  const selected = selection?.ids.includes(row.id) ?? false;
  return (
    <TableRow
      aria-current={isReference ? "true" : undefined}
      data-selected={selected ? "true" : undefined}
      className={cn(
        "align-top",
        isReference &&
          "bg-accent-soft/40 hover:bg-accent-soft/50 [&>*:first-child]:shadow-[inset_3px_0_0_var(--accent)]",
      )}
    >
      {selection ? (
        <TableCell className="w-10 pt-3">
          <Checkbox
            checked={selected}
            disabled={selection.ids.length >= 2 && !selected}
            onChange={() => selection.toggle(row.id)}
            aria-label={`Select ${rowName(row)} for a conflict assessment`}
          />
        </TableCell>
      ) : null}
      <th
        scope="row"
        className="max-w-80 min-w-60 px-3 py-2.5 text-left align-top font-normal first:pl-5"
      >
        <Link
          to={paths.paper(workspaceId, row.paper_id, {
            version: row.paper_version_id,
            tab: "results",
          })}
          className="line-clamp-2 font-medium text-fg hover:text-accent"
          title={row.paper_title}
        >
          {row.paper_title}
        </Link>
        <div className="mt-0.5 text-xs text-fg-subtle">
          {row.version_label}
          {row.subject ? ` · ${row.subject.canonical_name}` : ""}
        </div>
      </th>
      <TableCell className="text-right whitespace-nowrap tabular-nums">
        <span className="font-semibold">
          {row.value_text}
          {row.unit ? ` ${row.unit}` : ""}
        </span>
        {row.value_origin === "copied_from_cited_work" ? (
          <div className="text-xs text-fg-subtle">copied</div>
        ) : null}
      </TableCell>
      {keys.map((key) => {
        const condition = conditions.get(key);
        const state = differing.has(key) ? "differs" : unconfirmed.has(key) ? "unconfirmed" : null;
        return (
          <TableCell key={key} className={cn("min-w-28 text-xs", state && CONDITION_STATE[state])}>
            {condition ? (
              conditionText(condition)
            ) : (
              <span className="text-fg-subtle italic">not reported</span>
            )}
            {state === "differs" ? (
              <span className="sr-only"> (differs from the reference)</span>
            ) : null}
            {state === "unconfirmed" ? <span className="sr-only"> (not confirmed)</span> : null}
          </TableCell>
        );
      })}
      <TableCell>
        <ReviewBadge status={row.review_status} />
      </TableCell>
      <TableCell className="min-w-56">
        {isReference ? (
          <Badge tone="accent">Reference</Badge>
        ) : row.comparability ? (
          <ComparabilityCell comparability={row.comparability} />
        ) : (
          <span className="text-xs text-fg-subtle">Choose a reference</span>
        )}
      </TableCell>
      <TableCell>
        <div className="grid justify-items-start gap-1.5">
          <EvidenceLinks
            workspaceId={workspaceId}
            spanIds={row.evidence.map((link) => link.evidence_span_id)}
            versionId={row.paper_version_id}
          />
          {isReference ? (
            <Button variant="ghost" size="sm" onClick={() => onReference(null)}>
              <X />
              Clear reference
            </Button>
          ) : (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onReference(row.id)}
              aria-label={`Compare every row with ${rowName(row)}`}
            >
              <Crosshair />
              Compare with this
            </Button>
          )}
        </div>
      </TableCell>
    </TableRow>
  );
}

function Matrix({
  workspaceId,
  projectId,
  projectName,
  table,
  onMetric,
  onReference,
  selection,
}: {
  workspaceId: string;
  projectId: string;
  projectName: string;
  table: ProjectResultTable;
  onMetric: (id: string) => void;
  onReference: (id: string | null) => void;
  selection?: Selection | undefined;
}) {
  if (table.metrics.length === 0) {
    return (
      <EmptyState
        title="No results to compare yet"
        icon={Table2}
        className="m-5"
        action={
          <Button asChild variant="secondary">
            <Link to={paths.project(workspaceId, projectId, "papers")}>
              Manage the project's papers
            </Link>
          </Button>
        }
      >
        Results are read from the tables of the project's papers. Add papers whose results tables
        report a metric, then come back once they are processed.
      </EmptyState>
    );
  }
  const keys = conditionKeys(table);
  const metricName = table.metric?.canonical_name ?? "the metric";
  const direction = directionText(table);

  function exportAs(kind: "csv" | "latex") {
    const rows = resultRows(table);
    const stem = fileStem(`${projectName} ${metricName}`);
    if (kind === "csv") downloadText(`${stem}.csv`, toCsv(rows), "text/csv");
    else
      downloadText(
        `${stem}.tex`,
        toLatex(rows, `${metricName} reported in ${projectName}`),
        "application/x-tex",
      );
  }

  return (
    <>
      <div className="flex flex-wrap items-center gap-3 border-b border-border px-5 py-3">
        <Field label="Metric" id="metric" inline>
          <Select
            value={table.metric?.id ?? ""}
            onChange={(event) => onMetric(event.target.value)}
            className="max-w-xs min-w-48"
          >
            {table.metrics.map((usage) => (
              <option key={usage.metric.id} value={usage.metric.id}>
                {usage.metric.canonical_name} ({usage.result_count})
              </option>
            ))}
          </Select>
        </Field>
        {table.items.length > 0 ? (
          <Badge tone="neutral">
            {table.items.length} {table.items.length === 1 ? "result" : "results"}
          </Badge>
        ) : null}
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => exportAs("csv")}>
            <Download />
            Export CSV
          </Button>
          <Button variant="secondary" size="sm" onClick={() => exportAs("latex")}>
            <FileCode2 />
            Export LaTeX
          </Button>
        </div>
      </div>
      <p className="m-0 border-b border-border bg-surface-2/40 px-5 py-2.5 text-xs leading-relaxed text-fg-muted">
        Best first{direction ? ` (${direction})` : ""}, from the latest version of each paper;
        rejected results are left out. Choose a reference row to see which results can be compared
        with it. The level is worked out from the recorded conditions by fixed rules, and inferred
        values never decide it.
      </p>
      {table.items.length === 0 ? (
        <EmptyState compact className="m-5" title={`No result for ${metricName}`}>
          Choose another metric above.
        </EmptyState>
      ) : (
        <Table frameClassName="max-h-[min(72vh,52rem)] overflow-auto rounded-b-xl">
          <caption className="sr-only">
            {metricName} reported by the papers in {projectName}
          </caption>
          <TableHeader className="sticky top-0 z-10 bg-surface-2 shadow-[inset_0_-1px_0_var(--border)]">
            <tr>
              {selection ? (
                <TableHead scope="col" className="w-10">
                  <span className="sr-only">Select for a conflict assessment</span>
                </TableHead>
              ) : null}
              <TableHead scope="col">Paper and method</TableHead>
              <TableHead scope="col" className="text-right">
                {metricName}
              </TableHead>
              {keys.map((key) => (
                <TableHead key={key} scope="col" className="capitalize">
                  {humanize(key)}
                </TableHead>
              ))}
              <TableHead scope="col">Review</TableHead>
              <TableHead scope="col">Comparability</TableHead>
              <TableHead scope="col">Evidence</TableHead>
            </tr>
          </TableHeader>
          <TableBody>
            {table.items.map((row) => (
              <ResultRow
                key={row.id}
                workspaceId={workspaceId}
                row={row}
                keys={keys}
                isReference={row.id === table.reference_result_id}
                onReference={onReference}
                selection={selection}
              />
            ))}
          </TableBody>
        </Table>
      )}
    </>
  );
}

/** Opens an assessment of the two chosen results, or the one they already have. */
function AssessSelected({
  workspaceId,
  projectId,
  selected,
  onClear,
}: {
  workspaceId: string;
  projectId: string;
  selected: readonly string[];
  onClear: () => void;
}) {
  const api = useApi();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const open = useMutation({
    mutationFn: ([first, second]: readonly string[]) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts", {
          params: { path: { workspace_id: workspaceId, project_id: projectId } },
          body: {
            side_a: { type: "result", id: first ?? "" },
            side_b: { type: "result", id: second ?? "" },
          },
        }),
      ),
    onSuccess: (detail) => {
      void queryClient.invalidateQueries({
        queryKey: ["w", workspaceId, "project", projectId, "conflicts"],
      });
      toast.success("Conflict assessment opened");
      void navigate(paths.conflict(workspaceId, projectId, detail.id));
    },
  });
  return (
    <div
      className={cn(
        "grid gap-2 border-b border-border px-5 py-3",
        selected.length > 0 ? "bg-accent-soft/40" : "bg-surface-2/40",
      )}
    >
      <div className="flex flex-wrap items-center gap-3">
        <GitCompareArrows aria-hidden="true" className="size-4 shrink-0 text-fg-subtle" />
        <p className="m-0 text-[0.8125rem] text-fg-muted">
          {selected.length === 2
            ? "Two results selected."
            : `Select two results to assess whether they conflict (${selected.length} of 2).`}
        </p>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {selected.length > 0 ? (
            <Button variant="ghost" size="sm" onClick={onClear}>
              <X />
              Clear the selection
            </Button>
          ) : null}
          <Button
            size="sm"
            disabled={selected.length !== 2 || open.isPending}
            onClick={() => open.mutate(selected)}
          >
            {open.isPending ? <Spinner /> : <GitCompareArrows />}
            Assess these two for a conflict
          </Button>
        </div>
      </div>
      <ActionError error={open.error} />
    </div>
  );
}

export function ResultsTable() {
  const { workspaceId, project } = useProject();
  const api = useApi();
  const can = useCan(workspaceId);
  const [selected, setSelected] = useState<string[]>([]);
  const [params, setParams] = useSearchParams();
  const metricId = params.get("metric");
  const referenceId = params.get("reference");
  const table = useQuery({
    queryKey: ["w", workspaceId, "project", project.id, "results", metricId, referenceId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/results", {
          params: {
            path: { workspace_id: workspaceId, project_id: project.id },
            query: { metric_id: metricId, reference_result_id: referenceId },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });

  const selection: Selection | undefined = can("write_claims")
    ? {
        ids: selected,
        toggle: (id) =>
          setSelected((current) =>
            current.includes(id)
              ? current.filter((item) => item !== id)
              : current.length < 2
                ? [...current, id]
                : current,
          ),
      }
    : undefined;

  function update(next: { metric?: string | null; reference?: string | null }) {
    const search = new URLSearchParams(params);
    for (const [key, value] of Object.entries(next)) {
      if (value) search.set(key, value);
      else search.delete(key);
    }
    setParams(search, { replace: true });
  }

  return (
    <section aria-labelledby="results-heading">
      <Card>
        <CardHeader>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <CardTitle id="results-heading">Compare results</CardTitle>
              {table.isFetching && table.isSuccess ? <Spinner label="Updating" /> : null}
            </div>
            <CardDescription>
              Every result the papers report for one metric, with the conditions it was measured
              under.
            </CardDescription>
          </div>
        </CardHeader>
        {selection ? (
          <AssessSelected
            workspaceId={workspaceId}
            projectId={project.id}
            selected={selected}
            onClear={() => setSelected([])}
          />
        ) : null}
        <div className={table.isSuccess ? undefined : "px-5 py-4"}>
          <QueryState query={table} what="results">
            {(data) => (
              <Matrix
                workspaceId={workspaceId}
                projectId={project.id}
                projectName={project.name}
                table={data}
                onMetric={(id) => update({ metric: id, reference: null })}
                onReference={(id) => update({ metric: data.metric?.id ?? null, reference: id })}
                selection={selection}
              />
            )}
          </QueryState>
        </div>
      </Card>
    </section>
  );
}
