import type { CounterEvidence, ProjectResultTable, ResearchRun } from "@research/api-client";

import { csvCell, latexText, markdownInline as md, markdownQuote } from "./escaping";
import { RETRIEVAL_PATH, conditionText, humanize } from "./format";
import { isOverImage, OVER_IMAGE_WARNING } from "./visibility";

const STATUS_TEXT: Record<string, string> = {
  answered: "Answered",
  partially_answered: "Partly answered",
  insufficient_evidence: "Not answerable from these papers",
};

function pages(start: number, end: number): string {
  return start === end ? `p. ${start}` : `pp. ${start}–${end}`;
}

/** " (retracted)" after a paper title when the paper is flagged, otherwise nothing. */
function retractionMark(status: string): string {
  return status !== "none" && status !== "unknown" ? ` (${humanize(status)})` : "";
}

/** Over the note of an answer. Nothing in it is checked, unlike the statements below it. */
export const NOTE_TITLE = "Note of the drafting step, not checked against the papers";

/** What an answer says when a search for counter-evidence found nothing (rule C7). */
export const NONE_FOUND = "None found in the searched scope.";

/** The judge that read the passages, as a phrase: "the built-in cue judge". */
export function counterJudgeText(judge: Record<string, unknown>): string {
  const provider = typeof judge["provider"] === "string" ? judge["provider"] : "";
  const model = typeof judge["model"] === "string" ? judge["model"] : "";
  if (provider === "builtin") return "the built-in cue judge";
  return [provider, model].filter(Boolean).join(" ") || "an unnamed judge";
}

/** The counter-evidence section of an answer as Markdown lines. */
function counterLines(counter: CounterEvidence): string[] {
  const lines = ["## Counter-evidence", ""];
  if (counter.status === "failed") {
    lines.push(
      `The search for counter-evidence failed${counter.reason ? ` (${md(counter.reason)})` : ""}; none is reported.`,
      "",
    );
    return lines;
  }
  if (counter.status === "not_run") {
    lines.push(`Not searched${counter.reason ? `: ${md(counter.reason)}` : ""}.`, "");
    return lines;
  }
  if (counter.status === "nothing_to_search") {
    lines.push("No statement was supported, so no counter-evidence was searched for.", "");
    return lines;
  }
  if (counter.summary) lines.push(md(counter.summary), "");
  const scope = [
    counter.scope,
    counter.judge ? `Judged by ${counterJudgeText(counter.judge)}.` : null,
  ]
    .filter(Boolean)
    .join(" ");
  if (scope) lines.push(md(scope), "");
  for (const search of counter.searches) {
    lines.push(`- Against: ${md(search.statement)}`);
    if (search.findings.length === 0) {
      lines.push(`  - ${md(search.note ?? NONE_FOUND)}`);
    }
    for (const finding of search.findings) {
      const where = [finding.section, pages(finding.page_start, finding.page_end)]
        .filter(Boolean)
        .join(", ");
      lines.push(
        `  - ${finding.relation === "contradicts" ? "May contradict" : "Qualifies"}: ${md(finding.reason)} (${md(finding.paper_title)}${retractionMark(finding.retraction_status)}, ${md(finding.version_label)}, ${md(where)}. Evidence span ${finding.span_id}.)`,
        `    > ${md(finding.display_text || finding.exact_text)}`,
      );
    }
  }
  lines.push("");
  return lines;
}

/**
 * A research answer as Markdown with its citations intact: every statement keeps its
 * numbered citations, and each citation names the paper, version, section, page and the
 * exact passage it rests on (product requirements, C5). Everything that comes from a paper, a
 * model or a person is escaped (see ./escaping).
 */
