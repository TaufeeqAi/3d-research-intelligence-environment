import { useQuery } from "@tanstack/react-query";
import { Link, useParams, useSearchParams } from "react-router";

import { RetractionTag } from "../../components/Badges";
import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { identifierText } from "../../lib/format";
import { paths } from "../../routes";
import { useApi } from "../../session";
import {
  CitationsTab,
  ClaimsTab,
  OverviewTab,
  QuestionsTab,
  RelationshipsTab,
  ResultsTab,
} from "./PaperTabs";

const PAPER_TABS = [
  { id: "overview", label: "Overview" },
  { id: "claims", label: "Claims" },
  { id: "results", label: "Results" },
  { id: "questions", label: "Research questions" },
  { id: "relationships", label: "Methods, datasets and metrics" },
  { id: "citations", label: "Citations" },
] as const;

export function PaperPage() {
  const { workspaceId = "", paperId = "" } = useParams();
  const [params] = useSearchParams();
  const api = useApi();
  const paper = useQuery({
    queryKey: ["w", workspaceId, "paper", paperId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/papers/{paper_id}", {
          params: { path: { workspace_id: workspaceId, paper_id: paperId } },
        }),
      ),
  });
  const versions = useQuery({
    queryKey: ["w", workspaceId, "paper", paperId, "versions"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/papers/{paper_id}/versions", {
          params: { path: { workspace_id: workspaceId, paper_id: paperId } },
        }),
      ),
  });
  const items = versions.data?.items ?? [];
  const versionId = params.get("version") ?? items[items.length - 1]?.id ?? null;
  const tab = PAPER_TABS.find((t) => t.id === params.get("tab"))?.id ?? "overview";

  return (
    <QueryState query={paper} what="paper">
      {(found) => (
        <div className="stack">
          <PageHeader
            context={<Link to={paths.library(workspaceId)}>Library</Link>}
            title={
              <>
                {found.title} <RetractionTag status={found.retraction_status} />
              </>
            }
            description={
              [identifierText(found), found.venue, found.year].filter(Boolean).join(" · ") ||
              undefined
            }
            actions={
              versionId ? (
                <Link className="button button--primary" to={paths.reader(workspaceId, versionId)}>
                  Read the PDF
                </Link>
              ) : null
            }
          />
          {items.length > 1 ? (
            <nav aria-label="Versions" className="chips">
              {items.map((version) => (
                <Link
                  key={version.id}
                  to={paths.paper(workspaceId, paperId, { version: version.id, tab })}
                  aria-current={version.id === versionId ? "page" : undefined}
                  className="chip"
                >
                  {version.version_label}
                </Link>
              ))}
            </nav>
          ) : null}
          <nav aria-label="Paper sections" className="tabs">
            {PAPER_TABS.map((t) => (
              <Link
                key={t.id}
                to={paths.paper(workspaceId, paperId, {
                  version: params.get("version") ?? undefined,
                  tab: t.id === "overview" ? undefined : t.id,
                })}
                aria-current={t.id === tab ? "page" : undefined}
              >
                {t.label}
              </Link>
            ))}
          </nav>
          {versionId === null ? (
            <p className="muted">This paper has no version yet.</p>
          ) : tab === "overview" ? (
            <OverviewTab
              workspaceId={workspaceId}
              paperId={paperId}
              versionId={versionId}
              versions={items}
            />
          ) : tab === "claims" ? (
            <ClaimsTab workspaceId={workspaceId} versionId={versionId} />
          ) : tab === "results" ? (
            <ResultsTab workspaceId={workspaceId} versionId={versionId} />
          ) : tab === "questions" ? (
            <QuestionsTab workspaceId={workspaceId} versionId={versionId} />
          ) : tab === "relationships" ? (
            <RelationshipsTab workspaceId={workspaceId} versionId={versionId} />
          ) : (
            <CitationsTab workspaceId={workspaceId} paperId={paperId} versionId={versionId} />
          )}
        </div>
      )}
    </QueryState>
  );
}
