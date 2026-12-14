import { Inbox, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "../lib/cn";

export interface EmptyStateProps {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  icon?: LucideIcon;
  className?: string;
  /** A smaller version for use inside a card or a table. */
  compact?: boolean;
}

/** Says what is missing and, when there is one, offers the next step. */
export function EmptyState({
  title,
  children,
  action,
  icon: Icon = Inbox,
  className,
  compact = false,
}: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center rounded-xl border border-dashed border-border-strong/70 text-center",
        compact ? "px-4 py-6" : "px-6 py-12",
        className,
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "mb-3 inline-flex items-center justify-center rounded-full bg-surface-2 text-fg-subtle",
          compact ? "size-9" : "size-11",
        )}
      >
        <Icon className={compact ? "size-4" : "size-5"} />
      </span>
      <p className="m-0 font-semibold text-fg">{title}</p>
      {children ? (
        <div className="mt-1 max-w-md text-[0.8125rem] text-fg-muted [&>p]:m-0">{children}</div>
      ) : null}
      {action ? <div className="mt-4 flex flex-wrap justify-center gap-2">{action}</div> : null}
    </div>
  );
}
