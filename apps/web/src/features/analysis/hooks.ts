import type {
  ApiClient,
  ClaimSummary,
  ConflictOrigin,
  ConflictStatus,
  ConflictType,
  HypothesisDetail,
  HypothesisStatus,
} from "@research/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { unwrap } from "../../lib/api";
import { useApi } from "../../session";

const LIST = 100;

/** Query keys of a project's research intelligence, so a change can refresh what it touched. */
export const keys = {
  conflicts: (w: string, p: string) => ["w", w, "project", p, "conflicts"] as const,
  conflict: (w: string, p: string, a: string) =>
    ["w", w, "project", p, "conflicts", "one", a] as const,
  gaps: (w: string, p: string) => ["w", w, "project", p, "gaps"] as const,
  gap: (w: string, p: string, r: string) => ["w", w, "project", p, "gaps", "one", r] as const,
  hypotheses: (w: string, p: string) => ["w", w, "project", p, "hypotheses"] as const,
  hypothesis: (w: string, p: string, h: string) =>
    ["w", w, "project", p, "hypotheses", "one", h] as const,
};

export interface ConflictFilters {
  status: ConflictStatus | null;
  type: ConflictType | null;
  origin: ConflictOrigin | null;
}

export function useConflicts(workspaceId: string, projectId: string, filters: ConflictFilters) {
  const api = useApi();
  return useQuery({
    queryKey: [...keys.conflicts(workspaceId, projectId), "list", filters],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts", {
          params: {
            path: { workspace_id: workspaceId, project_id: projectId },
            query: {
              status: filters.status,
              conflict_type: filters.type,
              origin: filters.origin,
              limit: LIST,
            },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });
}

export function useConflict(workspaceId: string, projectId: string, assessmentId: string) {
  const api = useApi();
  return useQuery({
    queryKey: keys.conflict(workspaceId, projectId, assessmentId),
    queryFn: () =>
      unwrap(
        api.GET(
          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts/{assessment_id}",
          {
            params: {
              path: {
                workspace_id: workspaceId,
                project_id: projectId,
                assessment_id: assessmentId,
              },
            },
          },
        ),
      ),
  });
}

export function useConflictHistory(workspaceId: string, projectId: string, assessmentId: string) {
  const api = useApi();
  return useQuery({
    queryKey: [...keys.conflict(workspaceId, projectId, assessmentId), "history"],
    queryFn: () =>
      unwrap(
        api.GET(
          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/conflicts/{assessment_id}/history",
          {
            params: {
              path: {
                workspace_id: workspaceId,
                project_id: projectId,
                assessment_id: assessmentId,
              },
            },
          },
        ),
      ),
  });
}

export function useGapAnalyses(workspaceId: string, projectId: string) {
  const api = useApi();
  return useQuery({
    queryKey: [...keys.gaps(workspaceId, projectId), "list"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/gap-analyses", {
          params: {
            path: { workspace_id: workspaceId, project_id: projectId },
            query: { limit: LIST },
          },
        }),
      ),
  });
}

export function useGapAnalysis(workspaceId: string, projectId: string, runId: string) {
  const api = useApi();
  return useQuery({
    queryKey: keys.gap(workspaceId, projectId, runId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/gap-analyses/{run_id}", {
          params: { path: { workspace_id: workspaceId, project_id: projectId, run_id: runId } },
        }),
      ),
  });
}

export function useHypotheses(
  workspaceId: string,
  projectId: string,
  status: HypothesisStatus | null,
) {
  const api = useApi();
  return useQuery({
    queryKey: [...keys.hypotheses(workspaceId, projectId), "list", status],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses", {
          params: {
            path: { workspace_id: workspaceId, project_id: projectId },
            query: { status, limit: LIST },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });
}

export function useHypothesis(workspaceId: string, projectId: string, hypothesisId: string) {
  const api = useApi();
  return useQuery({
    queryKey: keys.hypothesis(workspaceId, projectId, hypothesisId),
    queryFn: () =>
      unwrap(
        api.GET(
          "/api/v1/workspaces/{workspace_id}/projects/{project_id}/hypotheses/{hypothesis_id}",
          {
            params: {
              path: {
                workspace_id: workspaceId,
                project_id: projectId,
                hypothesis_id: hypothesisId,
              },
            },
          },
        ),
      ),
  });
}

/** The metrics of the project's results and the results of one of them, for pickers. */
export function useProjectResults(workspaceId: string, projectId: string, metricId: string | null) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "project", projectId, "results", metricId, null],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/projects/{project_id}/results", {
          params: {
            path: { workspace_id: workspaceId, project_id: projectId },
            query: { metric_id: metricId, reference_result_id: null },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });
}

/** The most claims a picker offers; past this, a list of options stops being usable. */
export const CLAIM_LIMIT = 1000;
const CLAIM_PAGE = 200;

export interface ProjectClaims {
  items: ClaimSummary[];
  /** More claims are in scope than the picker offers. */
  truncated: boolean;
}

/**
 * The claims a conflict assessment or a hypothesis of the project can use: those asserted in
 * the project and the current claims of its papers (latest versions, nothing superseded or
 * rejected), read page by page up to {@link CLAIM_LIMIT}.
 */
export function useProjectClaims(workspaceId: string, projectId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "project", projectId, "claims", "in-scope"],
    queryFn: async (): Promise<ProjectClaims> => {
      const page = (offset: number, limit: number) =>
        unwrap(
          api.GET("/api/v1/workspaces/{workspace_id}/claims", {
            params: {
              path: { workspace_id: workspaceId },
              query: { project_id: projectId, include_papers: true, limit, offset },
            },
          }),
        );
      const items: ClaimSummary[] = [];
      while (items.length < CLAIM_LIMIT) {
        const found = await page(items.length, CLAIM_PAGE);
        items.push(...found.items);
        if (found.items.length < CLAIM_PAGE) return { items, truncated: false };
      }
      const beyond = await page(items.length, 1);
      return { items, truncated: beyond.items.length > 0 };
    },
  });
}

/** The path parameters of one hypothesis, for every call about it. */
export interface Target {
  workspace_id: string;
  project_id: string;
  hypothesis_id: string;
}

/**
 * One change to a hypothesis. Every change answers with the whole hypothesis, which replaces
 * the one on screen; the list is refreshed too.
 */
export function useHypothesisAction({
  workspace_id: workspaceId,
  project_id: projectId,
  hypothesis_id: hypothesisId,
}: Target) {
  const api = useApi();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (call: (api: ApiClient) => Promise<HypothesisDetail>) => call(api),
    onSuccess: (detail) => {
      queryClient.setQueryData(keys.hypothesis(workspaceId, projectId, hypothesisId), detail);
      void queryClient.invalidateQueries({
        queryKey: [...keys.hypotheses(workspaceId, projectId), "list"],
      });
    },
  });
}

/**
 * Loads the current version after a stale-version refusal (409) and clears the refusal, so the
 * person can try again on what is there now.
 */
export function reloading(action: { reset: () => void }, onReload: () => void): () => void {
  return () => {
    action.reset();
    onReload();
  };
}
