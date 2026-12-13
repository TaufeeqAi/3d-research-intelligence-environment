import type { ComparedResult, ResultComparison } from "@research/api-client";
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
    <tr id={resultAnchor(runId, row.result_id)}>
      <th scope="row">
        <Link to={paths.paper(workspaceId, row.paper_id, { version: row.paper_version_id })}>
          {row.paper_title}
        </Link>
        <span className="muted small"> · {row.version_label}</span>
      </th>
      <td>{row.subject ?? <span className="muted">Method not named</span>}</td>
      <td className="numeric">
        {valueText(row)}
        {row.reference ? <span className="tag">Reference</span> : null}
        {row.value_origin === "copied_from_cited_work" ? (
          <p className="muted small no-margin">copied from a cited work</p>
        ) : null}
      </td>
      <td>
        {row.conditions.length > 0 ? (
          <ul className="plain-list small">
            {row.conditions.map((condition) => (
              <li key={condition.key}>
                {humanize(condition.key)}: {conditionText(condition)}
              </li>
            ))}
          </ul>
        ) : (
          <span className="muted">None recorded</span>
        )}
        {row.conditions_accepted ? null : (
          <p className="muted small no-margin">Not reviewed yet.</p>
        )}
      </td>
      <td>
        <ReviewBadge status={row.review_status} />
      </td>
      <td>
        {row.comparability ? (
          <ComparabilityCell comparability={row.comparability} />
        ) : (
          <span className="muted">{row.reference ? "Compared against" : "—"}</span>
        )}
      </td>
      <td>
        <EvidenceLinks
          workspaceId={workspaceId}
          spanIds={row.evidence_span_ids}
          versionId={row.paper_version_id}
        />
      </td>
    </tr>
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
    <section aria-labelledby={`results-${runId}`} className="section">
      <h3 id={`results-${runId}`}>Reported results</h3>
      <p className="muted small">
        Values as the papers report them, with the conditions they were measured under. The best
        value is the reference; comparability says whether another row can be set beside it.
      </p>
      {comparisons.map((comparison) => (
        <div key={comparison.metric_id} className="table-wrap comparison">
          <table className="table">
            <caption>
              {comparison.metric_name}
              {DIRECTION[comparison.direction] ? (
                <span className="muted small"> ({DIRECTION[comparison.direction]})</span>
              ) : null}
            </caption>
            <thead>
              <tr>
                <th scope="col">Paper</th>
                <th scope="col">Method</th>
                <th scope="col" className="numeric">
                  Value
                </th>
                <th scope="col">Conditions</th>
                <th scope="col">Status</th>
                <th scope="col">Comparability</th>
                <th scope="col">Evidence</th>
              </tr>
            </thead>
            <tbody>
              {comparison.rows.map((row) => (
                <Row key={row.result_id} workspaceId={workspaceId} runId={runId} row={row} />
              ))}
            </tbody>
          </table>
          {comparison.truncated ? (
            <p className="muted small">
              More results were reported than are shown here; see the{" "}
              <Link to={paths.project(workspaceId, projectId, "results")}>results table</Link>.
            </p>
          ) : null}
        </div>
      ))}
    </section>
  );
}
