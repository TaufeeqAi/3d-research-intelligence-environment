import { describe, expect, it } from "vitest";

import {
  CLEARED_FILTERS,
  DEFAULT_MAP_STATE,
  filterKey,
  filtersFromKey,
  filtersOf,
  hasFilters,
  parseMapState,
  serializeMapState,
  type MapState,
} from "./urlState";

const parse = (query: string) => parseMapState(new URLSearchParams(query));

describe("parseMapState", () => {
  it("reads an empty query as the defaults", () => {
    expect(parse("")).toEqual(DEFAULT_MAP_STATE);
  });

  it("reads every parameter", () => {
    expect(
      parse(
        "view=relations&display=2d&node=n1&edge=e1&focus=n2&target=n3&level=1" +
          "&kinds=paper,method&families=citation,lineage&status=accepted,disputed&structural=0" +
          "&from=2019&to=2023&mindeg=2&project=p1&grain=records&limit=500",
      ),
    ).toEqual({
      view: "relations",
      display: "2d",
      node: "n1",
      edge: "e1",
      focus: "n2",
      target: "n3",
      level: 1,
      kinds: ["paper", "method"],
      families: ["citation", "lineage"],
      status: ["accepted", "disputed"],
      structural: false,
      from: 2019,
      to: 2023,
      mindeg: 2,
      project: "p1",
      grain: "records",
      limit: 500,
    } satisfies MapState);
  });

  it("falls back to the default for anything it cannot read", () => {
    const state = parse(
      "view=orbit&display=vr&level=x&from=99&to=abc&mindeg=-1&grain=all&limit=123&node=%20",
    );
    expect(state).toEqual(DEFAULT_MAP_STATE);
  });

  it("keeps only the families and review states it knows", () => {
    const state = parse("families=citation,teleport&status=accepted,rejected,nonsense");
    expect(state.families).toEqual(["citation"]);
    expect(state.status).toEqual(["accepted"]);
  });

  it("reads a reversed year range the right way round", () => {
    const state = parse("from=2024&to=2018");
    expect([state.from, state.to]).toEqual([2018, 2024]);
  });

  it("reads kinds as a list without blanks or repeats", () => {
    expect(parse("kinds=paper,,method,paper").kinds).toEqual(["paper", "method"]);
    // An empty list hides every kind, which is a choice a person can make.
    expect(parse("kinds=").kinds).toEqual([]);
  });
});

describe("serializeMapState", () => {
  it("leaves the defaults out, so links stay short", () => {
    expect(serializeMapState(DEFAULT_MAP_STATE).toString()).toBe("");
  });

  it("writes keys in a fixed order and reads back the same state", () => {
    const state: MapState = {
      ...DEFAULT_MAP_STATE,
      limit: 5000,
      view: "timeline",
      node: "n1",
      kinds: ["paper"],
      structural: false,
      from: 2020,
      mindeg: 3,
    };
    const query = serializeMapState(state).toString();
    expect(query).toBe(
      "view=timeline&node=n1&kinds=paper&structural=0&from=2020&mindeg=3&limit=5000",
    );
    expect(parse(query)).toEqual(state);
  });
});

describe("filter keys", () => {
  it("ignore the selection and the view, so selecting does not rebuild the visible sets", () => {
    const a = { ...DEFAULT_MAP_STATE, kinds: ["paper"] };
    const b = { ...a, node: "n1", edge: "e1", view: "relations" as const };
    expect(filterKey(a, "x")).toBe(filterKey(b, "x"));
    expect(filterKey(a, "x")).not.toBe(filterKey(a, "y"));
  });

  it("stand for the same filters as the state", () => {
    const state: MapState = {
      ...DEFAULT_MAP_STATE,
      kinds: ["paper", "dataset"],
      families: ["citation"],
      status: ["proposed"],
      structural: false,
      from: 2018,
      to: 2022,
      mindeg: 4,
    };
    expect(filtersFromKey(filterKey(state, "diffusion"))).toEqual(filtersOf(state, "diffusion"));
  });
});

describe("hasFilters", () => {
  it("is false for the defaults and after clearing", () => {
    expect(hasFilters(DEFAULT_MAP_STATE)).toBe(false);
    const filtered: MapState = { ...DEFAULT_MAP_STATE, mindeg: 2, kinds: ["paper"], to: 2020 };
    expect(hasFilters(filtered)).toBe(true);
    expect(hasFilters({ ...filtered, ...CLEARED_FILTERS })).toBe(false);
  });

  it("is true when any filter hides something", () => {
    expect(hasFilters({ ...DEFAULT_MAP_STATE, structural: false })).toBe(true);
    expect(hasFilters({ ...DEFAULT_MAP_STATE, to: 2020 })).toBe(true);
    expect(hasFilters({ ...DEFAULT_MAP_STATE, kinds: ["paper"] })).toBe(true);
  });
});
