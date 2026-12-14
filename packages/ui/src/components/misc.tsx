import { LoaderCircle, type LucideIcon } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import { cn } from "../lib/cn";
import { initials } from "../lib/text";

export function Skeleton({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      aria-hidden="true"
      className={cn("animate-pulse rounded-md bg-surface-3/70", className)}
      {...props}
    />
  );
}

export interface SpinnerProps {
  className?: string;
  /** Read by screen readers; leave empty when the text beside the spinner says it. */
  label?: string;
}

export function Spinner({ className, label }: SpinnerProps) {
  return (
    <LoaderCircle
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={cn("size-4 animate-spin text-fg-subtle", className)}
    />
  );
}

export function Kbd({ className, ...props }: ComponentProps<"kbd">) {
  return (
    <kbd
      className={cn(
        "inline-flex h-5 min-w-5 items-center justify-center rounded border border-border bg-surface-2 px-1",
        "font-sans text-[0.6875rem] font-medium text-fg-subtle",
        className,
      )}
      {...props}
    />
  );
}

export function Separator({
  className,
  orientation = "horizontal",
}: {
  className?: string;
  orientation?: "horizontal" | "vertical";
}) {
  return (
    <div
      role="separator"
      aria-orientation={orientation}
      className={cn(
        "shrink-0 bg-border",
        orientation === "horizontal" ? "h-px w-full" : "h-full w-px",
        className,
      )}
    />
  );
}

export function Avatar({ name, className }: { name: string; className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-flex size-7 shrink-0 items-center justify-center rounded-full bg-accent-soft",
        "text-[0.6875rem] font-semibold text-accent-soft-fg",
        className,
      )}
    >
      {initials(name)}
    </span>
  );
}

export interface ProgressProps {
  /** 0 to 1. */
  value: number;
  label: string;
  className?: string;
  tone?: "accent" | "success" | "warning" | "danger";
}

const BAR: Record<NonNullable<ProgressProps["tone"]>, string> = {
  accent: "bg-accent",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
};

export function Progress({ value, label, className, tone = "accent" }: ProgressProps) {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(value) ? value : 0));
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(clamped * 100)}
      className={cn("h-1.5 w-full overflow-hidden rounded-full bg-surface-3", className)}
    >
      <div
        className={cn("h-full rounded-full transition-[width] duration-500", BAR[tone])}
        style={{ width: `${clamped * 100}%` }}
      />
    </div>
  );
}

export interface StatCardProps {
  label: string;
  value: ReactNode;
  /** One line under the value: what it counts, or how it changed. */
  hint?: ReactNode;
  icon?: LucideIcon;
  tone?: "accent" | "success" | "warning" | "danger" | "neutral";
  className?: string;
  /** Extra content under the hint, such as a progress bar or a link. */
  children?: ReactNode;
}

const ICON_TONE: Record<NonNullable<StatCardProps["tone"]>, string> = {
  accent: "bg-accent-soft text-accent-soft-fg",
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-danger-soft text-danger",
  neutral: "bg-surface-2 text-fg-muted",
};

/** A single figure with its label, for overview pages. */
export function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = "neutral",
  className,
  children,
}: StatCardProps) {
  return (
    <div
      className={cn(
        "flex flex-col gap-3 rounded-xl border border-border bg-surface p-4 shadow-card",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-3">
        <p className="m-0 text-[0.8125rem] font-medium text-fg-muted">{label}</p>
        {Icon ? (
          <span
            aria-hidden="true"
            className={cn(
              "inline-flex size-8 items-center justify-center rounded-lg",
              ICON_TONE[tone],
            )}
          >
            <Icon className="size-4" />
          </span>
        ) : null}
      </div>
      <div>
        <p className="m-0 text-2xl font-semibold tracking-tight text-fg">{value}</p>
        {hint ? <p className="m-0 mt-0.5 text-xs text-fg-subtle">{hint}</p> : null}
      </div>
      {children}
    </div>
  );
}
