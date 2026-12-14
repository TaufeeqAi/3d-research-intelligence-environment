import { FileSearch } from "lucide-react";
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
    <Link
      to={to}
      className="inline-flex items-center gap-1 text-[0.8125rem] font-medium whitespace-nowrap"
    >
      <FileSearch aria-hidden="true" className="size-3.5 shrink-0" />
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
  if (spanIds.length === 0) {
    return <span className="text-xs text-fg-subtle">No evidence span</span>;
  }
  if (spanIds.length === 1) {
    return <EvidenceLink workspaceId={workspaceId} spanId={spanIds[0]!} versionId={versionId} />;
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
      {spanIds.map((spanId, index) => (
        <EvidenceLink key={spanId} workspaceId={workspaceId} spanId={spanId} versionId={versionId}>
          {`Evidence ${index + 1}`}
        </EvidenceLink>
      ))}
    </span>
  );
}
