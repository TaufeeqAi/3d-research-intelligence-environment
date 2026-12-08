import type { ReactNode } from "react";

export type StatusTone = "ok" | "warning" | "error" | "pending";

const TONE_LABEL: Record<StatusTone, string> = {
  ok: "OK",
  warning: "Warning",
  error: "Error",
  pending: "Checking",
};

export interface StatusBadgeProps {
  tone: StatusTone;
  children?: ReactNode;
}

/** Colour is never the only signal: the tone is also written out as text. */
export function StatusBadge({ tone, children }: StatusBadgeProps) {
  return (
    <span className={`ri-badge ri-badge--${tone}`} data-tone={tone}>
      <span className="ri-badge__dot" aria-hidden="true" />
      {children ?? TONE_LABEL[tone]}
    </span>
  );
}
