import type { ReactNode } from "react";

interface PageHeaderProps {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  /** Shown above the title, for example a link back to the paper or the project. */
  context?: ReactNode;
}

export function PageHeader({ title, description, actions, context }: PageHeaderProps) {
  return (
    <header className="page-header">
      <div className="page-header__text">
        {context ? <div className="page-header__context">{context}</div> : null}
        <h1>{title}</h1>
        {description ? <p className="page-header__description">{description}</p> : null}
      </div>
      {actions ? <div className="page-header__actions">{actions}</div> : null}
    </header>
  );
}
