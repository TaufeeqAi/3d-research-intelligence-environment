import { useId, type ReactNode } from "react";

export interface PanelProps {
  title: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
}

export function Panel({ title, description, actions, children }: PanelProps) {
  const headingId = useId();
  return (
    <section className="ri-panel" aria-labelledby={headingId}>
      <header className="ri-panel__header">
        <div>
          <h2 id={headingId} className="ri-panel__title">
            {title}
          </h2>
          {description ? <p className="ri-panel__description">{description}</p> : null}
        </div>
        {actions ? <div className="ri-panel__actions">{actions}</div> : null}
      </header>
      <div className="ri-panel__body">{children}</div>
    </section>
  );
}
