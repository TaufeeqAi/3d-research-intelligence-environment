import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps, ReactNode } from "react";

import { cn } from "../lib/cn";

const badgeVariants = cva(
  [
    "inline-flex max-w-full items-center gap-1.5 whitespace-nowrap rounded-md border px-1.5 py-0.5",
    "text-xs font-medium leading-4 [&_svg]:size-3 [&_svg]:shrink-0",
  ],
  {
    variants: {
      tone: {
        neutral: "border-border bg-surface-2 text-fg-muted",
        accent: "border-transparent bg-accent-soft text-accent-soft-fg",
        success: "border-transparent bg-success-soft text-success",
        warning: "border-transparent bg-warning-soft text-warning",
        danger: "border-transparent bg-danger-soft text-danger",
        info: "border-transparent bg-info-soft text-info",
        outline: "border-border bg-transparent text-fg-muted",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

export type BadgeTone = NonNullable<VariantProps<typeof badgeVariants>["tone"]>;

export type BadgeProps = ComponentProps<"span"> & {
  tone?: BadgeTone;
  /** A small dot before the text, in the tone's colour. */
  dot?: boolean;
};

export function Badge({ className, tone, dot = false, children, ...props }: BadgeProps) {
  return (
    <span data-slot="badge" className={cn(badgeVariants({ tone }), className)} {...props}>
      {dot ? <span aria-hidden="true" className="size-1.5 rounded-full bg-current" /> : null}
      {children}
    </span>
  );
}

export type StatusTone = "ok" | "warning" | "error" | "pending";

const STATUS: Record<StatusTone, { label: string; tone: BadgeTone }> = {
  ok: { label: "OK", tone: "success" },
  warning: { label: "Warning", tone: "warning" },
  error: { label: "Error", tone: "danger" },
  pending: { label: "Checking", tone: "neutral" },
};

export interface StatusBadgeProps {
  tone: StatusTone;
  children?: ReactNode;
  className?: string;
}

/** Colour is never the only signal: the tone is also written out as text. */
export function StatusBadge({ tone, children, className }: StatusBadgeProps) {
  return (
    <Badge tone={STATUS[tone].tone} dot data-tone={tone} className={className}>
      {children ?? STATUS[tone].label}
    </Badge>
  );
}
