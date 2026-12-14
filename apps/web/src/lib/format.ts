import type {
  Condition,
  IngestionJob,
  IngestionState,
  Paper,
  ResultCondition,
  RetrievalPath,
  ReviewStatus,
} from "@research/api-client";
import type { StatusTone } from "@research/ui";

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

const RELATIVE_STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["second", 60],
  ["minute", 60],
  ["hour", 24],
  ["day", 7],
  ["week", 4.35],
  ["month", 12],
  ["year", Number.POSITIVE_INFINITY],
];

/** "5 minutes ago", "yesterday"; the full date for anything that is not a date. */
export function formatRelative(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  let amount = (date.getTime() - now.getTime()) / 1000;
  if (Math.abs(amount) < 45) return "just now";
  const format = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  for (const [unit, size] of RELATIVE_STEPS) {
    if (Math.abs(amount) < size) return format.format(Math.round(amount), unit);
    amount /= size;
  }
  return formatDate(iso);
}

/** 1284 → "1,284"; 12900 → "12.9K". */
export function formatCount(value: number): string {
  return new Intl.NumberFormat(undefined, {
    notation: value >= 10_000 ? "compact" : "standard",
    maximumFractionDigits: 1,
  }).format(value);
}

/** "context_frames" → "context frames". */
export function humanize(key: string): string {
  return key.replace(/^custom:/, "").replace(/_/g, " ");
}

export function plural(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`;
}

export const REVIEW_STATUS: Record<ReviewStatus, { label: string; tone: StatusTone }> = {
  proposed: { label: "Waiting for review", tone: "pending" },
  machine_verified: { label: "Verified by checks", tone: "ok" },
  human_verified: { label: "Confirmed by a person", tone: "ok" },
  disputed: { label: "Disputed", tone: "warning" },
  rejected: { label: "Rejected", tone: "error" },
};

export function isAccepted(status: ReviewStatus): boolean {
  return status === "machine_verified" || status === "human_verified";
}

export const INGESTION_STATE: Record<IngestionState, { label: string; tone: StatusTone }> = {
  UPLOADED: { label: "Queued", tone: "pending" },
  VALIDATING: { label: "Checking the file", tone: "pending" },
  PARSING: { label: "Reading the PDF", tone: "pending" },
  EXTRACTING: { label: "Extracting", tone: "pending" },
  VERIFYING: { label: "Verifying evidence", tone: "pending" },
  PERSISTING: { label: "Storing", tone: "pending" },
  INDEXING: { label: "Indexing for search", tone: "pending" },
  COMPLETED: { label: "Completed", tone: "ok" },
  FAILED: { label: "Failed", tone: "error" },
  NEEDS_REVIEW: { label: "Needs review", tone: "warning" },
  RETRY_PENDING: { label: "Will retry", tone: "warning" },
  CANCELLED: { label: "Cancelled", tone: "pending" },
};

const FINISHED: ReadonlySet<IngestionState> = new Set([
  "COMPLETED",
  "FAILED",
  "CANCELLED",
  "NEEDS_REVIEW",
]);

/** Whether a job will still change without anyone acting on it. */
export function isRunning(state: IngestionState): boolean {
  return !FINISHED.has(state);
}

export const PREDICATE: Record<string, string> = {
  CITES: "cites",
  AUTHORED_BY: "is authored by",
  AFFILIATED_WITH: "is affiliated with",
  PROPOSES: "proposes",
  EXTENDS: "extends",
  VARIANT_OF: "is a variant of",
  USES_DATASET: "uses dataset",
  EVALUATES_ON_TASK: "evaluates on task",
  MEASURED_WITH: "is measured with",
  COMPARES_AGAINST: "compares against",
  REPORTS: "reports",
  INTRODUCES_DATASET: "introduces dataset",
  INTRODUCES_METRIC: "introduces metric",
  RELATED_TO: "is related to",
  HAS_VERSION: "has version",
  HAS_EXPERIMENT: "has experiment",
  HAS_RESULT: "has result",
  RESULT_FOR: "is a result for",
  MENTIONS: "mentions",
};

export function predicateLabel(predicate: string): string {
  return PREDICATE[predicate] ?? humanize(predicate.toLowerCase());
}

export const CLAIM_TYPE: Record<string, string> = {
  contribution: "Contributions",
  empirical_finding: "Empirical findings",
  comparative_finding: "Comparative findings",
  method_property: "Method properties",
  negative_result: "Negative results",
  limitation: "Limitations",
  assumption: "Assumptions",
  background: "Background",
  future_work: "Future work",
};

export const BASIS: Record<string, string> = {
  evidence: "Read from the paper",
  inference: "Inferred by a rule",
  human: "Asserted by a person",
};

export const VERIFICATION: Record<string, string> = {
  unverified: "Not checked yet",
  locator_verified: "Location checked",
  support_verified: "Support checked",
  failed: "Check failed",
  human_confirmed: "Confirmed by a person",
  human_rejected: "Rejected by a person",
};

/** Where an answer or a search looked, in the words the workspace uses. */
export const RETRIEVAL_PATH: Record<RetrievalPath, string> = {
  text: "Passages of the papers",
  structured: "Reported results",
  graph: "Knowledge graph",
  graphrag_local: "Themes around the names in the question",
  graphrag_global: "Themes across the papers",
};

/** A recorded experimental condition as text; inferred values say so. */
export function conditionText(condition: Condition | ResultCondition): string {
  if (condition.value_source === "not_reported" || !condition.value_text) return "not reported";
  const value = `${condition.value_text}${condition.unit ? ` ${condition.unit}` : ""}`;
  return condition.value_source === "inferred" ? `${value} (inferred)` : value;
}

/** A paper's identifiers as one line: "arXiv 2401.01234 · DOI 10.1/x". */
export function identifierText(paper: Paper): string {
  return paper.identifiers
    .map((identifier) =>
      identifier.scheme === "arxiv_id"
        ? `arXiv ${identifier.value}`
        : identifier.scheme === "doi"
          ? `DOI ${identifier.value}`
          : identifier.value,
    )
    .join(" · ");
}

/** The error a failed ingestion job reported, as text. */
export function jobError(job: IngestionJob): string | null {
  if (!job.error) return null;
  const detail = job.error["detail"] ?? job.error["message"];
  return typeof detail === "string" ? detail : null;
}
