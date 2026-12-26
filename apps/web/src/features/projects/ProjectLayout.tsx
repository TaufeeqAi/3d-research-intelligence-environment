import { Badge, cn, Notice } from "@research/ui";
import {
  DatabaseBackup,
  FileText,
  GitCompareArrows,
  History,
  Lightbulb,
  MessageSquareText,
  Search,
  Table2,
  Telescope,
  type LucideIcon,
} from "lucide-react";
import { Link, NavLink, Outlet, useParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { plural } from "../../lib/format";
import { useCan } from "../../lib/hooks";
import { paths } from "../../routes";
import { PendingDeletion } from "../data/DeletionNotice";
import { useProjectPapers, useProjects, type ProjectContext } from "./hooks";

const PROJECT_SECTIONS: readonly { path: string; label: string; icon: LucideIcon }[] = [
  { path: "papers", label: "Papers", icon: FileText },
  { path: "ask", label: "Ask", icon: MessageSquareText },
  { path: "search", label: "Search", icon: Search },
  { path: "results", label: "Compare results", icon: Table2 },
  { path: "runs", label: "Saved answers", icon: History },
  { path: "conflicts", label: "Conflicts", icon: GitCompareArrows },
  { path: "gaps", label: "Gaps", icon: Telescope },
  { path: "hypotheses", label: "Hypotheses", icon: Lightbulb },
];

/** Export and deletion, shown only to people who may use it. */
const DATA_SECTION = { path: "data", label: "Data", icon: DatabaseBackup };

/** Sections with pages under them stay marked while one of those pages is open. */
const NESTED: ReadonlySet<string> = new Set(["runs", "conflicts", "gaps", "hypotheses"]);

function tabClass({ isActive }: { isActive: boolean }): string {
  return cn(
    "-mb-px inline-flex shrink-0 items-center gap-2 border-b-2 px-3 py-2.5 text-[0.8125rem] font-medium whitespace-nowrap",
    "no-underline transition-colors hover:no-underline [&_svg]:size-4 [&_svg]:shrink-0",
    isActive
      ? "border-accent text-fg [&_svg]:text-accent"
      : "border-transparent text-fg-muted hover:border-border-strong hover:text-fg [&_svg]:text-fg-subtle",
  );
}

/** How many papers the project holds, once known; shares the cache of the Papers section. */
function PaperCount({ workspaceId, projectId }: { workspaceId: string; projectId: string }) {
  const papers = useProjectPapers(workspaceId, projectId);
  if (!papers.data) return null;
  return <Badge tone="neutral">{plural(papers.data.items.length, "paper")}</Badge>;
}

export function ProjectLayout() {
  const { workspaceId = "", projectId = "" } = useParams();
  const projects = useProjects(workspaceId);
  const can = useCan(workspaceId);
  const sections = can("export_and_delete_projects")
    ? [...PROJECT_SECTIONS, DATA_SECTION]
    : PROJECT_SECTIONS;

  return (
    <QueryState query={projects} what="project">
      {({ items }) => {
        const project = items.find((item) => item.id === projectId);
        if (!project) {
          return (
            <Notice tone="error" title="Project not found">
              It may have been removed, or it belongs to another workspace.{" "}
              <Link to={paths.projects(workspaceId)}>All projects</Link>
            </Notice>
          );
        }
        const context: ProjectContext = { workspaceId, project };
        return (
          <div className="grid grid-cols-1 gap-6">
            <div className="grid grid-cols-1 gap-4">
              <PendingDeletion workspaceId={workspaceId} projectId={project.id} />
              <PageHeader
                context={<Link to={paths.projects(workspaceId)}>Projects</Link>}
                title={project.name}
                meta={<PaperCount workspaceId={workspaceId} projectId={project.id} />}
                description={project.research_focus ?? project.description ?? undefined}
              />
              <nav
                aria-label="Project"
                className="flex gap-1 overflow-x-auto overflow-y-hidden border-b border-border [scrollbar-width:thin]"
              >
                {sections.map(({ path, label, icon: Icon }) => (
                  <NavLink
                    key={path}
                    to={paths.project(workspaceId, project.id, path)}
                    className={tabClass}
                    end={!NESTED.has(path)}
                  >
                    <Icon aria-hidden="true" />
                    {label}
                  </NavLink>
                ))}
              </nav>
            </div>
            <Outlet context={context} />
          </div>
        );
      }}
    </QueryState>
  );
}
