# ADR-003: Three.js with a compatible React Three Fiber release for 3D

| Field | Value |
|---|---|
| ID | ADR-003 |
| Title | Three.js with a compatible React Three Fiber release for 3D |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M9 3D visualization (package scaffold in M1) |

## Context

The product offers optional spatial views: Research Galaxy, Relationship Explorer, Semantic Map, Research Timeline, Comparison Matrix and Evidence Canvas. These are navigation aids over derived data. Spatial proximity is **not** a scientific relationship, and every important visual relation must resolve to canonical evidence. All core research tasks must also be possible without 3D (2D views, tables and text remain first-class). The frontend is React (ADR-002).

## Problem

Which rendering stack should the `scene` package use, and how is it isolated from scientific data?

## Decision

- Use **Three.js** through **React Three Fiber (R3F)**, pinned to the R3F release that officially supports the React version in use (React 19 and R3F 9 are the proposed pair; compatibility is verified when lockfiles are created in M1).
- The `scene` package **receives normalized graph DTOs and emits interaction events** (select, hover, filter, path request). It never fetches data, owns canonical graph state or decides scientific meaning.
- Performance techniques are part of the design from the start: instanced meshes, level of detail, frustum culling, worker-based layout, progressive neighbourhood loading, aggregated clusters and on-demand labels. The full corpus is never loaded into the browser.
- Every 3D view has a 2D or tabular equivalent for the same task, plus keyboard navigation and reduced-motion support.
- Build order: 2D relationship graph first, then 3D nodes, typed edges, selection, filters, clusters, timeline, evidence canvas.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Plain Three.js without R3F | Imperative scene code fights React state management; harder to share UI state with the rest of the app. |
| Babylon.js | Capable engine, but weaker fit with the React component model used across the app. |
| 2D-only graph libraries (e.g. Cytoscape-style or WebGL 2D renderers) | Kept as the accessible baseline; they do not cover spatial exploration modes. 2D may turn out to be enough (see "Reconsider when"). |
| deck.gl | Strong for large point layers; less suited to interactive node-edge exploration with rich selection. Can be revisited for the Semantic Map if profiling favours it. |

## Consequences

**Positive**

- Declarative scenes that share state patterns with the rest of the React app.
- A clean seam: the renderer can change without touching scientific logic.

**Negative / costs**

- R3F and React releases must be upgraded together; version pinning is required.
- Large-scene performance needs dedicated profiling on named reference hardware.

## Security implications

The scene renders only data the API has already authorized. Labels and tooltips render text safely (no HTML injection from extracted paper content).

## Operational implications

Frontend performance metrics (frame time, load time for a neighbourhood) are reported through `packages/telemetry`. Reference hardware for performance tests is named and recorded.

## Migration implications

Because the scene consumes DTOs and emits events, replacing the renderer affects only `packages/scene`.

## Validation criteria

- [ ] A scene with 5,000 test nodes holds a 60 FPS target and never drops below 30 FPS on the named reference hardware (provisional; recalibrated after profiling in M9).
- [ ] Selecting a node does not remount the scene (component test).
- [ ] Every edge type shown opens its evidence or inference basis (end-to-end test).
- [ ] Every core user journey passes with 3D disabled (M8 exit check). Journeys A, B and C pass in the web app's journey tests, which never load the 3D view; D and E have no screens until their API exists (M7).

## Reconsider when

A usability study shows 3D gives no measured benefit over 2D or tables for the tasks it targets, or profiling shows R3F cannot meet the performance target.

## Related documents

- ADR-002, ADR-008
- [Scientific Ontology](../research/scientific-ontology.md) §1 principle 7