export function answerToMarkdown(run: ResearchRun, project?: string): string {
  const lines: string[] = [`# ${md(run.question)}`, ""];
  const meta = [
    project ? `Project: ${md(project)}` : null,
    `Asked: ${run.created_at}`,
    `Run: ${run.id}`,
  ];
  lines.push(meta.filter(Boolean).join(" · "), "");
  const answer = run.answer;
  if (!answer) {
    lines.push(run.error ? `The run failed: ${md(run.error.message)}` : "No answer was produced.");
    return `${lines.join("\n")}\n`;
  }
  lines.push(`**${STATUS_TEXT[answer.status] ?? humanize(answer.status)}**`, "");
  if (answer.note) lines.push(`${NOTE_TITLE}: ${md(answer.note)}`, "");
  for (const statement of answer.statements) {
    const marks = statement.citations.map((n) => `[${n}]`).join("");
    lines.push(`${md(statement.text)}${marks ? ` ${marks}` : ""}`, "");
  }
  if (answer.citations.length > 0) {
    lines.push("## Sources", "");
    for (const citation of answer.citations) {
      const where = [citation.section, pages(citation.page_start, citation.page_end)]
        .filter(Boolean)
        .join(", ");
      lines.push(
        `[${citation.number}] ${md(citation.paper_title)}${retractionMark(citation.retraction_status)}, ${md(citation.version_label)}, ${md(where)}. Evidence span ${citation.span_id}.`,
        "",
        markdownQuote(citation.display_text || citation.exact_text),
        "",
        ...(isOverImage(citation.layers) ? [OVER_IMAGE_WARNING, ""] : []),
      );
    }
  }
  if (answer.comparisons.length > 0) {
    lines.push("## Reported results", "");
    for (const comparison of answer.comparisons) {
      lines.push(
        `### ${md(comparison.metric_name)}`,
        "",
        "| Paper | Method | Value | Conditions | Comparability |",
        "| --- | --- | --- | --- | --- |",
      );
      for (const row of comparison.rows) {
        const conditions = row.conditions
          .map((condition) => `${humanize(condition.key)}: ${conditionText(condition)}`)
          .join("; ");
        const comparability = row.reference
          ? "reference"
          : row.comparability
            ? humanize(row.comparability.level)
            : "";
        lines.push(
          `| ${md(`${row.paper_title}, ${row.version_label}`)} | ${md(row.subject ?? "")} | ${md(`${row.value_text}${row.unit ? ` ${row.unit}` : ""}`)} | ${md(conditions)} | ${comparability} |`,
        );
      }
      if (comparison.truncated) lines.push("", "More results were reported than are shown.");
      lines.push("");
    }
  }
  lines.push(...counterLines(answer.counterevidence));
  if (answer.unsupported.length > 0) {
    lines.push(
      "## Left out",
      "",
      "Statements that could not be established from the cited passages:",
      "",
    );
    for (const item of answer.unsupported) {
      lines.push(`- ${md(item.text)} (${item.reasons.map(humanize).join("; ") || "unsupported"})`);
    }
    lines.push("");
  }
  const coverage = answer.coverage;
  lines.push(
    "## What was searched",
    "",
    `- Papers in the project: ${coverage.papers_in_scope}, of which indexed: ${coverage.papers_indexed}`,
    `- Retrieval: ${coverage.retrieval_mode}, ${coverage.passages_considered} passages considered`,
    `- Queries: ${coverage.queries.map((q) => `“${md(q)}”`).join(", ") || "the question as asked"}`,
    `- Searched: ${coverage.paths.map((path) => RETRIEVAL_PATH[path]).join(", ")}`,
  );
  for (const community of coverage.communities) {
    lines.push(
      `- Theme consulted (a guide, not cited): ${md(community.title)} (${RETRIEVAL_PATH[community.path]})`,
    );
  }
  for (const limitation of coverage.limitations) lines.push(`- ${md(limitation)}`);
  lines.push(`- Corpus snapshot: ${coverage.corpus_snapshot_id}`, "");
  return `${lines.join("\n")}\n`;
}

export function toCsv(rows: readonly (readonly string[])[]): string {
  return `${rows.map((row) => row.map(csvCell).join(",")).join("\r\n")}\r\n`;
}

export function toLatex(rows: readonly (readonly string[])[], caption: string): string {
  const [header = [], ...body] = rows;
  const columns = "l".repeat(Math.max(1, header.length));
  return [
    "\\begin{table}[t]",
    "\\centering",
    `\\caption{${latexText(caption)}}`,
    `\\begin{tabular}{${columns}}`,
    "\\toprule",
    `${header.map(latexText).join(" & ")} \\\\`,
    "\\midrule",
    ...body.map((row) => `${row.map(latexText).join(" & ")} \\\\`),
    "\\bottomrule",
    "\\end{tabular}",
    "\\end{table}",
    "",
  ].join("\n");
}

const LEVEL_TEXT: Record<string, string> = {
  comparable: "comparable",
  comparable_with_caveats: "comparable with caveats",
  not_comparable: "not comparable",
};

/** The condition keys shown as columns: every key any row records, in a stable order. */
export function conditionKeys(table: ProjectResultTable): string[] {
  return [
    ...new Set(table.items.flatMap((row) => row.experiment.conditions.map((c) => c.key))),
  ].sort();
}

/** The results table as rows of text: a header, then one row per result. */
export function resultRows(table: ProjectResultTable): string[][] {
  const keys = conditionKeys(table);
  const header = [
    "Paper",
    "Version",
    "Method",
    table.metric?.canonical_name ?? "Value",
    ...keys.map(humanize),
    "Review",
    "Comparability",
  ];
  const rows = table.items.map((row) => {
    const conditions = new Map(row.experiment.conditions.map((c) => [c.key, c]));
    return [
      row.paper_title,
      row.version_label,
      row.subject?.canonical_name ?? "",
      `${row.value_text}${row.unit ? ` ${row.unit}` : ""}`,
      ...keys.map((key) => {
        const condition = conditions.get(key);
        return condition ? conditionText(condition) : "not reported";
      }),
      humanize(row.review_status),
      row.id === table.reference_result_id
        ? "reference"
        : row.comparability
          ? (LEVEL_TEXT[row.comparability.level] ?? row.comparability.level)
          : "",
    ];
  });
  return [header, ...rows];
}

/** Offers text to the person as a file download. */
export function downloadText(filename: string, text: string, type: string): void {
  downloadBlob(filename, new Blob([text], { type }));
}

/** Offers data to the person as a file download. */
export function downloadBlob(filename: string, data: Blob): void {
  const url = URL.createObjectURL(data);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/** A file name from free text: "What FVD…?" → "what-fvd". */
export function fileStem(text: string): string {
  return (
    text
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 60) || "export"
  );
}
