import { EDGE_FAMILIES, type EdgeFamilyId } from "@research/scene/styles";

import { REVIEW_FILTERS, type MapFilters, type ReviewFilter } from "./filters";

/**
 * The map's shareable context lives in the URL (architecture charter, state ownership): a link
 * reopens the same view, selection and filters. Defaults are left out so links stay short, and
 * anything unreadable falls back to its default rather than breaking the page.
 */

export const MAP_VIEWS = ["galaxy", "relations", "timeline", "semantic", "evidence"] as const;
export type MapView = (typeof MAP_VIEWS)[number];

export const MAP_DISPLAYS = ["3d", "2d", "table"] as const;
export type MapDisplay = (typeof MAP_DISPLAYS)[number];

export const MAP_GRAINS = ["research", "records"] as const;
export type MapGrain = (typeof MAP_GRAINS)[number];

export const MAP_LIMITS = [500, 2000, 5000] as const;
export type MapLimit = (typeof MAP_LIMITS)[number];

export interface MapState {
  view: MapView;
  display: MapDisplay;
  /** The selected node. */
  node: string | null;
  /** The selected edge; shown in the inspector in front of the node. */
  edge: string | null;
  /** The centre of the relations view and the evidence canvas, when not the selected node. */
  focus: string | null;
  /** Community level for the galaxy; null uses the finest level the index has. */
  level: number | null;
  kinds: string[] | null;
  families: EdgeFamilyId[] | null;
  status: ReviewFilter[] | null;
  structural: boolean;
  from: number | null;
  to: number | null;
  mindeg: number;
  project: string | null;
  grain: MapGrain;
  limit: MapLimit;
  /** The other end of a path from the selected node. */
  target: string | null;
}

export const DEFAULT_MAP_STATE: MapState = {
  view: "galaxy",
  display: "3d",
  node: null,
  edge: null,
  focus: null,
  level: null,
  kinds: null,
  families: null,
  status: null,
  structural: true,
  from: null,
  to: null,
  mindeg: 0,
  project: null,
  grain: "research",
  limit: 2000,
  target: null,
};

const FAMILY_IDS = EDGE_FAMILIES.map((family) => family.id);

function oneOf<T extends string | number>(value: unknown, options: readonly T[], fallback: T): T {
  return options.includes(value as T) ? (value as T) : fallback;
}

function integer(value: string | null, min: number, max: number): number | null {
  if (value === null || !/^-?\d+$/.test(value)) return null;
  const parsed = Number(value);
  return parsed >= min && parsed <= max ? parsed : null;
}

function list(value: string | null): string[] | null {
  if (value === null) return null;
  const items = [
    ...new Set(
      value
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  ];
  return items;
}

function listOf<T extends string>(value: string | null, options: readonly T[]): T[] | null {
  const items = list(value);
  return items === null ? null : items.filter((item): item is T => options.includes(item as T));
}

function text(value: string | null): string | null {
  const trimmed = value?.trim();
  return trimmed ? trimmed : null;
}

export function parseMapState(params: URLSearchParams): MapState {
  const from = integer(params.get("from"), 1000, 3000);
  const to = integer(params.get("to"), 1000, 3000);
  return {
    view: oneOf(params.get("view"), MAP_VIEWS, DEFAULT_MAP_STATE.view),
    display: oneOf(params.get("display"), MAP_DISPLAYS, DEFAULT_MAP_STATE.display),
    node: text(params.get("node")),
    edge: text(params.get("edge")),
    focus: text(params.get("focus")),
    level: integer(params.get("level"), 0, 100),
    kinds: list(params.get("kinds")),
    families: listOf(params.get("families"), FAMILY_IDS),
    status: listOf(params.get("status"), REVIEW_FILTERS),
    structural: params.get("structural") !== "0",
    // A reversed range is read the right way round rather than showing nothing.
    from: from !== null && to !== null ? Math.min(from, to) : from,
    to: from !== null && to !== null ? Math.max(from, to) : to,
    mindeg: integer(params.get("mindeg"), 0, 100_000) ?? 0,
    project: text(params.get("project")),
    grain: oneOf(params.get("grain"), MAP_GRAINS, DEFAULT_MAP_STATE.grain),
    limit: oneOf(Number(params.get("limit")), MAP_LIMITS, DEFAULT_MAP_STATE.limit),
    target: text(params.get("target")),
  };
}

/** The URL query for a state, defaults omitted, keys in a fixed order. */
export function serializeMapState(state: MapState): URLSearchParams {
  const params = new URLSearchParams();
  const put = (key: string, value: string | number | null, fallback: string | number | null) => {
    if (value !== null && value !== fallback) params.set(key, String(value));
  };
  put("view", state.view, DEFAULT_MAP_STATE.view);
  put("display", state.display, DEFAULT_MAP_STATE.display);
  put("node", state.node, null);
  put("edge", state.edge, null);
  put("focus", state.focus, null);
  put("target", state.target, null);
  put("level", state.level, null);
  if (state.kinds) params.set("kinds", state.kinds.join(","));
  if (state.families) params.set("families", state.families.join(","));
  if (state.status) params.set("status", state.status.join(","));
  if (!state.structural) params.set("structural", "0");
  put("from", state.from, null);
  put("to", state.to, null);
  put("mindeg", state.mindeg, 0);
  put("project", state.project, null);
  put("grain", state.grain, DEFAULT_MAP_STATE.grain);
  put("limit", state.limit, DEFAULT_MAP_STATE.limit);
  return params;
}

/** The client-side filters a state describes. */
export function filtersOf(state: MapState, labelText = ""): MapFilters {
  return {
    kinds: state.kinds ? new Set(state.kinds) : null,
    families: state.families ? new Set(state.families) : null,
    review: state.status ? new Set(state.status) : null,
    structural: state.structural,
    yearFrom: state.from,
    yearTo: state.to,
    minDegree: state.mindeg,
    text: labelText,
  };
}

/**
 * The filter fields of a state as one string: equal strings mean equal filters, so the page can
 * memoise on it and not rebuild the visible sets when only the selection changed.
 */
export function filterKey(state: MapState, labelText = ""): string {
  return JSON.stringify([
    state.kinds,
    state.families,
    state.status,
    state.structural,
    state.from,
    state.to,
    state.mindeg,
    labelText,
  ]);
}

/** The filters a key from `filterKey` stands for. */
export function filtersFromKey(key: string): MapFilters {
  const [kinds, families, status, structural, from, to, mindeg, labelText] = JSON.parse(key) as [
    string[] | null,
    EdgeFamilyId[] | null,
    ReviewFilter[] | null,
    boolean,
    number | null,
    number | null,
    number,
    string,
  ];
  return filtersOf(
    { ...DEFAULT_MAP_STATE, kinds, families, status, structural, from, to, mindeg },
    labelText,
  );
}

/** True when any filter hides something, so the rail can offer to clear them. */
export function hasFilters(state: MapState): boolean {
  return (
    state.kinds !== null ||
    state.families !== null ||
    state.status !== null ||
    !state.structural ||
    state.from !== null ||
    state.to !== null ||
    state.mindeg > 0
  );
}

export const CLEARED_FILTERS: Pick<
  MapState,
  "kinds" | "families" | "status" | "structural" | "from" | "to" | "mindeg"
> = {
  kinds: null,
  families: null,
  status: null,
  structural: true,
  from: null,
  to: null,
  mindeg: 0,
};
