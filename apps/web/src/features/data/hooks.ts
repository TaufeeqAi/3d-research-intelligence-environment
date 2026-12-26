import type { DataExport, Deletion, DeletionPreview } from "@research/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { unwrap } from "../../lib/api";
import { useApi } from "../../session";

/** What an export covers or a deletion removes: a workspace, or one project of it. */
export interface DataTarget {
  workspaceId: string;
  projectId?: string;
  name: string;
}

export function targetWord(target: DataTarget): "project" | "workspace" {
  return target.projectId ? "project" : "workspace";
}

const SOON = 3_000;
const LATER = 60_000;

/** Whether a deletion still waits or runs. */
export function isOpen(deletion: Deletion): boolean {
  return deletion.state === "pending" || deletion.state === "running";
}

/** How soon to look again: often while something is being deleted, seldom while it waits. */
function deletionInterval(items: readonly Deletion[] | undefined): number | false {
  if (items?.some((item) => item.state === "running")) return SOON;
  return items?.some(isOpen) ? LATER : false;
}

/** The deletions of a workspace and its projects, newest first. */
export function useDeletions(workspaceId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "deletions"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/deletions", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    refetchInterval: (query) => deletionInterval(query.state.data?.items),
  });
}

/** Every deletion in the organizations the person administers, also of workspaces now gone. */
export function useOrganizationDeletions(enabled: boolean) {
  const api = useApi();
  return useQuery({
    queryKey: ["deletions"],
    enabled,
    queryFn: () => unwrap(api.GET("/api/v1/deletions")),
    refetchInterval: (query) => deletionInterval(query.state.data?.items),
  });
}

/** The open deletion of exactly this target, if there is one. */
export function openDeletion(
  items: readonly Deletion[] | undefined,
  projectId?: string,
): Deletion | undefined {
  return items?.find((item) => isOpen(item) && item.project_id === (projectId ?? null));
}

/** What deleting the target would remove, counted when the dialog opens. */
export function useDeletionPreview(target: DataTarget, enabled: boolean) {
  const api = useApi();
  const { workspaceId, projectId } = target;
  return useQuery<DeletionPreview>({
    queryKey: ["w", workspaceId, "deletion-preview", projectId ?? null],
    enabled,
    // The numbers are shown to decide on; old ones would mislead.
    gcTime: 0,
    staleTime: 0,
    queryFn: () =>
      projectId
        ? unwrap(
            api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/deletion-preview", {
              params: { path: { workspace_id: workspaceId, project_id: projectId } },
            }),
          )
        : unwrap(
            api.GET("/api/v1/workspaces/{workspace_id}/deletion-preview", {
              params: { path: { workspace_id: workspaceId } },
            }),
          ),
  });
}

export function isBeingPrepared(item: DataExport): boolean {
  return item.state === "requested" || item.state === "running";
}

/** The exports of the target that the person may download, newest first. */
export function useExports({ workspaceId, projectId }: DataTarget) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "exports", projectId ?? null],
    queryFn: async () => {
      const { items } = await unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/exports", {
          params: {
            path: { workspace_id: workspaceId },
            query: projectId ? { project_id: projectId } : {},
          },
        }),
      );
      // The list of a workspace also has the exports of its projects; they are shown there.
      return items.filter((item) => item.project_id === (projectId ?? null));
    },
    refetchInterval: (query) => (query.state.data?.some(isBeingPrepared) ? SOON : false),
  });
}

/** After a deletion was requested or cancelled, everything that shows a status is read again. */
export function useRefreshAfterDeletion(workspaceId: string): () => Promise<void> {
  const queryClient = useQueryClient();
  return async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "deletions"] }),
      queryClient.invalidateQueries({ queryKey: ["w", workspaceId, "projects"] }),
      queryClient.invalidateQueries({ queryKey: ["w", workspaceId], exact: true }),
      queryClient.invalidateQueries({ queryKey: ["workspaces"] }),
      queryClient.invalidateQueries({ queryKey: ["deletions"] }),
    ]);
  };
}
