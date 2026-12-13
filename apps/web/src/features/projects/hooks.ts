import type { Project } from "@research/api-client";
import { useQuery } from "@tanstack/react-query";
import { useOutletContext } from "react-router";

import { unwrap } from "../../lib/api";
import { useApi } from "../../session";

export interface ProjectContext {
  workspaceId: string;
  project: Project;
}

/** The project a section is shown for, from the layout around it. */
export function useProject(): ProjectContext {
  return useOutletContext<ProjectContext>();
}

export function useProjects(workspaceId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "projects"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  });
}

export function useProjectPapers(workspaceId: string, projectId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "project", projectId, "papers"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/papers", {
          params: { path: { workspace_id: workspaceId, project_id: projectId } },
        }),
      ),
  });
}
