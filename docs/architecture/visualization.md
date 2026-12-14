# Research Map

| Field | Value |
|---|---|
| Document | Research Map |
| Version | 1.0 |
| Date | 2026-12-14 |
| Owner | Research experience |
| Status | Implemented (milestone M9) |
| Related | [ADR-028](../adr/0028-research-map-scene-read-model-and-engine.md), [Scientific Knowledge Graph](knowledge-graph.md) §9.1, [Web Research Workspace](web-workspace.md), [Architecture Charter](architecture-charter.md) §2, ADR-003 |

The research map (`/w/:w/map`) shows a workspace's knowledge graph as a space a person can move through: papers and the methods, datasets, metrics, tasks and researchers they connect to. It is a view of records the other screens already show. Positions are layouts, never findings, and every line on the map opens to the statements and quoted passages it stands for. No task needs it: the same nodes and links are a table one click away, and every journey of the workspace works without it (ADR-003).

The page lives in `apps/web/src/features/map`; the engine that draws it is `packages/scene` (ADR-028); the data comes from the scene read model of the knowledge graph ([knowledge-graph.md §9.1](knowledge-graph.md#91-the-scene-the-graph-shaped-to-be-drawn-m9)).

---

## 1. Views

Each view answers one question. The view is in the URL (`view=`), so a link reopens it.

| View | What a position means | What it is for |
|---|---|---|
| Galaxy (default) | Nodes of the same community (theme) of the current GraphRAG build sit together; the community level is chosen in the filters, finest by default. When the graph changed after the theme build, the filters say so. | The shape of the corpus: which themes exist and what joins them |
| Relations | The focus node at the centre, its direct links on the first ring, two hops on the second, and so on | Everything around one paper or entity. The focus is the selected node, or the `focus` of the URL |
| Timeline | Left to right by year: a paper's year, or for an entity the year of the first paper that names it (`first_year`) | How work builds on earlier work; the year range filter narrows it |
| Semantic | Papers placed by a principal-component projection of their text vectors; entities among the papers that mention them | Papers whose text resembles each other. **Always captioned** with what the positions reflect: "Positions reflect shared words (feature-hashing embedder), not meaning." for the built-in hashing embedder, "Nearness reflects text-embedding similarity, not a scientific finding." for a real embedding model, with how many papers were placed and the share of variance the three axes keep. When the API skipped the projection (too few papers, no index), the page says why and shows the galaxy layout |
| Evidence canvas | A node, the nodes its links join it to, and one diamond per quoted passage hanging off the neighbour it is evidence for | Seeing the passages behind every link of one node at once. Built in the browser (§3); with nothing selected it offers a search |

Three displays apply to every view (`display=`): **3D** (orbit, zoom), **2D** (the same layout seen from above, no orbiting) and **Table** (§5). A browser without WebGL gets the table and a notice saying why.

## 2. Reading the map

| Mark | Meaning |
|---|---|
| Shape and colour of a node | Its kind: sphere for a paper, octahedron for a method or model, box for a dataset or benchmark, tetrahedron for a metric, cone for a task, icosahedron for a researcher or institution, a small diamond for an evidence span. Shape carries the kind on its own, so colour is never the only cue. The legend in the filters shows each glyph |
| Size of a node | The log of its number of links |
| Red ring | A retracted paper |
| Colour of a line | The family of its predicate: citation, method lineage, data and evaluation, people and institutions, record structure |
| Line pattern | The review state of the statements behind it: solid and bright for accepted, dashed for waiting for review, long dashes for mixed states, red-tinted for disputed, faint red dashes for rejected (the API leaves rejected statements out unless asked). Structural links (a mention, a reported result) are thin and dim: they restate a record and are never reviewed |
| Flowing particles | Direction of a statement, from subject to object; none on structural links, none under reduced motion |

Nearness is never similarity outside the semantic view, and not a finding inside it.

## 3. Data flow

1. `GET /graph/scene?granularity=&limit=&project_id=` returns the slice (`useGraphScene`). `model.ts` turns it into the engine's `SceneGraph`: a node's year is its `first_year`, its group the community at the chosen level, its review state one summary of the statuses the API counted (verified counts as accepted; differing states are `mixed`; structural edges have none). Lookups back to the API records keep every drawn element explainable.
2. **Progressive loading.** When the slice was cut short (`truncated`), a banner says how many of how many nodes are shown. "Load neighbourhood" on a node asks for `focus_node_id` with `depth=2`, and the answer is merged into the map (records are the same wherever they were loaded from, so the first copy of each id is kept). A link naming a node outside the slice loads that node's neighbourhood the same way and selects the node the API anchored it to; if the API does not know it, the page says so.
3. **Filters** (§4) never move anything: they produce the sets of visible nodes and links, and the engine fades the rest where they stand. They are memoised on their own fields, so changing the selection does not rebuild them.
4. **Semantic positions** come from `GET /graph/scene/semantic`, matched to paper nodes by the paper id.
5. **Evidence canvas.** For the focus node, the page asks `GET /graph/edges/evidence` for the graph edges behind its links (statements before structural links, the best evidenced first, at most 100), then builds a scene of the focus, its neighbours and one `evidence` node per quoted span (`evidenceCanvas.ts`). A span that supports several statements is one node listing them all. It is laid out with the relations layout.
6. **The engine** (`ResearchScene`) is loaded with `React.lazy`, so three.js arrives only when a map is drawn. Selection, hover, filtering and path highlighting change instance attributes, never the mounted scene. The page measures its floating panels and passes them as `viewInsets`, so the camera centres the map in the space they leave.

**Every line resolves to evidence.** Selecting a link opens the inspector with its predicate, its two ends, the number of statements and evidence spans, and a review badge per status. The statements come from `GET /graph/edges/evidence` with each quoted passage, its pages and kind, and an "Open in PDF" link to the reader at that span (`/w/:w/read/:version?span=`). A scene edge lists at most 50 of its graph edges, so a heavier link says "Showing 50 of N statements". A structural link says it restates a record and has nothing to review.

## 4. URL state

Shareable context lives in the URL (charter, state ownership); defaults are left out, and anything unreadable falls back to its default (`urlState.ts`).

| Parameter | Meaning | Default |
|---|---|---|
| `view` | `galaxy`, `relations`, `timeline`, `semantic`, `evidence` | `galaxy` |
| `display` | `3d`, `2d`, `table` | `3d` |
| `node`, `edge` | The selection; a link shows in the inspector in front of its node | none |
| `focus` | Centre of the relations view and the evidence canvas, when not the selected node | none |
| `target` | The other end of a path from the selected node | none |
| `level` | Community level of the galaxy | the finest level |
| `kinds` | Node kinds shown (comma-separated) | all |
| `families` | Link families shown | all |
| `status` | Review states shown: `accepted`, `proposed`, `disputed`, `mixed` (rejected statements are hidden whenever this is set) | all |
| `structural=0` | Hide mentions and reported results | shown |
| `from`, `to` | Year range; undated nodes are never hidden by it | none |
| `mindeg` | Minimum number of links | 0 |
| `project` | Limit the map to a project's papers (server) | whole workspace |
| `grain` | `research` (records folded into their paper) or `records` (server) | `research` |
| `limit` | Most connected nodes loaded: 500, 2000 or 5000 (server) | 2000 |

Neighbourhoods loaded on top of the slice are not in the URL; a link reopens the base slice and, if it names a node outside it, that node's neighbourhood.

## 5. Inspector, path finding and table

- **Node:** kind, year or first year, venue, community, links, a retracted warning. Actions: open its page (paper, entity, or the reader for a version), fly to it, centre the relations view on it, open its evidence canvas, load its neighbourhood (when the map is cut short). Its linked nodes are grouped by predicate and direction, statements first, each with a button to the link's evidence.
- **Quote** (a span in the evidence canvas): the passage, "Open in PDF", and the statements it supports.
- **Path finding:** pick a second node; a breadth-first search over what the map shows (links followed either way, deterministic) highlights the shortest path and lists its steps, or says "No path in the loaded map" (`pathfinding.ts`).
- **Table:** nodes and links as sortable tables (name, kind, year, links, theme; from, link, to, statements, evidence, review). Rows select exactly as the canvas does. The table shows the first 500 rows of the filtered set and says so.

## 6. Accessibility and preferences

| Key | Action (with the map focused; `/` works anywhere) |
|---|---|
| `/` | Find a node |
| `Esc` | Clear the selection |
| `f` | Fly to the selected node |
| `r` | Frame the whole map |
| `+` / `−` | Zoom |
| `n` / `p` | Next or previous linked node |
| `Enter` | Open the selected node's page |

- The canvas has a label naming the view and its counts; the selection is announced in a live region ("Selected link: … cites …; 3 statements, 15 evidence spans."). The inspector, filters and table are ordinary HTML.
- **Reduced motion** (system setting or toggle): no drifting, particles or camera flights. **High contrast** (system setting or toggle): no glow, opaque thicker lines, brighter labels. **Quality**: automatic (steps down when the frame rate stays low), high, balanced or low. The three are kept on the device (`localStorage`, `ri.map.preferences`); a system setting cannot be turned off from the page.
- The map is always a dark space, in the light theme too; its panels are glass over it. Below 1024 px the filters open as a side sheet and the inspector as a bottom sheet; on a phone the view and display switches show icons with their names read aloud.

## 7. Performance

Measured with the `/lab/scene` harness (a synthetic graph, no API; `?nodes=&edges=&layout=&quality=&dimensions=`) on an Intel UHD integrated GPU through ANGLE (Direct3D 11), headless Chromium, 1440×900:

| Scene | Frame rate |
|---|---|
| Galaxy, 5,000 nodes, high quality | 40–49 FPS |
| Galaxy or timeline, 5,000 nodes, balanced | 52–60 FPS |
| 5,000 nodes, low quality | 86 FPS |

Draw calls stay between 38 and 70 whatever the number of nodes: one instanced mesh per node geometry, one batched line draw, one point draw for particles. On the local corpus (85 nodes, 292 links) the page itself showed 55–60 FPS at high quality with glow and about 127 FPS in high contrast, same hardware.

The production build keeps three.js, React Three Fiber and the engine in one chunk (about 1.38 MB, 421 kB gzipped) that only the lazy `MapCanvas` and the scene lab import; the application's main chunk does not contain it. The page reads node styles from `@research/scene/styles`, which has no three.js dependency.

## 8. Tests

| Test | What it covers |
|---|---|
| `src/features/map/model.test.ts` | Review-state summary, community levels, the scene model, merging neighbourhoods |
| `src/features/map/filters.test.ts` | Visible sets (kinds, families, review, structural, years, degree, text), facets |
| `src/features/map/urlState.test.ts` | Parsing, defaults, invalid values, round trip, filter keys |
| `src/features/map/pathfinding.test.ts` | Shortest paths either way, determinism, hidden nodes and links |
| `src/features/map/evidenceCanvas.test.ts` | Which evidence is requested, the canvas built from it, shared spans |
| `src/features/map/search.test.ts` | Node search ranking |
| `src/test/journeyMap.test.tsx` | A link's statements and quotes, and "Open in PDF" landing on the reader at the span; a structural link; no remount while the selection changes; the semantic caption and its fallback; table selection; the WebGL fallback; the cut-short banner and a merged neighbourhood; an unbuilt graph |
| `packages/scene` | Layouts, engine model, picking, worker runner, styles, view insets |

The journey test replaces the engine with a stand-in that draws nodes and links as buttons, since jsdom has no WebGL.

## 9. Limits

| Limit | Consequence |
|---|---|
| Labels can overlap at the centre of a dense view | Labels are decluttered by priority, but a busy centre still crowds; the inspector and table name everything |
| Loaded neighbourhoods are not in the URL | A shared link reopens the base slice, not the grown map |
| The table shows at most 500 rows of the filtered set, sorted within them | Narrow with the filters to reach the rest |
| The semantic view needs at least three papers with indexed text | Otherwise it says why and shows the galaxy |
| The frame-rate figures are from one integrated GPU, headless | Other hardware has not been profiled |
| The community grouping follows the last theme build | When the graph moved on, the galaxy says the themes are from an older build; rebuild them on the Themes page |
