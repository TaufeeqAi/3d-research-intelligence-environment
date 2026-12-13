import type { GraphRagBuild } from "@research/api-client";
import { useQuery } from "@tanstack/react-query";

import { unwrap } from "../../lib/api";
import { useApi } from "../../session";

/** Report kinds, as a reader should understand them. */
export const REPORT_KIND = {
  extractive: "Assembled from the graph",
  model: "Written by a model",
} as const;

/** How often the status is asked for again while a build is waiting or running. */
const BUILD_POLL_MS = 3_000;

/** The community index of a workspace: its current build, the build in progress, its levels. */
export function useThemeIndex(workspaceId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "graphrag", "status"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graphrag", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
    refetchInterval: (query) => (query.state.data?.active ? BUILD_POLL_MS : false),
  });
}

/** Who wrote a build's summaries: a model (named), or the graph itself. */
export function reporterText(build: GraphRagBuild): string {
  const reporter = build.versions.reporter as { reporter?: string; model?: string | null } | null;
  if (reporter?.model) return `Summaries written by ${reporter.model}`;
  return "Summaries assembled from the graph, without a model";
}
