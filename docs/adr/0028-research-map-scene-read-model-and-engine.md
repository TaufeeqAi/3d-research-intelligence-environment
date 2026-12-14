# ADR-028: A bounded scene read model and an instanced, worker-laid-out research map

| Field | Value |
|---|---|
| ID | ADR-028 |
| Title | A bounded scene read model and an instanced, worker-laid-out research map |
| Status | Proposed |
| Date | 2026-12-14 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M9 3D visualization |

## Context

ADR-003 chose Three.js through React Three Fiber and fixed the seam: the `scene` package receives graph DTOs, emits interaction events and owns no scientific state. ADR-008 made the knowledge graph a PostgreSQL projection whose nodes include the records of a paper (paper versions, experiments, results) and whose edges are either statements of the ontology, each with a basis, a review status and evidence spans, or structural edges that restate a record. The master plan lists the views to build (Research Galaxy, Relationship Explorer, Semantic Map, Research Timeline, Comparison Matrix, Evidence Canvas) and the exit gate: every important visual relation resolves to canonical evidence, usability and performance are tested, and 3D does not materially degrade research tasks.

Three facts shape the design:

- The raw projection is the wrong grain for a map. A paper is reached from a method through `paper → version → experiment → result → method`; drawn as is, results outnumber everything else and the map shows bookkeeping, not research.
- The traversal endpoints are bounded to 500 nodes (ADR-008), which suits neighbourhoods but not an overview, and the plan's performance scenario is 5,000 nodes.
- The local workspace embedder may be the hashing embedder, whose vectors measure shared words. A "semantic" map built from them must not be read as similarity of meaning.

## Problem

What does the client receive to draw a research map, how is each drawn relation traced back to its evidence, and how does the engine stay fast and accessible at the target scale?

## Decision

**Read model**

- `GET /workspaces/{w}/graph/scene` returns a bounded slice of the current projection. At the default `research` grain, every record of a paper is anchored to its paper node; edges are aggregated by (anchored source, anchored target, predicate); self-loops are dropped. So the map shows papers and entities, and `result → metric MEASURED_WITH` becomes `paper → metric MEASURED_WITH`. The `records` grain returns the projection unaggregated.
- Each scene edge must carry what it stands for: the number of graph edges aggregated (`weight`), the review statuses of its statements, the count of distinct evidence spans and the identifiers of its graph edges. The client must not draw a relation it cannot trace back this way.
- The slice is bounded to at most 5,000 nodes. Above the limit, nodes are ranked by degree, the response says it was cut short (`truncated`, with totals), and a focused request (`focus_node_id`, `depth` 1–3) loads the neighbourhood of a node so the client can grow the map progressively.
- Rejected statements are left out unless asked for. Project scope follows the existing graph rules.
- `GET /workspaces/{w}/graph/edges/evidence` turns graph edge identifiers into the statements behind them, with the quoted text of each evidence span and its location, so the inspector can open the PDF at the span.
- `GET /workspaces/{w}/graph/scene/semantic` places papers by a principal component projection of their mean chunk vector, and states its basis: `lexical` for the hashing embedder (shared words), `embedding` otherwise. The page must show that basis next to the map and must not describe nearness as similarity.

**Engine**

- Nodes are drawn with one instanced mesh per geometry; edges with one batched line draw; flow particles with one point draw animated in a shader. No component is created per node or edge, and selection, hover, filtering and highlighting change instance attributes or uniforms, never the mounted scene.
- Layouts (galaxy, relations, timeline, semantic) are pure functions run in a Web Worker, with an in-thread fallback. A layout change animates between positions; filters fade elements without re-running the layout.
- Node identity is carried by geometry as well as colour; edge review state by line treatment as well as colour. The categorical palette is validated for colour-vision deficiency against the dark canvas.
- Reduced motion turns off idle rotation, particles and camera animation. High contrast turns off glow and draws opaque, thicker lines. Quality steps down automatically when the frame rate stays low.
- Every view has a 2D projection and a table of the same rows; keyboard and search select nodes; the inspector is ordinary accessible HTML.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Draw the raw projection and aggregate in the browser | Ships results and versions that the map hides anyway, and duplicates the anchoring rule in TypeScript. Wins if clients need to switch grain without a round trip. |
| Reuse the neighbourhood endpoint for the overview | Bounded to 500 nodes and to one start node; no aggregation; no community membership. |
| A 2D WebGL graph library for every view | Kept as the 2D projection of the same engine instead of a second renderer; a separate library would not share selection, styling or picking. |
| Layout on the server | Moves CPU per request to the API and gives up animated layout changes. Wins when the slice grows beyond what a worker lays out in a few seconds. |
| UMAP or t-SNE for the semantic map | Non-linear projections exaggerate clusters and are less stable across runs; PCA is deterministic and its explained variance can be reported. Revisit with a real embedding model and a user study. |

## Consequences

**Positive**

- One request draws the map; one more resolves any edge to quoted evidence.
- The engine meets its frame budget by construction: draw calls do not grow with the graph.
- The views share one engine, so selection, styling and accessibility behave the same in each.

**Negative / costs**

- The scene endpoint reads the whole current projection of a workspace for each request; at large scale it needs a cache keyed by projection version and review changes, or SQL-side aggregation.
- The semantic map reads chunk vectors from the vector index on each request.
- Custom shaders and instanced picking are more code to own than per-node components.

## Security implications

The endpoints are read-only and pass through `open_workspace` with READ permission and row-level security, like every graph read. Labels and quotes are rendered as text (canvas glyphs or React text nodes), never as HTML. The evidence endpoint bounds its input to 100 identifiers.

## Operational implications

The `/lab/scene` page renders a synthetic graph with a frame-rate and draw-call readout; it calls no API and is the performance harness for reference hardware. Frame rate is reported by the scene through `onStats`.

## Migration implications

Additive: new endpoints and a rewritten `scene` package. The earlier sample scene on the explore page is replaced by the research map; the list-based explorer stays.

## Validation criteria

- [ ] Anchoring, aggregation, truncation and stable edge identifiers are unit tested (`backend/tests/unit`), and the endpoints are integration tested with scope, permissions and limits.
- [ ] Every edge in the map opens its statements and evidence quotes in the inspector (web test and end-to-end check on the local corpus).
- [ ] 5,000 synthetic nodes hold the frame-rate target on named reference hardware (`/lab/scene?nodes=5000`); draw calls stay constant as nodes grow.
- [ ] Selecting a node does not remount the scene (component test).
- [ ] Reduced motion, high contrast, the 2D projection and the table view work in every mode (web tests).
- [ ] The semantic map shows its basis, and says "shared words" for the hashing embedder (web test).

## Reconsider when

A workspace's projection exceeds 50,000 nodes or the scene request exceeds one second at the 95th percentile, or profiling on reference hardware misses 30 FPS at 5,000 nodes.

## Related documents

- ADR-003, ADR-008, ADR-013
- [Knowledge graph](../architecture/knowledge-graph.md)
- [Research map](../architecture/visualization.md)
