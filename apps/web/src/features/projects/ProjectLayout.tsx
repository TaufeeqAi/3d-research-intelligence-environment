import { Notice } from "@research/ui";
import { Link, NavLink, Outlet, useParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { QueryState } from "../../components/QueryState";
import { paths } from "../../routes";
import { useProjects, type ProjectContext } from "./hooks";

const PROJECT_SECTIONS = [
  { path: "papers", label: "Papers" },
  { path: "ask", label: "Ask" },
  { path: "search", label: "Search" },
  { path: "results", label: "Compare results" },
  { path: "runs", label: "Saved answers" },
  { path: "conflicts", label: "Conflicts" },
  { path: "gaps", label: "Gaps" },
  { path: "hypotheses", label: "Hypotheses" },
] as const;

/** Sections with pages under them stay marked while one of those pages is open. */
const NESTED: ReadonlySet<string> = new Set(["runs", "conflicts", "gaps", "hypotheses"]);

export function ProjectLayout() {
  const { workspaceId = "", projectId = "" } = useParams();
  const projects = useProjects(workspaceId);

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
          <div className="stack">
            <PageHeader
              context={<Link to={paths.projects(workspaceId)}>Projects</Link>}
              title={project.name}
              description={project.research_focus ?? project.description ?? undefined}
            />
            <nav aria-label="Project" className="tabs">
              {PROJECT_SECTIONS.map((section) => (
                <NavLink
                  key={section.path}
                  to={paths.project(workspaceId, project.id, section.path)}
                  className="tabs__tab"
                  end={!NESTED.has(section.path)}
                >
                  {section.label}
                </NavLink>
              ))}
            </nav>
            <Outlet context={context} />
          </div>
        );
      }}
    </QueryState>
  );
}
