import { Badge, Button, cn, Skeleton } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import {
  BookOpen,
  FileText,
  Gauge,
  GitFork,
  CircleHelp,
  LayoutList,
  Quote,
  type LucideIcon,
} from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";

import { RetractionTag } from "../../components/Badges";
import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { humanize } from "../../lib/format";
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

const PAPER_TABS: readonly { id: string; label: string; icon: LucideIcon }[] = [
  { id: "overview", label: "Overview", icon: LayoutList },
  { id: "claims", label: "Claims", icon: Quote },
  { id: "results", label: "Results", icon: Gauge },
  { id: "questions", label: "Research questions", icon: CircleHelp },
  { id: "relationships", label: "Methods, datasets and metrics", icon: GitFork },
  { id: "citations", label: "Citations", icon: FileText },
];

/** "arXiv 2301.04104", "DOI 10.1000/x": each identifier of a paper on its own. */
function identifierLabels(identifiers: { scheme: string; value: string }[]): string[] {
  return identifiers.map((identifier) =>
    identifier.scheme === "arxiv_id"
      ? `arXiv ${identifier.value}`
      : identifier.scheme === "doi"
        ? `DOI ${identifier.value}`
        : identifier.value,
  );
}

function PaperSkeleton() {
  return (
    <div aria-busy="true" className="grid gap-4">
      <p className="sr-only">Loading paper…</p>
      <Skeleton className="h-4 w-24" />
      <Skeleton className="h-8 w-3/4" />
      <Skeleton className="h-5 w-1/2" />
      <Skeleton className="mt-4 h-10 w-full" />
    </div>
  );
}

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

  if (paper.isPending) return <PaperSkeleton />;

  return (
    <QueryState query={paper} what="paper">
      {(found) => (
        <div className="grid gap-6">
          <PageHeader
            context={<Link to={paths.library(workspaceId)}>Library</Link>}
            title={found.title}
            meta={<RetractionTag status={found.retraction_status} />}
            description={
              <span className="mt-1 flex flex-wrap items-center gap-1.5">
                {found.year ? <Badge tone="outline">{found.year}</Badge> : null}
                {found.venue ? <Badge tone="outline">{found.venue}</Badge> : null}
                <Badge tone="neutral" className="capitalize">
                  {humanize(found.publication_type)}
                </Badge>
                {identifierLabels(found.identifiers).map((label) => (
                  <Badge key={label} tone="accent" className="font-mono">
                    {label}
                  </Badge>
                ))}
              </span>
            }
            actions={
              versionId ? (
                <Button asChild variant="primary">
                  <Link to={paths.reader(workspaceId, versionId)}>
                    <BookOpen />
                    Read the PDF
                  </Link>
                </Button>
              ) : null
            }
          />
          {items.length > 1 ? (
            <nav aria-label="Versions" className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium text-fg-subtle">Version</span>
              {items.map((version) => {
                const current = version.id === versionId;
                return (
                  <Link
                    key={version.id}
                    to={paths.paper(workspaceId, paperId, { version: version.id, tab })}
                    aria-current={current ? "page" : undefined}
                    className={cn(
                      "inline-flex h-7 items-center rounded-full border px-3 text-[0.8125rem] font-medium no-underline hover:no-underline",
                      current
                        ? "border-accent/40 bg-accent-soft text-accent-soft-fg"
                        : "border-border bg-surface text-fg-muted hover:bg-surface-2 hover:text-fg",
                    )}
                  >
                    {version.version_label}
                  </Link>
                );
              })}
            </nav>
          ) : null}
          <nav
            aria-label="Paper sections"
            className="-mt-2 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-border"
          >
            {PAPER_TABS.map((t) => {
              const current = t.id === tab;
              return (
                <Link
                  key={t.id}
                  to={paths.paper(workspaceId, paperId, {
                    version: params.get("version") ?? undefined,
                    tab: t.id === "overview" ? undefined : t.id,
                  })}
                  aria-current={current ? "page" : undefined}
                  className={cn(
                    "-mb-px inline-flex shrink-0 items-center gap-2 border-b-2 px-3 py-2.5 text-[0.8125rem] font-medium whitespace-nowrap no-underline hover:no-underline",
                    current
                      ? "border-accent text-fg"
                      : "border-transparent text-fg-muted hover:border-border-strong hover:text-fg",
                  )}
                >
                  <t.icon
                    aria-hidden="true"
                    className={cn("size-4", current ? "text-accent" : "text-fg-subtle")}
                  />
                  {t.label}
                </Link>
              );
            })}
          </nav>
          {versionId === null ? (
            <p className="m-0 text-fg-muted">This paper has no version yet.</p>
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
