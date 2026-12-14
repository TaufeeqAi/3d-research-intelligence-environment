import type {
  ConditionValue,
  ConflictAssessment,
  ConflictOrigin,
  ConflictStatus,
  ConflictType,
  EvidenceRole,
  HypothesisEvidence,
  HypothesisStatus,
  ReviewDecision,
} from "@research/api-client";
import type { StatusTone } from "@research/ui";

import { humanize } from "../../lib/format";

/** The conflict types of the ontology, in the words a reviewer reads (ontology §3.8). */
export const CONFLICT_TYPE: Record<ConflictType, string> = {
  direct_empirical: "Direct empirical conflict",
  conditional: "Depends on a condition",
  methodological: "Methodological difference",
  terminological: "Terminology differs",
  different_scope: "Different scope",
  statistical_uncertainty: "Within statistical uncertainty",
  extraction_artifact: "Extraction artifact",
  insufficient_evidence: "Not enough evidence to tell",
  no_conflict: "No conflict",
};

export const CONFLICT_TYPES = Object.keys(CONFLICT_TYPE) as ConflictType[];

export const CONFLICT_STATUS: Record<ConflictStatus, { label: string; tone: StatusTone }> = {
  candidate: { label: "Candidate", tone: "pending" },
  under_review: { label: "Under review", tone: "warning" },
  assessed: { label: "Assessed", tone: "ok" },
  dismissed: { label: "Dismissed", tone: "pending" },
};

export const CONFLICT_ORIGIN: Record<ConflictOrigin, string> = {
  system_detected: "Found by the rules",
  human: "Opened by a person",
};

export const HYPOTHESIS_STATUS: Record<HypothesisStatus, { label: string; tone: StatusTone }> = {
  draft: { label: "Draft", tone: "pending" },
  proposed: { label: "Proposed", tone: "pending" },
  under_review: { label: "Under review", tone: "warning" },
  accepted: { label: "Accepted", tone: "ok" },
  rejected: { label: "Rejected", tone: "error" },
  archived: { label: "Archived", tone: "pending" },
};

export const HYPOTHESIS_STATUSES = Object.keys(HYPOTHESIS_STATUS) as HypothesisStatus[];

export const EVIDENCE_ROLE: Record<EvidenceRole, string> = {
  support: "Supports",
  refute: "Refutes",
  context: "Context",
};

export const REVIEW_DECISION: Record<ReviewDecision, string> = {
  approved: "Accept",
  changes_requested: "Request changes",
  rejected: "Reject",
};

/** A recorded review, as the history shows it. */
export const REVIEW_OUTCOME: Record<ReviewDecision, string> = {
  approved: "Accepted",
  changes_requested: "Changes requested",
  rejected: "Rejected",
};

/** What review asks of a hypothesis (invariant I8), in the order the API checks it. */
export const REVIEW_REQUIREMENTS: { key: string; label: string }[] = [
  { key: "null_hypothesis", label: "A null hypothesis, or the reason none applies" },
  { key: "predicted_observation", label: "A predicted observation" },
  { key: "falsification_criterion", label: "At least one falsification criterion" },
  { key: "coverage_record", label: "A record of what was searched" },
  { key: "counterevidence_search", label: "A search for counter-evidence" },
];

export const TEXT_CHECK: Record<string, { label: string; tone: StatusTone }> = {
  mentioned_without_result: {
    label: "Mentioned in the papers, without a reported result",
    tone: "warning",
  },
  no_mention_found: { label: "No mention found in the searched papers", tone: "pending" },
};

/** A condition value of one side, as text; inferred and planned values say so. */
export function conditionValueText(value: ConditionValue | null | undefined): string {
  if (!value || value.source === "not_reported" || !value.value) return "not reported";
  const text = `${value.value}${value.unit ? ` ${value.unit}` : ""}`;
  if (value.source === "inferred") return `${text} (inferred)`;
  if (value.source === "planned") return `${text} (planned)`;
  if (value.source === "stated_elsewhere") return `${text} (stated elsewhere in the paper)`;
  return text;
}

/** What the analysis records about one side of an assessment. */
export interface SideSummary {
  type: string;
  id: string;
  label: string;
  paperId: string | null;
  paperTitle: string | null;
  paperVersionId: string | null;
  versionLabel: string | null;
  details: { label: string; value: string }[];
}

function text(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

/**
 * The side as the rules saw it when they analysed the pair. The assessment itself only names
 * the side's type and id; its label and paper are kept in the analysis.
 */
export function sideSummary(assessment: ConflictAssessment, letter: "a" | "b"): SideSummary {
  const ref = letter === "a" ? assessment.side_a : assessment.side_b;
  const sides = assessment.analysis["sides"];
  const raw =
    typeof sides === "object" && sides !== null
      ? ((sides as Record<string, unknown>)[letter] as Record<string, unknown> | undefined)
      : undefined;
  const side = raw ?? {};
  const details: { label: string; value: string }[] = [];
  const add = (label: string, value: unknown) => {
    const shown = Array.isArray(value)
      ? value.filter((item) => typeof item === "string").join(", ")
      : text(value);
    if (shown) details.push({ label, value: shown });
  };
  if (ref.type === "result") {
    add("Metric", side["metric"]);
    add("Method", side["subject"]);
    add(
      "Value",
      text(side["value_text"])
        ? `${String(side["value_text"])}${text(side["unit"]) ? ` ${String(side["unit"])}` : ""}`
        : null,
    );
    add("Value origin", text(side["value_origin"]) ? humanize(String(side["value_origin"])) : null);
  } else {
    add("Claim type", text(side["claim_type"]) ? humanize(String(side["claim_type"])) : null);
    add("Direction", side["stance"]);
    add("Names", side["entities"]);
    add("Qualifiers", side["qualifiers"]);
  }
  add("Review", text(side["review_status"]) ? humanize(String(side["review_status"])) : null);
  return {
    type: ref.type,
    id: ref.id,
    label: text(side["label"]) ?? `${humanize(ref.type)} ${ref.id}`,
    paperId: text(side["paper_id"]),
    paperTitle: text(side["paper_title"]),
    paperVersionId: text(side["paper_version_id"]),
    versionLabel: text(side["version_label"]),
    details,
  };
}

/** The type a reviewer gave, or else the type the rules proposed, with whose it is. */
export function shownType(
  assessment: ConflictAssessment,
): { type: ConflictType; decided: boolean } | null {
  if (assessment.conflict_type) return { type: assessment.conflict_type, decided: true };
  if (assessment.proposed_type) return { type: assessment.proposed_type, decided: false };
  return null;
}

/** Counter-evidence found by a search is stored as evidence with a note that says so. */
export function isCounterEvidence(item: HypothesisEvidence): boolean {
  return (item.note ?? "").startsWith("Counter-evidence");
}
