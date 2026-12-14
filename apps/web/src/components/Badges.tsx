import type { IngestionState, Paper, ReviewStatus } from "@research/api-client";
import { Badge, StatusBadge } from "@research/ui";
import { TriangleAlert } from "lucide-react";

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

/** A paper's retraction or correction, in warning colours with an icon and its name. */
export function RetractionTag({ status }: { status: Paper["retraction_status"] }) {
  const label = RETRACTION[status];
  return label ? (
    <Badge tone={status === "corrected" ? "info" : "warning"} className="align-middle">
      <TriangleAlert aria-hidden="true" />
      {label}
    </Badge>
  ) : null;
}
