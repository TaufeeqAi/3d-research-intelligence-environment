import type { ReactNode } from "react";

interface PageHeaderProps {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  /** Shown above the title, for example a link back to the paper or the project. */
  context?: ReactNode;
  /** Badges or facts shown beside the title. */
  meta?: ReactNode;
}

export function PageHeader({ title, description, actions, context, meta }: PageHeaderProps) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0 flex-1">
        {context ? (
          <div className="mb-1.5 text-[0.8125rem] text-fg-muted [&_a]:text-fg-muted [&_a:hover]:text-fg">
            {context}
          </div>
        ) : null}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h1 className="min-w-0 break-words">{title}</h1>
          {meta ? <div className="flex flex-wrap items-center gap-1.5">{meta}</div> : null}
        </div>
        {description ? (
          <p className="m-0 mt-1.5 max-w-[80ch] text-[0.875rem] text-fg-muted">{description}</p>
        ) : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}
