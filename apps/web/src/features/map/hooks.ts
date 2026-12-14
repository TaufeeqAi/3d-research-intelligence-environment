import type { GraphScene, GraphEdgeEvidenceList, SemanticLayout } from "@research/api-client";
import type { SceneQuality, SceneStats } from "@research/scene";
import { useQueries, useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

import { unwrap } from "../../lib/api";
import { browserStore, useApi, type KeyValueStore } from "../../session";
import type { MapGrain, MapLimit } from "./urlState";

// ------------------------------------------------------------------------------ data

export interface SceneParams {
  project: string | null;
  grain: MapGrain;
  limit: MapLimit;
}

function sceneQuery(params: SceneParams, focus?: string) {
  return {
    project_id: params.project ?? undefined,
    granularity: params.grain,
    limit: params.limit,
    ...(focus ? { focus_node_id: focus, depth: 2 } : {}),
  };
}

export function useGraphScene(workspaceId: string, params: SceneParams) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "graph-scene", params],
    staleTime: 60_000,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graph/scene", {
          params: { path: { workspace_id: workspaceId }, query: sceneQuery(params) },
        }),
      ),
  });
}

export interface Neighbourhoods {
  scenes: GraphScene[];
  /** Requested ids the API could not find (not in the graph, or outside the scope). */
  missing: string[];
  pending: string[];
  /** Requested id → the node the API anchored it to (a result anchors to its paper). */
  anchors: Record<string, string>;
}

// Module scope: TanStack Query memoises a combined result only while `combine` is the same
// function, and a stable result keeps the merged graph, and so the scene, from rebuilding.
function combineNeighbourhoods(
  results: UseQueryResult<{ focus: string; scene: GraphScene }>[],
): Neighbourhoods {
  const scenes: GraphScene[] = [];
  const missing: string[] = [];
  const pending: string[] = [];
  const anchors: Record<string, string> = {};
  for (const result of results) {
    if (result.data) {
      scenes.push(result.data.scene);
      if (result.data.scene.focus_node_id) {
        anchors[result.data.focus] = result.data.scene.focus_node_id;
      }
    }
  }
  // A failed or unfinished query has no data to name its focus by; the hook maps these
  // positions back to ids.
  results.forEach((result, index) => {
    if (result.isError) missing.push(String(index));
    if (result.isPending) pending.push(String(index));
  });
  return { scenes, missing, pending, anchors };
}

/**
 * Neighbourhoods loaded on demand around nodes (progressive loading): each is a focused slice
 * of the same graph, merged into the map by the page.
 */
export function useNeighbourhoods(
  workspaceId: string,
  params: SceneParams,
  focusIds: readonly string[],
): Neighbourhoods {
  const api = useApi();
  const result = useQueries({
    queries: focusIds.map((focus) => ({
      queryKey: ["w", workspaceId, "graph-scene", params, "focus", focus],
      staleTime: 60_000,
      queryFn: async () => ({
        focus,
        scene: await unwrap(
          api.GET("/api/v1/workspaces/{workspace_id}/graph/scene", {
            params: { path: { workspace_id: workspaceId }, query: sceneQuery(params, focus) },
          }),
        ),
      }),
    })),
    combine: combineNeighbourhoods,
  });
  // The combined indexes refer to positions in `focusIds`; name them by id for the page.
  return {
    ...result,
    missing: result.missing.map((index) => focusIds[Number(index)]!),
    pending: result.pending.map((index) => focusIds[Number(index)]!),
  };
}

export function useSemanticLayout(workspaceId: string, project: string | null, enabled: boolean) {
  const api = useApi();
  return useQuery<SemanticLayout>({
    queryKey: ["w", workspaceId, "graph-semantic", project],
    enabled,
    staleTime: 5 * 60_000,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graph/scene/semantic", {
          params: {
            path: { workspace_id: workspaceId },
            query: { project_id: project ?? undefined },
          },
        }),
      ),
  });
}

/** The statements and quoted evidence behind graph edges (at most 100 per request). */
export function useEdgeEvidence(
  workspaceId: string,
  project: string | null,
  graphEdgeIds: readonly string[],
) {
  const api = useApi();
  const ids = [...graphEdgeIds].sort();
  return useQuery<GraphEdgeEvidenceList>({
    queryKey: ["w", workspaceId, "graph-edge-evidence", project, ids],
    enabled: ids.length > 0,
    staleTime: 60_000,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/graph/edges/evidence", {
          params: {
            path: { workspace_id: workspaceId },
            query: { edge_id: ids, project_id: project ?? undefined },
          },
        }),
      ),
  });
}

