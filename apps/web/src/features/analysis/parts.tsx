import { Card, CardDescription, CardFooter, CardHeader, cn } from "@research/ui";
import { ArrowLeft, ChevronRight, Plus, type LucideIcon } from "lucide-react";
import { useId, type ReactNode } from "react";
import { Link } from "react-router";

/** A link back to the list a page belongs to. */
export function BackLink({ to, children }: { to: string; children: string }) {
  return (
    <Link
      to={to}
      className="inline-flex w-fit items-center gap-1.5 text-[0.8125rem] font-medium text-fg-muted hover:text-fg hover:no-underline"
    >
      <ArrowLeft aria-hidden="true" className="size-4" />
      {children}
    </Link>
  );
}

/** The title of a page inside a project, with what it is about and its main actions. */
export function SectionHeader({
  id,
  title,
  description,
  actions,
}: {
  id: string;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0 flex-1">
        <h2 id={id} className="m-0 text-lg font-semibold tracking-tight break-words text-fg">
          {title}
        </h2>
        {description ? (
          <p className="m-0 mt-1 max-w-[80ch] text-[0.8125rem] text-fg-muted">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

/**
 * A titled card that is a region named by its heading. The heading is an h3, under the h2 of
 * the page, so the outline of the page stays in order.
 */
export function Section({
  title,
  icon: Icon,
  description,
  actions,
  footer,
  children,
  className,
  flush = false,
  tone = "default",
}: {
  title: ReactNode;
  icon?: LucideIcon;
  description?: ReactNode;
  actions?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
  className?: string;
  /** Removes the body padding, for a table or a list that runs edge to edge. */
  flush?: boolean;
  /** "notice" draws attention to what the section discloses. */
  tone?: "default" | "notice";
}) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className={cn("min-w-0", className)}>
      <Card className={cn(tone === "notice" && "border-info/35")}>
        <CardHeader className={cn(tone === "notice" && "bg-info-soft/60")}>
          <div className="min-w-0">
            <h3
              id={headingId}
              className="m-0 flex items-center gap-2 text-[0.9375rem] leading-6 font-semibold text-fg"
            >
              {Icon ? (
                <Icon
                  aria-hidden="true"
                  className={cn(
                    "size-4 shrink-0",
                    tone === "notice" ? "text-info" : "text-fg-subtle",
                  )}
                />
              ) : null}
              {title}
            </h3>
            {description ? <CardDescription>{description}</CardDescription> : null}
          </div>
          {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
        </CardHeader>
        <div className={flush ? undefined : "px-5 py-4"}>{children}</div>
        {footer ? <CardFooter className="block">{footer}</CardFooter> : null}
      </Card>
    </section>
  );
}

/** A form or detail that opens in place. The summary text is what a person clicks. */
export function Disclosure({
  summary,
  icon: Icon = Plus,
  children,
  className,
}: {
  summary: string;
  icon?: LucideIcon;
  children: ReactNode;
  className?: string;
}) {
  return (
    <details
      className={cn(
        "group/disclosure rounded-lg border border-border bg-surface open:shadow-card",
        className,
      )}
    >
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-lg px-4 py-2.5 text-[0.8125rem] font-medium text-fg select-none hover:bg-surface-2/60 group-open/disclosure:rounded-b-none group-open/disclosure:border-b group-open/disclosure:border-border [&::-webkit-details-marker]:hidden">
        <Icon aria-hidden="true" className="size-4 shrink-0 text-accent" />
        {summary}
        <ChevronRight
          aria-hidden="true"
          className="ml-auto size-4 shrink-0 text-fg-subtle transition-transform group-open/disclosure:rotate-90"
        />
      </summary>
      <div className="px-4 py-4">{children}</div>
    </details>
  );
}

/** Labelled facts, one per row; "stacked" puts each label above its value, for narrow columns. */
export function Facts({
  children,
  stacked = false,
  className,
  ...props
}: {
  children: ReactNode;
  stacked?: boolean;
  className?: string;
  "aria-label"?: string;
}) {
  return (
    <dl
      className={cn(
        "m-0 divide-y divide-border",
        !stacked && "sm:[&>div]:grid-cols-[11rem_minmax(0,1fr)] sm:[&>div]:gap-4",
        className,
      )}
      {...props}
    >
      {children}
    </dl>
  );
}

export function Fact({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="grid gap-0.5 py-2.5 first:pt-0 last:pb-0">
      <dt className="text-[0.8125rem] text-fg-muted">{label}</dt>
      <dd className="m-0 min-w-0 text-[0.8125rem] break-words text-fg">{children}</dd>
    </div>
  );
}

/** A quoted passage of a paper. */
export function Passage({ children }: { children: ReactNode }) {
  return (
    <blockquote className="m-0 rounded-r-md border-l-2 border-accent/60 bg-surface-2/70 py-2 pr-3 pl-3 text-[0.8125rem] leading-relaxed break-words text-fg">
      {children}
    </blockquote>
  );
}

/** A small square with an icon, at the start of a list row. */
export function IconTile({
  icon: Icon,
  tone = "accent",
}: {
  icon: LucideIcon;
  tone?: "accent" | "neutral" | "warning" | "success" | "danger" | "info";
}) {
  const tones = {
    accent: "bg-accent-soft text-accent-soft-fg",
    neutral: "bg-surface-2 text-fg-subtle",
    warning: "bg-warning-soft text-warning",
    success: "bg-success-soft text-success",
    danger: "bg-danger-soft text-danger",
    info: "bg-info-soft text-info",
  };
  return (
    <span
      aria-hidden="true"
      className={cn(
        "mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-lg",
        tones[tone],
      )}
    >
      <Icon className="size-4" />
    </span>
  );
}

/** Quiet text beside badges and links. */
export function Meta({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cn("text-xs text-fg-subtle", className)}>{children}</span>;
}
