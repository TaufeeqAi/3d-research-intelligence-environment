import {
  Activity,
  Boxes,
  ClipboardCheck,
  FolderKanban,
  LayoutDashboard,
  Layers,
  Library,
  Network,
  type LucideIcon,
} from "lucide-react";

import { paths } from "../../routes";

export interface WorkspaceSection {
  /** The path segment after /w/:workspaceId/. */
  segment: string;
  label: string;
  icon: LucideIcon;
  to: (workspaceId: string) => string;
  /** Words the command palette also matches. */
  keywords: string[];
}

export interface SectionGroup {
  label: string;
  sections: WorkspaceSection[];
}

/** The sections of a workspace, grouped as the sidebar shows them. */
export const WORKSPACE_GROUPS: SectionGroup[] = [
  {
    label: "Workspace",
    sections: [
      {
        segment: "overview",
        label: "Overview",
        icon: LayoutDashboard,
        to: paths.overview,
        keywords: ["dashboard", "home", "summary"],
      },
      {
        segment: "library",
        label: "Library",
        icon: Library,
        to: paths.library,
        keywords: ["papers", "upload", "pdf"],
      },
      {
        segment: "ingestion",
        label: "Ingestion",
        icon: Activity,
        to: paths.ingestion,
        keywords: ["jobs", "parse", "extract", "status"],
      },
      {
        segment: "review",
        label: "Review",
        icon: ClipboardCheck,
        to: paths.review,
        keywords: ["queue", "verify", "accept", "reject"],
      },
      {
        segment: "projects",
        label: "Projects",
        icon: FolderKanban,
        to: paths.projects,
        keywords: ["ask", "search", "conflicts", "hypotheses"],
      },
    ],
  },
  {
    label: "Knowledge",
    sections: [
      {
        segment: "entities",
        label: "Entities",
        icon: Boxes,
        to: (w) => paths.entities(w),
        keywords: ["methods", "datasets", "metrics", "tasks"],
      },
      {
        segment: "explore",
        label: "Explore",
        icon: Network,
        to: (w) => paths.explore(w),
        keywords: ["graph", "neighbourhood", "paths", "citations"],
      },
      {
        segment: "themes",
        label: "Themes",
        icon: Layers,
        to: (w) => paths.themes(w),
        keywords: ["communities", "graphrag", "topics"],
      },
    ],
  },
];

export const WORKSPACE_SECTIONS: WorkspaceSection[] = WORKSPACE_GROUPS.flatMap(
  (group) => group.sections,
);

/** Pages under a workspace that belong to a section without being one of its paths. */
const SECTION_OF: Record<string, string> = {
  papers: "library",
  read: "library",
  evidence: "library",
};

/** The section a workspace path belongs to, for marking the sidebar and the breadcrumbs. */
export function sectionFor(segment: string | undefined): WorkspaceSection | undefined {
  if (!segment) return undefined;
  const key = SECTION_OF[segment] ?? segment;
  return WORKSPACE_SECTIONS.find((section) => section.segment === key);
}
