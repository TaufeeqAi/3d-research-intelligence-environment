import type { IngestionState, Paper, ReviewStatus } from "@research/api-client";
import { StatusBadge } from "@research/ui";

import { INGESTION_STATE, REVIEW_STATUS } from "../lib/format";

export function ReviewBadge({ status }: { status: ReviewStatus }) {
  const { label, tone } = REVIEW_STATUS[status];
  return <StatusBadge tone={tone}>{label}</StatusBadge>;
}

export function IngestionBadge({ state }: { state: IngestionState }) {
  const { label, tone } = INGESTION_STATE[state];
  return <StatusBadge tone={tone}>{label}</StatusBadge>;
}

const RETRACTION: Partial<Record<Paper["retraction_status"], string>> = {
  retracted: "Retracted",
  expression_of_concern: "Expression of concern",
  corrected: "Corrected",
};

export function RetractionTag({ status }: { status: Paper["retraction_status"] }) {
  const label = RETRACTION[status];
  return label ? <span className="tag tag--warning">{label}</span> : null;
}
