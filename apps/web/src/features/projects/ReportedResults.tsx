import type { ComparedResult, ResultComparison } from "@research/api-client";
import { Badge, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@research/ui";
import { ArrowRight, Table2 } from "lucide-react";
import { Link } from "react-router";

import { ReviewBadge } from "../../components/Badges";
import { EvidenceLinks } from "../../components/EvidenceLink";
import { conditionText, humanize } from "../../lib/format";
import { paths } from "../../routes";
import { resultAnchor } from "./anchors";
import { ComparabilityCell } from "./ResultsTable";

const DIRECTION: Record<string, string> = {
  lower_is_better: "lower is better",
  higher_is_better: "higher is better",
};

function valueText(row: ComparedResult): string {
  return `${row.value_text}${row.unit ? ` ${row.unit}` : ""}`;
}

function Row({
  workspaceId,
  runId,
  row,
}: {
  workspaceId: string;
  runId: string;
  row: ComparedResult;
}) {
  return (
    <TableRow
      id={resultAnchor(runId, row.result_id)}
      className={
        row.reference
          ? "bg-accent-soft/40 target:bg-highlight [&>*:first-child]:shadow-[inset_3px_0_0_var(--accent)]"
          : "target:bg-highlight"
      }
    >
      <th scope="row" className="min-w-56 px-3 py-2.5 text-left align-top font-normal first:pl-4">
        <Link
          to={paths.paper(workspaceId, row.paper_id, { version: row.paper_version_id })}
          className="font-medium text-fg hover:text-accent"
        >
          {row.paper_title}
        </Link>
        <span className="text-xs text-fg-subtle"> · {row.version_label}</span>
      </th>
      <TableCell className="min-w-32 align-top">
        {row.subject ?? <span className="text-fg-subtle italic">Method not named</span>}
      </TableCell>
      <TableCell className="text-right align-top whitespace-nowrap tabular-nums">
        <span className="font-medium">{valueText(row)}</span>
        {row.reference ? (
          <Badge tone="accent" className="ml-1.5">
            Reference
          </Badge>
        ) : null}
        {row.value_origin === "copied_from_cited_work" ? (
          <p className="m-0 mt-0.5 text-xs text-fg-subtle">copied from a cited work</p>
        ) : null}
      </TableCell>
      <TableCell className="min-w-48 align-top">
        {row.conditions.length > 0 ? (
          <ul className="m-0 grid list-none gap-0.5 p-0 text-xs text-fg-muted">
            {row.conditions.map((condition) => (
              <li key={condition.key}>
                {humanize(condition.key)}: {conditionText(condition)}
              </li>
            ))}
          </ul>
        ) : (
          <span className="text-xs text-fg-subtle">None recorded</span>
        )}
        {row.conditions_accepted ? null : (
          <p className="m-0 mt-1 text-xs text-warning">Not reviewed yet.</p>
        )}
      </TableCell>
      <TableCell className="align-top">
        <ReviewBadge status={row.review_status} />
      </TableCell>
      <TableCell className="min-w-56 align-top">
        {row.comparability ? (
          <ComparabilityCell comparability={row.comparability} />
        ) : (
          <span className="text-xs text-fg-subtle">{row.reference ? "Compared against" : "—"}</span>
        )}
      </TableCell>
      <TableCell className="align-top">
        <EvidenceLinks
          workspaceId={workspaceId}
          spanIds={row.evidence_span_ids}
          versionId={row.paper_version_id}
        />
      </TableCell>
    </TableRow>
  );
}

/**
 * The results the papers report for the metrics a question is about, with the conditions they
 * were measured under and whether each can be compared with the best one (requirement C3).
 */
export function ReportedResults({
  workspaceId,
  runId,
  projectId,
  comparisons,
}: {
  workspaceId: string;
  runId: string;
  projectId: string;
  comparisons: ResultComparison[];
}) {
  return (
    <section aria-labelledby={`results-${runId}`} className="border-t border-border pt-5">
      <h3
        id={`results-${runId}`}
        className="m-0 flex items-center gap-2 text-sm font-semibold text-fg"
      >
        <Table2 aria-hidden="true" className="size-4 text-fg-subtle" />
        Reported results
      </h3>
      <p className="m-0 mt-1 mb-3 max-w-[80ch] text-xs text-fg-muted">
        Values as the papers report them, with the conditions they were measured under. The best
        value is the reference; comparability says whether another row can be set beside it.
      </p>
      <div className="grid gap-4">
        {comparisons.map((comparison) => (
          <div
            key={comparison.metric_id}
            className="overflow-hidden rounded-lg border border-border"
          >
            <Table className="[&_td:first-child]:pl-4 [&_td:last-child]:pr-4 [&_th:last-child]:pr-4">
              <caption className="border-b border-border bg-surface-2/60 px-4 py-2.5 text-left text-[0.8125rem] font-semibold text-fg">
                {comparison.metric_name}
                {DIRECTION[comparison.direction] ? (
                  <span className="font-normal text-fg-subtle">
                    {" "}
                    ({DIRECTION[comparison.direction]})
                  </span>
                ) : null}
              </caption>
              <TableHeader>
                <tr>
                  <TableHead scope="col" className="first:pl-4">
                    Paper
                  </TableHead>
                  <TableHead scope="col">Method</TableHead>
                  <TableHead scope="col" className="text-right">
                    Value
                  </TableHead>
                  <TableHead scope="col">Conditions</TableHead>
                  <TableHead scope="col">Status</TableHead>
                  <TableHead scope="col">Comparability</TableHead>
                  <TableHead scope="col">Evidence</TableHead>
                </tr>
              </TableHeader>
              <TableBody>
                {comparison.rows.map((row) => (
                  <Row key={row.result_id} workspaceId={workspaceId} runId={runId} row={row} />
                ))}
              </TableBody>
            </Table>
            {comparison.truncated ? (
              <p className="m-0 flex items-center gap-1.5 border-t border-border bg-surface-2/40 px-4 py-2 text-xs text-fg-muted">
                <ArrowRight aria-hidden="true" className="size-3.5" />
                <span>
                  More results were reported than are shown here; see the{" "}
                  <Link to={paths.project(workspaceId, projectId, "results")}>results table</Link>.
                </span>
              </p>
            ) : null}
          </div>
        ))}
      </div>
    </section>
  );
}
