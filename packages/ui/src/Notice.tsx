import type { ReactNode } from "react";

export type NoticeTone = "info" | "warning" | "error" | "success";

export interface NoticeProps {
  tone?: NoticeTone;
  title?: string;
  children?: ReactNode;
  actions?: ReactNode;
}

/**
 * A message about the page's state. Errors are announced at once (role="alert"); other tones
 * politely (role="status").
 */
export function Notice({ tone = "info", title, children, actions }: NoticeProps) {
  return (
    <div className={`ri-notice ri-notice--${tone}`} role={tone === "error" ? "alert" : "status"}>
      <div className="ri-notice__body">
        {title ? <p className="ri-notice__title">{title}</p> : null}
        {children ? <div className="ri-notice__text">{children}</div> : null}
      </div>
      {actions ? <div className="ri-notice__actions">{actions}</div> : null}
    </div>
  );
}
