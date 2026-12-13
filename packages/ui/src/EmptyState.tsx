import type { ReactNode } from "react";

export interface EmptyStateProps {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}

export function EmptyState({ title, children, action }: EmptyStateProps) {
  return (
    <div className="ri-empty">
      <p className="ri-empty__title">{title}</p>
      {children ? <div className="ri-empty__text">{children}</div> : null}
      {action ? <div className="ri-empty__action">{action}</div> : null}
    </div>
  );
}
