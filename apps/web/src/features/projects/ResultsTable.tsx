import type { Comparability, ProjectResult, ProjectResultTable } from "@research/api-client";
import { EmptyState, StatusBadge, type StatusTone } from "@research/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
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
    <div className="comparability">
      <StatusBadge tone={level.tone}>{level.label}</StatusBadge>
      {reasons.length > 0 ? (
        <ul className="comparability__reasons">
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

function ResultRow({ workspaceId, row, keys, isReference, onReference, selection }: RowProps) {
  const conditions = new Map(
    row.experiment.conditions.map((condition) => [condition.key, condition]),
  );
  const differing = new Set(row.comparability?.differing ?? []);
  const unconfirmed = new Set(row.comparability?.unconfirmed ?? []);
  return (
    <tr
      className={isReference ? "row--reference" : undefined}
      aria-current={isReference ? "true" : undefined}
    >
      {selection ? (
        <td>
          <input
            type="checkbox"
            checked={selection.ids.includes(row.id)}
            disabled={selection.ids.length >= 2 && !selection.ids.includes(row.id)}
            onChange={() => selection.toggle(row.id)}
            aria-label={`Select ${rowName(row)} for a conflict assessment`}
          />
        </td>
      ) : null}
      <th scope="row">
        <Link
          to={paths.paper(workspaceId, row.paper_id, {
            version: row.paper_version_id,
            tab: "results",
          })}
        >
          {row.paper_title}
        </Link>
        <div className="muted small">
          {row.version_label}
          {row.subject ? ` · ${row.subject.canonical_name}` : ""}
        </div>
      </th>
      <td className="numeric">
        {row.value_text}
        {row.unit ? ` ${row.unit}` : ""}
        {row.value_origin === "copied_from_cited_work" ? (
          <div className="muted small">copied</div>
        ) : null}
      </td>
      {keys.map((key) => {
        const condition = conditions.get(key);
        const state = differing.has(key) ? "differs" : unconfirmed.has(key) ? "unconfirmed" : null;
        return (
          <td key={key} className={state ? `cell--${state}` : undefined}>
            {condition ? conditionText(condition) : <span className="muted">not reported</span>}
            {state === "differs" ? (
              <span className="visually-hidden"> (differs from the reference)</span>
            ) : null}
            {state === "unconfirmed" ? (
              <span className="visually-hidden"> (not confirmed)</span>
            ) : null}
          </td>
        );
      })}
      <td>
        <ReviewBadge status={row.review_status} />
      </td>
      <td>
        {isReference ? (
          <strong>Reference</strong>
        ) : row.comparability ? (
          <ComparabilityCell comparability={row.comparability} />
        ) : (
          <span className="muted small">Choose a reference</span>
        )}
      </td>
      <td>
        <div className="stack-sm">
          <EvidenceLinks
            workspaceId={workspaceId}
            spanIds={row.evidence.map((link) => link.evidence_span_id)}
            versionId={row.paper_version_id}
          />
          {isReference ? (
            <button
              type="button"
              className="button button--quiet"
              onClick={() => onReference(null)}
            >
              Clear reference
            </button>
          ) : (
            <button
              type="button"
              className="button button--quiet"
              onClick={() => onReference(row.id)}
              aria-label={`Compare every row with ${rowName(row)}`}
            >
              Compare with this
            </button>
          )}
        </div>
      </td>
    </tr>
  );
}

function Matrix({
  workspaceId,
  projectName,
  table,
  onMetric,
  onReference,
  selection,
}: {
  workspaceId: string;
  projectName: string;
  table: ProjectResultTable;
  onMetric: (id: string) => void;
  onReference: (id: string | null) => void;
  selection?: Selection | undefined;
}) {
  if (table.metrics.length === 0) {
    return (
      <EmptyState title="No results to compare yet">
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
      <div className="toolbar">
        <div className="field field--inline">
          <label htmlFor="metric">Metric</label>
          <select
            id="metric"
            value={table.metric?.id ?? ""}
            onChange={(event) => onMetric(event.target.value)}
          >
            {table.metrics.map((usage) => (
              <option key={usage.metric.id} value={usage.metric.id}>
                {usage.metric.canonical_name} ({usage.result_count})
              </option>
            ))}
          </select>
        </div>
        <div className="actions">
          <button type="button" className="button" onClick={() => exportAs("csv")}>
            Export CSV
          </button>
          <button type="button" className="button" onClick={() => exportAs("latex")}>
            Export LaTeX
          </button>
        </div>
      </div>
      <p className="muted small">
        Best first{direction ? ` (${direction})` : ""}, from the latest version of each paper;
        rejected results are left out. Choose a reference row to see which results can be compared
        with it. The level is worked out from the recorded conditions by fixed rules, and inferred
        values never decide it.
      </p>
      {table.items.length === 0 ? (
        <p className="muted">No result for {metricName}.</p>
      ) : (
        <div className="table-wrap">
          <table className="table table--matrix">
            <caption className="visually-hidden">
              {metricName} reported by the papers in {projectName}
            </caption>
            <thead>
              <tr>
                {selection ? (
                  <th scope="col">
                    <span className="visually-hidden">Select for a conflict assessment</span>
                  </th>
                ) : null}
                <th scope="col">Paper and method</th>
                <th scope="col">{metricName}</th>
                {keys.map((key) => (
                  <th key={key} scope="col" className="capitalize">
                    {humanize(key)}
                  </th>
                ))}
                <th scope="col">Review</th>
                <th scope="col">Comparability</th>
                <th scope="col">Evidence</th>
              </tr>
            </thead>
            <tbody>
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
            </tbody>
          </table>
        </div>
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
      void navigate(paths.conflict(workspaceId, projectId, detail.id));
    },
  });
  return (
    <div className="stack-sm">
      <div className="toolbar">
        <p className="muted small no-margin">
          {selected.length === 2
            ? "Two results selected."
            : `Select two results to assess whether they conflict (${selected.length} of 2).`}
        </p>
        <div className="actions">
          {selected.length > 0 ? (
            <button type="button" className="button button--quiet" onClick={onClear}>
              Clear the selection
            </button>
          ) : null}
          <button
            type="button"
            className="button"
            disabled={selected.length !== 2 || open.isPending}
            onClick={() => open.mutate(selected)}
          >
            Assess these two for a conflict
          </button>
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
    <section aria-labelledby="results-heading" className="section">
      <h2 id="results-heading">Compare results</h2>
      {selection ? (
        <AssessSelected
          workspaceId={workspaceId}
          projectId={project.id}
          selected={selected}
          onClear={() => setSelected([])}
        />
      ) : null}
      <QueryState query={table} what="results">
        {(data) => (
          <Matrix
            workspaceId={workspaceId}
            projectName={project.name}
            table={data}
            onMetric={(id) => update({ metric: id, reference: null })}
            onReference={(id) => update({ metric: data.metric?.id ?? null, reference: id })}
            selection={selection}
          />
        )}
      </QueryState>
    </section>
  );
}
