import { Link } from "react-router";

import { paths } from "../routes";

interface EvidenceLinkProps {
  workspaceId: string;
  spanId: string;
  /** The paper version of the span, when known; otherwise it is looked up on the way. */
  versionId?: string | null;
  children?: string;
}

/** Opens the PDF at the highlighted span in one action (product requirements, A5). */
export function EvidenceLink({ workspaceId, spanId, versionId, children }: EvidenceLinkProps) {
  const to = versionId
    ? paths.reader(workspaceId, versionId, { span: spanId })
    : paths.evidence(workspaceId, spanId);
  return (
    <Link className="evidence-link" to={to}>
      {children ?? "Open in PDF"}
    </Link>
  );
}

interface EvidenceLinksProps {
  workspaceId: string;
  spanIds: readonly string[];
  versionId?: string | null;
}

/** One link per evidence span: "Open in PDF", or "Evidence 1", "Evidence 2"… for several. */
export function EvidenceLinks({ workspaceId, spanIds, versionId }: EvidenceLinksProps) {
  if (spanIds.length === 0) return <span className="muted">No evidence span</span>;
  if (spanIds.length === 1) {
    return <EvidenceLink workspaceId={workspaceId} spanId={spanIds[0]!} versionId={versionId} />;
  }
  return (
    <span className="evidence-links">
      {spanIds.map((spanId, index) => (
        <EvidenceLink key={spanId} workspaceId={workspaceId} spanId={spanId} versionId={versionId}>
          {`Evidence ${index + 1}`}
        </EvidenceLink>
      ))}
    </span>
  );
}