// ----------------------------------------------------------------------- preferences

function subscribeToMedia(query: string) {
  return (onChange: () => void) => {
    if (typeof window.matchMedia !== "function") return () => {};
    const list = window.matchMedia(query);
    list.addEventListener("change", onChange);
    return () => list.removeEventListener("change", onChange);
  };
}

/** Whether a media query matches, following changes (false where matchMedia is missing). */
export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback(
    (onChange: () => void) => subscribeToMedia(query)(onChange),
    [query],
  );
  return useSyncExternalStore(
    subscribe,
    () => typeof window.matchMedia === "function" && window.matchMedia(query).matches,
    () => false,
  );
}

export type QualityPreference = SceneQuality | "auto";

interface StoredPreferences {
  reducedMotion: boolean;
  highContrast: boolean;
  quality: QualityPreference;
}

const PREFERENCES_KEY = "ri.map.preferences";
const QUALITIES: readonly QualityPreference[] = ["auto", "high", "balanced", "low"];
const DEFAULT_PREFERENCES: StoredPreferences = {
  reducedMotion: false,
  highContrast: false,
  quality: "auto",
};

function readPreferences(store: KeyValueStore): StoredPreferences {
  try {
    const raw = JSON.parse(store.get(PREFERENCES_KEY) ?? "{}") as Partial<StoredPreferences>;
    return {
      reducedMotion: raw.reducedMotion === true,
      highContrast: raw.highContrast === true,
      quality: QUALITIES.includes(raw.quality as QualityPreference)
        ? (raw.quality as QualityPreference)
        : "auto",
    };
  } catch {
    return DEFAULT_PREFERENCES;
  }
}

export interface MapPreferences {
  reducedMotion: boolean;
  highContrast: boolean;
  quality: QualityPreference;
  /** The operating system asks for these; the map then follows whatever the toggle says. */
  systemReducedMotion: boolean;
  systemHighContrast: boolean;
  set(patch: Partial<StoredPreferences>): void;
}

/**
 * How the map is drawn for this person: reduced motion and high contrast follow the operating
 * system and can be turned on here as well; all three choices are remembered on this device.
 */
export function useMapPreferences(store: KeyValueStore = browserStore): MapPreferences {
  const systemReducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
  const systemHighContrast = useMediaQuery("(prefers-contrast: more)");
  const [stored, setStored] = useState(() => readPreferences(store));
  const set = useCallback(
    (patch: Partial<StoredPreferences>) => {
      setStored((current) => {
        const next = { ...current, ...patch };
        store.set(PREFERENCES_KEY, JSON.stringify(next));
        return next;
      });
    },
    [store],
  );
  return {
    reducedMotion: systemReducedMotion || stored.reducedMotion,
    highContrast: systemHighContrast || stored.highContrast,
    quality: stored.quality,
    systemReducedMotion,
    systemHighContrast,
    set,
  };
}

/** The rendered height of an element, following resizes; 0 until it is in the page. */
export function useElementHeight(element: HTMLElement | null): number {
  const [height, setHeight] = useState(0);
  useEffect(() => {
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setHeight(Math.round(entry.contentRect.height));
    });
    observer.observe(element, { box: "border-box" });
    return () => observer.disconnect();
  }, [element]);
  return element ? height : 0;
}

// ----------------------------------------------------------------------------- WebGL

let webglSupport: boolean | null = null;

/** Whether this browser can draw the map; checked once per page load. */
export function hasWebGL(): boolean {
  if (webglSupport !== null) return webglSupport;
  try {
    const canvas = document.createElement("canvas");
    webglSupport = !!(canvas.getContext("webgl2") ?? canvas.getContext("webgl"));
  } catch {
    webglSupport = false;
  }
  return webglSupport;
}

/** For tests: forget the answer so the next check runs again. */
export function resetWebGLCheck() {
  webglSupport = null;
}

// ----------------------------------------------------------------------------- stats

/**
 * Frame statistics arrive about once a second. They go through this small store rather than
 * page state so only the readout re-renders, not the panels around the map.
 */
export function createStatsStore() {
  let current: SceneStats | null = null;
  const listeners = new Set<() => void>();
  return {
    set(stats: SceneStats) {
      current = stats;
      for (const listener of listeners) listener();
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    get: () => current,
  };
}

export type StatsStore = ReturnType<typeof createStatsStore>;

export function useStats(store: StatsStore): SceneStats | null {
  return useSyncExternalStore(store.subscribe, store.get, store.get);
}
