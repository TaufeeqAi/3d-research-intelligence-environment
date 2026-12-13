import { NavLink, Outlet, useParams } from "react-router";

import { useWorkspace } from "../lib/hooks";
import { paths } from "../routes";

const SECTIONS = [
  { label: "Library", to: paths.library },
  { label: "Ingestion", to: paths.ingestion },
  { label: "Projects", to: paths.projects },
  { label: "Review", to: paths.review },
  { label: "Entities", to: (w: string) => paths.entities(w) },
  { label: "Explore", to: (w: string) => paths.explore(w) },
  { label: "Themes", to: (w: string) => paths.themes(w) },
];

export function WorkspaceLayout() {
  const { workspaceId = "" } = useParams();
  const workspace = useWorkspace(workspaceId);

  return (
    <div className="workspace">
      <div className="workspace__bar">
        <p className="workspace__name">
          <span className="muted">Workspace</span> {workspace.data?.name ?? "…"}
        </p>
        <nav aria-label="Workspace" className="workspace__nav">
          {SECTIONS.map((section) => (
            <NavLink key={section.label} to={section.to(workspaceId)}>
              {section.label}
            </NavLink>
          ))}
        </nav>
      </div>
      <Outlet />
    </div>
  );
}
