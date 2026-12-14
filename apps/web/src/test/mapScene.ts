import { graphScene, id, sceneCommunity, sceneEdge, sceneNode } from "./fixtures";

/**
 * A small scene for the map's unit tests:
 *
 *   alpha (paper, 2020) --CITES--> beta (paper, 2022)
 *   alpha --PROPOSES--> gamma (method, undated)
 *   beta --USES_DATASET--> delta (dataset, 2021)
 *   alpha --MENTIONS--> delta (structural)
 *   gamma --COMPARES_AGAINST--> delta (rejected)
 *   omega (paper, 2019), on its own
 */
export const ALPHA = id(1001);
export const BETA = id(1002);
export const GAMMA = id(1003);
export const DELTA = id(1004);
export const OMEGA = id(1005);

export const CITES = id(1101);
export const PROPOSES = id(1102);
export const USES = id(1103);
export const MENTIONS = id(1104);
export const COMPARES = id(1105);

export const BROAD = id(1201);
export const FINE_A = id(1202);
export const FINE_B = id(1203);
export const FINE_EMPTY = id(1204);

export function testScene() {
  return graphScene({
    nodes: [
      sceneNode({
        id: ALPHA,
        label: "Alpha world model",
        canonical_id: id(11),
        paper_id: id(11),
        first_year: 2020,
        year: 2020,
        degree: 3,
        community_ids: [BROAD, FINE_A],
      }),
      sceneNode({
        id: BETA,
        label: "Beta video prediction",
        canonical_id: id(12),
        paper_id: id(12),
        first_year: 2022,
        year: 2022,
        degree: 2,
        retracted: true,
        community_ids: [BROAD, FINE_A],
      }),
      sceneNode({
        id: GAMMA,
        kind: "method",
        node_type: "entity",
        label: "Gamma diffusion",
        canonical_id: id(13),
        paper_id: null,
        first_year: null,
        year: null,
        venue: null,
        degree: 2,
        community_ids: [BROAD, FINE_B],
      }),
      sceneNode({
        id: DELTA,
        kind: "dataset",
        node_type: "entity",
        label: "Delta driving set",
        canonical_id: id(14),
        paper_id: null,
        first_year: 2021,
        year: null,
        venue: null,
        degree: 3,
        community_ids: [BROAD, FINE_B],
      }),
      sceneNode({
        id: OMEGA,
        label: "Omega alone",
        canonical_id: id(15),
        paper_id: id(15),
        first_year: 2019,
        year: 2019,
        degree: 0,
        community_ids: [],
      }),
    ],
    edges: [
      sceneEdge({
        id: CITES,
        source: ALPHA,
        target: BETA,
        predicate: "CITES",
        evidence_count: 1,
        review_statuses: { machine_verified: 1 },
        graph_edge_ids: [id(2101)],
      }),
      sceneEdge({
        id: PROPOSES,
        source: ALPHA,
        target: GAMMA,
        predicate: "PROPOSES",
        evidence_count: 4,
        review_statuses: { proposed: 2 },
        graph_edge_ids: [id(2102), id(2112)],
      }),
      sceneEdge({
        id: USES,
        source: BETA,
        target: DELTA,
        predicate: "USES_DATASET",
        evidence_count: 2,
        review_statuses: { disputed: 1, human_verified: 1 },
        graph_edge_ids: [id(2103)],
      }),
      sceneEdge({
        id: MENTIONS,
        source: ALPHA,
        target: DELTA,
        predicate: "MENTIONS",
        structural: true,
        evidence_count: 9,
        review_statuses: {},
        graph_edge_ids: [id(2104)],
      }),
      sceneEdge({
        id: COMPARES,
        source: GAMMA,
        target: DELTA,
        predicate: "COMPARES_AGAINST",
        evidence_count: 1,
        review_statuses: { rejected: 1 },
        graph_edge_ids: [id(2105)],
      }),
    ],
    communities: [
      sceneCommunity({ id: BROAD, level: 0, title: "World models", size: 4 }),
      sceneCommunity({ id: FINE_A, level: 1, title: "Video", parent_id: BROAD, size: 2 }),
      sceneCommunity({ id: FINE_B, level: 1, title: "Methods", parent_id: BROAD, size: 2 }),
      sceneCommunity({ id: FINE_EMPTY, level: 1, title: "Empty", parent_id: BROAD, size: 0 }),
    ],
    community_index_version: 2,
  });
}
