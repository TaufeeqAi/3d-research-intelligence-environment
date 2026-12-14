import type { IngestionState, WorkspaceOverview } from "@research/api-client";
import {
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Progress,
  Skeleton,
  StatCard,
} from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  Boxes,
  CircleCheck,
  ClipboardCheck,
  FileText,
  FolderOpen,
  FolderPlus,
  GitCompareArrows,
  Library,
  Lightbulb,
  Network,
  TriangleAlert,
  Upload,
} from "lucide-react";
import type { ReactNode } from "react";
import { Link, useParams } from "react-router";

import { IngestionBadge } from "../../components/Badges";
import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { unwrap } from "../../lib/api";
import { formatCount, formatRelative, identifierText, plural } from "../../lib/format";
import { useCan, useVersionNames, useWorkspace } from "../../lib/hooks";
import { paths } from "../../routes";
import { useApi } from "../../session";
import { useProjects } from "../projects/hooks";

type Counts = Partial<Record<string, number>>;

function sum(counts: Counts, keys?: readonly string[]): number {
  const entries = keys ? keys.map((key) => counts[key] ?? 0) : Object.values(counts);
  return entries.reduce<number>((total, value) => total + (value ?? 0), 0);
}

/** The stages of ingestion as the overview groups them, in the order the bar shows them. */
const INGESTION_GROUPS: {
  key: string;
  label: string;
  states: IngestionState[];
  colour: string;
}[] = [
  { key: "completed", label: "Completed", states: ["COMPLETED"], colour: "bg-success" },
  {
    key: "running",
    label: "In progress",
    states: ["VALIDATING", "PARSING", "EXTRACTING", "VERIFYING", "PERSISTING", "INDEXING"],
    colour: "bg-accent",
  },
  {
    key: "queued",
    label: "Queued",
    states: ["UPLOADED", "RETRY_PENDING"],
    colour: "bg-fg-subtle/45",
  },
  { key: "review", label: "Needs review", states: ["NEEDS_REVIEW"], colour: "bg-warning" },
  { key: "failed", label: "Failed", states: ["FAILED"], colour: "bg-danger" },
  { key: "cancelled", label: "Cancelled", states: ["CANCELLED"], colour: "bg-border-strong" },
];

const ACTIVE_STATES = [...INGESTION_GROUPS[1]!.states, ...INGESTION_GROUPS[2]!.states];

function useOverview(workspaceId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "overview"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/overview", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    // Follow ingestion while papers are still moving through it.
    refetchInterval: (query) =>
      query.state.data && sum(query.state.data.ingestion, ACTIVE_STATES) > 0 ? 4000 : false,
  });
}

function KpiRow({ workspaceId, data }: { workspaceId: string; data: WorkspaceOverview }) {
  const jobs = sum(data.ingestion);
  const completed = data.ingestion.COMPLETED ?? 0;
  const claims = sum(data.claims);
  const claimsWaiting = data.claims.proposed ?? 0;
  const openConflicts = sum(data.conflicts, ["candidate", "under_review"]);
  const decided = sum(data.conflicts, ["assessed", "dismissed"]);
  const hypotheses = sum(data.hypotheses);
  const inReview = sum(data.hypotheses, ["proposed", "under_review"]);

  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
      <StatCard
        label="Papers"
        value={formatCount(data.papers)}
        hint={plural(data.paper_versions, "version")}
        icon={Library}
        tone="accent"
      >
        <Link to={paths.library(workspaceId)} className="text-xs font-medium">
          Open the library
        </Link>
      </StatCard>
      <StatCard
        label="Processed"
        value={jobs ? `${Math.round((completed / jobs) * 100)}%` : "—"}
        hint={jobs ? `${completed} of ${plural(jobs, "paper")}` : "Nothing uploaded yet"}
        icon={CircleCheck}
        tone="success"
      >
        <Progress value={jobs ? completed / jobs : 0} label="Papers processed" tone="success" />
      </StatCard>
      <StatCard
        label="Claims to review"
        value={formatCount(claimsWaiting)}
        hint={`of ${plural(claims, "extracted claim")}`}
        icon={ClipboardCheck}
        tone={claimsWaiting ? "warning" : "neutral"}
      >
        <Link to={paths.review(workspaceId)} className="text-xs font-medium">
          Open the review queue
        </Link>
      </StatCard>
      <StatCard
        label="Open conflicts"
        value={formatCount(openConflicts)}
        hint={decided ? `${decided} decided` : "None decided yet"}
        icon={GitCompareArrows}
        tone={openConflicts ? "danger" : "neutral"}
      />
      <StatCard
        label="Hypotheses"
        value={formatCount(hypotheses)}
        hint={inReview ? `${inReview} awaiting review` : "None awaiting review"}
        icon={Lightbulb}
        tone="neutral"
      />
    </div>
  );
}

