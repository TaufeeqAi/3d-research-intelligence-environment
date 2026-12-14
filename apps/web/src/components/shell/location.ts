import { useLocation } from "react-router";

export interface ShellLocation {
  workspaceId?: string;
  /** The first path segment under the workspace, such as "library" or "projects". */
  segment?: string;
  projectId?: string;
  /** The project section, such as "ask" or "conflicts". */
  projectSection?: string;
}

/** Where in the app the current URL is; the shell sits above the routes that know it. */
export function parseShellLocation(pathname: string): ShellLocation {
  const parts = pathname.split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] !== "w" || !parts[1]) return {};
  const [, workspaceId, segment, projectId, projectSection] = parts;
  if (segment === "projects" && projectId) {
    return { workspaceId, segment, projectId, projectSection };
  }
  return { workspaceId, segment };
}

export function useShellLocation(): ShellLocation {
  return parseShellLocation(useLocation().pathname);
}
