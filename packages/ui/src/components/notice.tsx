import { CircleAlert, CircleCheck, Info, TriangleAlert, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "../lib/cn";

export type NoticeTone = "info" | "warning" | "error" | "success";

const TONES: Record<NoticeTone, { icon: LucideIcon; box: string; icon_colour: string }> = {
  info: { icon: Info, box: "border-info/25 bg-info-soft", icon_colour: "text-info" },
  success: {
    icon: CircleCheck,
    box: "border-success/25 bg-success-soft",
    icon_colour: "text-success",
  },
  warning: {
    icon: TriangleAlert,
    box: "border-warning/30 bg-warning-soft",
    icon_colour: "text-warning",
  },
  error: { icon: CircleAlert, box: "border-danger/30 bg-danger-soft", icon_colour: "text-danger" },
};

export interface NoticeProps {
  tone?: NoticeTone;
  title?: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
  className?: string;
}

/**
 * A message about the page's state. Errors are announced at once (role="alert"); other tones
 * politely (role="status").
 */
export function Notice({ tone = "info", title, children, actions, className }: NoticeProps) {
  const { icon: Icon, box, icon_colour } = TONES[tone];
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      data-tone={tone}
      className={cn("flex items-start gap-3 rounded-lg border px-4 py-3 text-sm", box, className)}
    >
      <Icon aria-hidden="true" className={cn("mt-0.5 size-4 shrink-0", icon_colour)} />
      <div className="min-w-0 flex-1">
        {title ? <p className="m-0 font-semibold text-fg">{title}</p> : null}
        {children ? (
          <div
            className={cn("text-fg-muted [&>*:first-child]:mt-0 [&>*:last-child]:mb-0", {
              "mt-0.5": Boolean(title),
            })}
          >
            {children}
          </div>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
    </div>
  );
}