function IngestionCard({ workspaceId, data }: { workspaceId: string; data: WorkspaceOverview }) {
  const total = sum(data.ingestion);
  const groups = INGESTION_GROUPS.map((group) => ({
    ...group,
    count: sum(data.ingestion, group.states),
  })).filter((group) => group.count > 0);
  const active = sum(data.ingestion, ACTIVE_STATES);
  const summary = groups.map((group) => `${group.label}: ${group.count}`).join(", ");

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Ingestion</CardTitle>
          <CardDescription>
            {total === 0
              ? "No papers have been uploaded yet."
              : active > 0
                ? `${plural(active, "paper")} still being processed. This view updates by itself.`
                : "Every uploaded paper has finished processing."}
          </CardDescription>
        </div>
        <Button asChild variant="secondary" size="sm">
          <Link to={paths.ingestion(workspaceId)}>
            View jobs
            <ArrowRight />
          </Link>
        </Button>
      </CardHeader>
      <CardContent>
        {total === 0 ? (
          <EmptyState title="Nothing to process" icon={Upload} compact>
            <p>Upload PDFs in the library; each one is parsed, extracted and indexed here.</p>
          </EmptyState>
        ) : (
          <>
            <div
              role="img"
              aria-label={`Ingestion of ${plural(total, "paper")}. ${summary}.`}
              className="flex h-2 w-full gap-0.5 overflow-hidden rounded-full"
            >
              {groups.map((group) => (
                <div
                  key={group.key}
                  className={`h-full rounded-full ${group.colour}`}
                  style={{ width: `${(group.count / total) * 100}%` }}
                />
              ))}
            </div>
            <dl className="m-0 mt-4 grid grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-3 lg:grid-cols-6">
              {groups.map((group) => (
                <div key={group.key} className="min-w-0">
                  <dt className="flex items-center gap-1.5 text-xs text-fg-muted">
                    <span
                      aria-hidden="true"
                      className={`size-2 shrink-0 rounded-full ${group.colour}`}
                    />
                    {group.label}
                  </dt>
                  <dd className="m-0 mt-0.5 text-sm font-semibold text-fg">
                    {group.count}
                    <span className="ml-1 text-xs font-normal text-fg-subtle">
                      {Math.round((group.count / total) * 100)}%
                    </span>
                  </dd>
                </div>
              ))}
            </dl>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function RecentPapers({ workspaceId }: { workspaceId: string }) {
  const api = useApi();
  const papers = useQuery({
    queryKey: ["w", workspaceId, "papers", "recent"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/papers", {
          params: { path: { workspace_id: workspaceId }, query: { limit: 6 } },
        }),
      ),
  });

  return (
    <Card className="flex flex-col">
      <CardHeader>
        <div>
          <CardTitle>Recently added papers</CardTitle>
          <CardDescription>The newest papers in the library.</CardDescription>
        </div>
        <Button asChild variant="ghost" size="sm">
          <Link to={paths.library(workspaceId)}>
            All papers
            <ArrowRight />
          </Link>
        </Button>
      </CardHeader>
      {papers.isPending ? (
        <div className="grid gap-3 px-5 py-4">
          {Array.from({ length: 4 }, (_, index) => (
            <Skeleton key={index} className="h-10" />
          ))}
        </div>
      ) : !papers.data || papers.data.items.length === 0 ? (
        <CardContent>
          <EmptyState title="No papers yet" icon={FileText} compact>
            <p>Upload PDFs to build the library.</p>
          </EmptyState>
        </CardContent>
      ) : (
        <ul className="m-0 list-none divide-y divide-border p-0">
          {papers.data.items.map((paper) => (
            <li key={paper.id} className="flex items-start gap-3 px-5 py-3">
              <span
                aria-hidden="true"
                className="mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-fg-subtle"
              >
                <FileText className="size-4" />
              </span>
              <div className="min-w-0 flex-1">
                <Link
                  to={paths.paper(workspaceId, paper.id)}
                  className="line-clamp-1 font-medium text-fg hover:text-accent hover:no-underline"
                >
                  {paper.title}
                </Link>
                <p className="m-0 truncate text-xs text-fg-subtle">
                  {[paper.year, identifierText(paper)].filter(Boolean).join(" · ") ||
                    "No identifiers"}
                </p>
              </div>
              <span className="shrink-0 text-xs text-fg-subtle">
                {formatRelative(paper.created_at)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function RecentActivity({ workspaceId }: { workspaceId: string }) {
  const api = useApi();
  const jobs = useQuery({
    queryKey: ["w", workspaceId, "jobs", "recent"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/ingestion-jobs", {
          params: { path: { workspace_id: workspaceId }, query: { limit: 6 } },
        }),
      ),
    refetchInterval: 5000,
  });
  const names = useVersionNames(
    workspaceId,
    (jobs.data?.items ?? []).map((job) => job.paper_version_id),
  );

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Latest ingestion</CardTitle>
          <CardDescription>The most recent jobs and where each one is.</CardDescription>
        </div>
      </CardHeader>
      {jobs.isPending ? (
        <div className="grid gap-3 px-5 py-4">
          {Array.from({ length: 4 }, (_, index) => (
            <Skeleton key={index} className="h-8" />
          ))}
        </div>
      ) : !jobs.data || jobs.data.items.length === 0 ? (
        <CardContent>
          <p className="m-0 text-[0.8125rem] text-fg-muted">No ingestion jobs yet.</p>
        </CardContent>
      ) : (
        <ul className="m-0 list-none divide-y divide-border p-0">
          {jobs.data.items.map((job) => {
            const version = names.data?.get(job.paper_version_id);
            return (
              <li key={job.id} className="flex items-center gap-3 px-5 py-2.5">
                <div className="min-w-0 flex-1">
                  <p className="m-0 truncate text-[0.8125rem] font-medium text-fg">
                    {version?.paper_title ?? "Paper"}
                  </p>
                  <p className="m-0 text-xs text-fg-subtle">
                    {formatRelative(job.finished_at ?? job.created_at)}
                  </p>
                </div>
                <IngestionBadge state={job.state} />
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

interface Attention {
  key: string;
  count: number;
  label: string;
  to: string;
  icon: ReactNode;
}

function NeedsAttention({ workspaceId, data }: { workspaceId: string; data: WorkspaceOverview }) {
  const items: Attention[] = [
    {
      key: "claims",
      count: data.claims.proposed ?? 0,
      label: "claims waiting for review",
      to: paths.review(workspaceId),
      icon: <ClipboardCheck />,
    },
    {
      key: "relationships",
      count: data.relationships.proposed ?? 0,
      label: "relationships waiting for review",
      to: paths.review(workspaceId),
      icon: <Network />,
    },
    {
      key: "failed",
      count: data.ingestion.FAILED ?? 0,
      label: "uploads failed",
      to: paths.ingestion(workspaceId),
      icon: <TriangleAlert />,
    },
    {
      key: "ingestion-review",
      count: data.ingestion.NEEDS_REVIEW ?? 0,
      label: "uploads need a decision",
      to: paths.ingestion(workspaceId),
      icon: <TriangleAlert />,
    },
    {
      key: "conflicts",
      count: sum(data.conflicts, ["candidate", "under_review"]),
      label: "conflicts to assess",
      to: paths.projects(workspaceId),
      icon: <GitCompareArrows />,
    },
    {
      key: "hypotheses",
      count: sum(data.hypotheses, ["proposed", "under_review"]),
      label: "hypotheses to review",
      to: paths.projects(workspaceId),
      icon: <Lightbulb />,
    },
  ].filter((item) => item.count > 0);

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Needs attention</CardTitle>
          <CardDescription>Work that waits for a person.</CardDescription>
        </div>
      </CardHeader>
      {items.length === 0 ? (
        <CardContent>
          <p className="m-0 flex items-center gap-2 text-[0.8125rem] text-fg-muted">
            <CircleCheck aria-hidden="true" className="size-4 text-success" />
            Nothing waits for a person right now.
          </p>
        </CardContent>
      ) : (
        <ul className="m-0 list-none p-2">
          {items.map((item) => (
            <li key={item.key}>
              <Link
                to={item.to}
                className="group flex items-center gap-3 rounded-lg px-3 py-2.5 text-fg hover:bg-surface-2 hover:no-underline [&_svg]:size-4 [&_svg]:text-fg-subtle"
              >
                {item.icon}
                <span className="flex-1 text-[0.8125rem]">
                  <span className="font-semibold">{formatCount(item.count)}</span> {item.label}
                </span>
                <ArrowRight aria-hidden="true" className="opacity-0 group-hover:opacity-100" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function ProjectsCard({ workspaceId, canCreate }: { workspaceId: string; canCreate: boolean }) {
  const projects = useProjects(workspaceId);
  const items = projects.data?.items ?? [];

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Projects</CardTitle>
          <CardDescription>
            Questions, comparisons and hypotheses over chosen papers.
          </CardDescription>
        </div>
        {canCreate ? (
          <Button asChild variant="secondary" size="sm">
            <Link to={paths.projects(workspaceId)}>
              <FolderPlus />
              New project
            </Link>
          </Button>
        ) : null}
      </CardHeader>
      {projects.isPending ? (
        <div className="grid gap-3 px-5 py-4">
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
        </div>
      ) : items.length === 0 ? (
        <CardContent>
          <EmptyState title="No projects yet" icon={FolderOpen} compact>
            <p>Create a project, add papers to it and ask your first question.</p>
          </EmptyState>
        </CardContent>
      ) : (
        <ul className="m-0 list-none divide-y divide-border p-0">
          {items.slice(0, 6).map((project) => (
            <li key={project.id}>
              <Link
                to={paths.project(workspaceId, project.id)}
                className="flex items-center gap-3 px-5 py-3 text-fg hover:bg-surface-2/60 hover:no-underline"
              >
                <span
                  aria-hidden="true"
                  className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent-soft-fg"
                >
                  <FolderOpen className="size-4" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{project.name}</span>
                  <span className="block truncate text-xs text-fg-subtle">
                    {project.research_focus ?? project.description ?? "No research focus set"}
                  </span>
                </span>
                <ArrowRight aria-hidden="true" className="size-4 text-fg-subtle" />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function KnowledgeCard({ workspaceId, data }: { workspaceId: string; data: WorkspaceOverview }) {
  const rows = [
    { label: "Extracted claims", value: sum(data.claims), to: paths.review(workspaceId) },
    { label: "Reported results", value: sum(data.results), to: paths.projects(workspaceId) },
    { label: "Entities", value: data.entities, to: paths.entities(workspaceId) },
    { label: "Relationships", value: sum(data.relationships), to: paths.explore(workspaceId) },
  ];
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Knowledge extracted</CardTitle>
          <CardDescription>What the papers yielded, each record with its evidence.</CardDescription>
        </div>
        <Button asChild variant="ghost" size="sm">
          <Link to={paths.explore(workspaceId)}>
            <Boxes />
            Explore
          </Link>
        </Button>
      </CardHeader>
      <dl className="m-0 grid grid-cols-2 gap-px bg-border">
        {rows.map((row) => (
          <div key={row.label} className="bg-surface px-5 py-4">
            <dt className="text-xs text-fg-muted">{row.label}</dt>
            <dd className="m-0 mt-1">
              <Link
                to={row.to}
                className="text-xl font-semibold tracking-tight text-fg hover:text-accent hover:no-underline"
              >
                {formatCount(row.value)}
              </Link>
            </dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

function OverviewSkeleton() {
  return (
    <div aria-busy="true" className="grid gap-6">
      <p className="sr-only">Loading the overview…</p>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
        {Array.from({ length: 5 }, (_, index) => (
          <Skeleton key={index} className="h-32 rounded-xl" />
        ))}
      </div>
      <Skeleton className="h-36 rounded-xl" />
    </div>
  );
}

/** The workspace at a glance: what it holds, what is being processed and what waits. */
export function OverviewPage() {
  const { workspaceId = "" } = useParams();
  const workspace = useWorkspace(workspaceId);
  const overview = useOverview(workspaceId);
  const can = useCan(workspaceId);

  return (
    <div className="grid gap-6">
      <PageHeader
        title={workspace.data?.name ?? "Overview"}
        description="What this workspace holds, what is still being processed, and what waits for a person."
        actions={
          <>
            {can("manage_projects") ? (
              <Button asChild variant="secondary">
                <Link to={paths.projects(workspaceId)}>
                  <FolderPlus />
                  New project
                </Link>
              </Button>
            ) : null}
            {can("write_library") ? (
              <Button asChild variant="primary">
                <Link to={paths.library(workspaceId)}>
                  <Upload />
                  Upload papers
                </Link>
              </Button>
            ) : null}
          </>
        }
      />
      {overview.isPending ? (
        <OverviewSkeleton />
      ) : (
        <QueryState query={overview} what="overview">
          {(data) => (
            <div className="grid gap-6">
              <KpiRow workspaceId={workspaceId} data={data} />
              <IngestionCard workspaceId={workspaceId} data={data} />
              <div className="grid gap-6 lg:grid-cols-3">
                <div className="lg:col-span-2">
                  <RecentPapers workspaceId={workspaceId} />
                </div>
                <NeedsAttention workspaceId={workspaceId} data={data} />
              </div>
              <div className="grid gap-6 lg:grid-cols-3">
                <ProjectsCard
                  workspaceId={workspaceId}
                  canCreate={can("manage_projects") || can("write_library")}
                />
                <KnowledgeCard workspaceId={workspaceId} data={data} />
                <RecentActivity workspaceId={workspaceId} />
              </div>
            </div>
          )}
        </QueryState>
      )}
    </div>
  );
}
