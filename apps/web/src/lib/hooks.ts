import type { PaperVersionSummary, Permission } from "@research/api-client";
import { useQuery } from "@tanstack/react-query";

import { useApi, useSession } from "../session";
import { unwrap } from "./api";

export function useMe() {
  const { api, subject } = useSession();
  return useQuery({
    queryKey: ["me", subject],
    queryFn: () => unwrap(api.GET("/api/v1/me")),
    enabled: subject !== null,
    staleTime: 5 * 60_000,
  });
}

export function useWorkspaces() {
  const api = useApi();
  return useQuery({
    queryKey: ["workspaces"],
    queryFn: () => unwrap(api.GET("/api/v1/workspaces")),
    staleTime: 60_000,
  });
}

export function useWorkspace(workspaceId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    staleTime: 5 * 60_000,
  });
}

/**
 * What the caller's role allows in a workspace. Only for offering actions: the API checks
 * every request itself.
 */
export function useCan(workspaceId: string): (permission: Permission) => boolean {
  const me = useMe();
  const workspace = useWorkspace(workspaceId);
  const role = me.data?.roles.find(
    (assignment) => assignment.organization_id === workspace.data?.organization_id,
  );
  return (permission) => role?.permissions.includes(permission) ?? false;
}

const VERSION_BATCH = 200;

/** Paper title and version label for each version id, to name the paper beside a record. */
export function useVersionNames(workspaceId: string, ids: readonly (string | null | undefined)[]) {
  const api = useApi();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))].sort();
  return useQuery({
    queryKey: ["w", workspaceId, "version-names", unique],
    enabled: unique.length > 0,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      const names = new Map<string, PaperVersionSummary>();
      for (let start = 0; start < unique.length; start += VERSION_BATCH) {
        const found = await unwrap(
          api.GET("/api/v1/workspaces/{workspace_id}/paper-versions", {
            params: {
              path: { workspace_id: workspaceId },
              query: { ids: unique.slice(start, start + VERSION_BATCH) },
            },
          }),
        );
        for (const item of found.items) names.set(item.id, item);
      }
      return names;
    },
  });
}
