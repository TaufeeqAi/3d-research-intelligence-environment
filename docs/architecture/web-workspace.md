# Web Research Workspace

| Field | Value |
|---|---|
| Document | Web Research Workspace |
| Version | 1.1 |
| Date | 2026-12-14 |
| Owner | Research experience |
| Status | Implemented (milestone M8, with the screens of M6; journeys D and E wait for M7) |
| Related | [Product Requirements](../product/product-requirements.md) §3, [Architecture Charter](architecture-charter.md) §2, [Retrieval](retrieval.md), [Scientific Knowledge Graph](knowledge-graph.md), [GraphRAG and Corpus Intelligence](graphrag.md), [Domain Specification](../research/domain-specification.md) §6, ADR-002, ADR-003, ADR-013, ADR-019, ADR-020, ADR-022, ADR-023, ADR-024 |

This document describes the research screens of the web application (`apps/web`): what each screen does, which API it uses, how state is kept, how PDFs are shown with their evidence, how answers stream, and how results are compared. The desktop shell loads the same application (ADR-002, ADR-019).

---

## 1. Journeys and screens

Every journey below works in lists, tables and the PDF reader alone. The 3D explorer is not needed for any of them (charter §2, ADR-003).

| Requirement | Screen | State |
|---|---|---|
| A1 Create a workspace and a project, upload PDFs | Workspaces, Library (upload panel), Projects | Done |
| A2 Ingestion state, failed stage, retry | Library upload list, Ingestion | Done |
| A3 The same file twice is one version | Upload list says "Already in the library" | Done |
| A4 Questions, methods, datasets, metrics, results with conditions, limitations, claims, each with its review status | Paper: Claims, Results, Research questions, Methods/datasets/metrics tabs | Done |
| A5 Every accepted item opens the PDF at its highlighted span | "Open in PDF" on every item, the reader | Done |
| A6 Unverified items only in a labelled tray | "Unverified: waiting for review" tray on every list; rejected items folded away | Done |
| B1 Browse papers, methods, datasets, metrics, researchers | Library, Entities (type filter, search), entity page | Done |
| B2 Every relationship opens to its evidence or inference basis | Relationship items, "Why?" in Explore | Done |
| B3 Citation paths between two papers | Explore (paths between any two nodes), paper Citations tab | Done |
| B4 Graph views optional | No screen needs 3D | Done |
| C1 Progress while the answer is built | Project → Ask (streamed stages) | Done |
| C2 Every assertion cites a span | Numbered citations, sources with passages and "Open in PDF" | Done |
| C3 Numbers with key conditions and comparability | Project → Compare results; "Reported results" in an answer and in search | Done: the matrix, and since M6 every answer about reported results, show each number with its conditions and comparability; a statement that states a reported value links to its row |
| C4 Counter-evidence and caveats, what was searched | "Left out" with reasons, "What was searched" with limitations | Partly: no counter-evidence search yet (M7); the answer says so in its limitations |
| C5 Save and export with citations intact | Project → Saved answers, "Export as Markdown" | Done |
| D1–D4 Disagreement | — | Waits for conflict assessment (M7) |
| E1–E4 Hypotheses | — | Waits for hypotheses and gaps (M7) |

## 2. Routes

Shareable context lives in the URL (charter, state ownership): a link to a reader position, a comparison with its reference row or a saved answer opens the same view for a colleague with access.

| Path | Screen |
|---|---|
| `/sign-in?next=` | Development sign-in (`next` must be an internal path) |
| `/system` | API and dependency health, sample 3D preview |
| `/` | Workspaces; create one where the role allows |
| `/w/:w/library` | Papers, upload |
| `/w/:w/ingestion?state=` | Ingestion history with retry, approve and cancel |
| `/w/:w/papers/:p?version=&tab=` | A paper: overview, claims, results, research questions, relationships, citations |
| `/w/:w/read/:version?page=&span=&claim=` | The PDF reader at a page, a span or a claim's evidence |
| `/w/:w/evidence/:span` | Resolves a span to its version, then opens the reader |
| `/w/:w/review` | Review queues for claims and relationships |
| `/w/:w/entities?type=&q=`, `/w/:w/entities/:e` | Entities, possible duplicates, merges and their history |
| `/w/:w/explore?node=&target=` | Neighbourhood of a node and paths to another |
| `/w/:w/themes?level=&q=`, `/w/:w/themes/:community` | Themes of the corpus (GraphRAG communities) and one theme with its findings and members (M6) |
| `/w/:w/projects`, `/w/:w/projects/:p/{papers,ask,search,results,runs}` | Projects and their sections |
| `/w/:w/projects/:p/results?metric=&reference=` | The comparison matrix |
| `/w/:w/projects/:p/runs/:run` | A saved answer |

The browser build uses real paths (`BrowserRouter`). The desktop build (`--mode desktop`) uses hash routes, because the shell serves files and only the hash part of its URL is free to change.

## 3. State

| State | Owner |
|---|---|
| Records from the API | TanStack Query cache, keyed by workspace (`["w", workspaceId, …]`) |
| Shareable view context (page, span, tab, metric, reference, node) | The URL |
| Sign-in subject | `localStorage` (`ri.devSubject`); the whole query cache is cleared when it changes, so nothing read as one person is shown to the next |
| Form drafts, open panels | Component state |

Role checks in the client (`useCan`) only decide which actions are offered. The API checks every request itself (ADR-017).

## 4. The PDF reader

The reader fetches the stored PDF (`GET /workspaces/{w}/assets/{id}/content`) as bytes and draws one page at a time with pdf.js in the browser (ADR-023):

- The page is painted to a canvas at the device pixel ratio, with pdf.js's text layer over it, so the text can be selected, found with the browser's search and read by assistive technology.
- Evidence boxes are stored in points from the top-left corner of the parser's page (`pdf_points_origin_top_left`). `geometry.ts` turns them into PDF user space using the page's visible area and pdf.js maps them onto the rendered page; the reader draws a highlight over each box and scrolls the first into view.
- The outline lists the sections the parser read; the evidence panel shows the span, its review state and the result of re-running the location checks (`GET /spans/{id}/resolution`). A claim opened from a list shows each of its evidence spans.
- pdf.js is loaded only when a PDF is opened, in its own chunk with its worker.

## 5. Asking a question

`POST /workspaces/{w}/projects/{p}/research-runs/stream` runs the same pipeline as `research-runs` (ADR-022) and reports each stage as a server-sent event: `started` (papers in scope), `retrieved` (passages, mode, queries), `drafted` (statements), `checked` (supported and left out), then `completed` with the stored run, or `error` with a problem document. A comment line every 15 seconds keeps proxies from closing a quiet connection.

- Access to the project is checked before the stream starts, so a refused request gets an ordinary error response.
- The run is stored whether or not the client keeps listening. "Stop waiting" closes the connection; the answer appears under Saved answers when it finishes.
- The progress list is a polite live region, so screen readers announce each stage.

The answer view shows the status, the note, each statement with its numbered citations, the sources (paper, version, section, page, the exact passage, its verification state and "Open in PDF"), the statements that were left out with the reason in words, and what was searched. "Export as Markdown" writes the same content with every citation and passage (`lib/export.ts`).

Since M6 ([Retrieval](retrieval.md) §5.1 to §5.3):

- **Reported results.** When the answer is about reported results, a table per metric lists paper, method ("Method not named" when extraction found none), value with the reference row marked, conditions, review status, comparability with the reference, and evidence links. A statement that states a row's value shows it as a chip that leads to the row. The Markdown export writes the same table.
- **Paths.** "What was searched" lists the paths that ran, each with its reason in words ("Passages of the papers", "Reported results", "Knowledge graph", "Themes around the names in the question", "Themes across the papers"), and the themes consulted, each linking to its page with the note that a theme is never a source.
- **Search** offers "Also search" choices for the paths; with none chosen, the router decides. The result says which paths also ran, what routing would have added had a path been enabled, and which themes led the search, with a warning when the theme index is stale or missing.

## 5.1 Themes

`/w/:w/themes` shows the GraphRAG community index of the workspace ([GraphRAG](graphrag.md)):

- the current build: version, counts, how its reports were written ("Assembled from the graph" or "Written by a model", with the model), a warning when the graph changed after the build (the build is still used), the build in progress (polled every 3 seconds) and the last failure;
- "Rebuild the themes" for people who may manage the workspace (a build may cost money);
- the groups of one level, broadest first, with a level choice and a search over titles and summaries.

A theme page says first that a theme is **a guide, not evidence**: its findings each link to the evidence spans they rest on, and only those spans can be cited. It lists the papers and entities of the group, the narrower groups inside it, and the broader group it belongs to.

## 6. Comparing results

`GET /workspaces/{w}/projects/{p}/results?metric_id=&reference_result_id=` returns the results reported for one metric by the latest version of each paper in the project, best value first, without rejected or superseded results. Without `metric_id`, the metric with the most results is used.

With a reference row chosen, every other row carries its comparability with the reference, computed in `domain/analysis/comparability.py` by the rules of Domain Specification §6. The matrix shows:

- the level as a badge with its words, never colour alone;
- the key conditions that differ, the ones that could not be confirmed, conditions that differ only in inferred values (which never decide the level), other differences, and the flags (`copied_baseline`, `conditions_unreviewed`);
- condition cells that differ or are unconfirmed, marked with a visible tint and with hidden text for screen readers.

The table exports as CSV and as a LaTeX `table` environment.

## 7. API additions for the workspace

| Method and path | Purpose |
|---|---|
| `GET /me` | Now also the organization's name and the permissions of each role |
| `GET /workspaces/{w}/paper-versions?ids=` | Paper title and version label for up to 200 versions, to name the paper beside a record |
| `DELETE /workspaces/{w}/projects/{p}/papers/{paper}` | Take a paper out of a project; it stays in the library |
| `GET /workspaces/{w}/relationships?review_status=&predicate=` | The relationship review queue, newest first |
| `GET /workspaces/{w}/projects/{p}/results` | The comparison matrix (§6) |
| `POST /workspaces/{w}/projects/{p}/research-runs/stream` | A question answered with streamed progress (§5) |
| `GET /workspaces/{w}/graphrag`, `POST .../graphrag/builds`, `GET .../graphrag/communities[/{id}]` | Themes (§5.1, M6) |

Relationships now carry `subject_label` and `object_label`, resolved in batches, so lists show names instead of identifiers.

## 8. Accessibility

- Every page has one `h1`, labelled regions and a skip link; the current navigation entry has `aria-current`.
- Status is always written out (badges carry text; comparability and review states are words).
- Forms use visible labels; errors are announced (`role="alert"`), progress is a live region.
- The reader's text layer keeps the PDF readable by assistive technology; highlights are also described in the evidence panel.
- Colours come from the shared tokens, which follow the system's light or dark setting.

## 9. Tests

| Test | What it covers |
|---|---|
| `src/test/journeyA.test.tsx` | Sign-in and return, creating a workspace, uploading a PDF and its ingestion state, ingestion history with failure and retry, the review tray, signing out on an ended session |
| `src/test/journeyB.test.tsx` | Relationships with names and evidence links, an entity's papers, finding a node, its neighbourhood, and paths with their direction |
| `src/test/journeyC.test.tsx` | Streamed progress, the cited answer, left-out statements, what was searched, Markdown export, a refused question, the comparison matrix with a reference row and CSV export, saved answers |
| `src/test/themes.test.tsx` | The theme index with its build state, stale and failed builds, rebuilding by role, a theme as a guide with evidence links; reported results, paths and themes in an answer; search with chosen paths and what routing would add |
| `src/lib/export.test.ts`, `src/features/reader/geometry.test.ts` | Export formats and escaping; span geometry |
| `backend/tests/integration/test_workspace_api.py` | The API additions of §7 against PostgreSQL |
| `backend/tests/unit/domain/test_comparability.py` | The comparability rules |

The page tests render the whole application against a fake API (`src/test/fakeApi.ts`); pdf.js itself is not exercised in them.

## 10. Limits of this milestone

| Limit | Consequence | Planned |
|---|---|---|
| No conflict assessment or hypotheses in the API | Journeys D and E cannot be done yet | M7, then screens for them |
| Results are not reviewed from the web app | There is no review endpoint for results yet; result review states are shown but changed only by the extraction checks | With the results review API |
| Import by DOI or arXiv identifier | Papers are added by PDF upload only | Open |
| Themes are a list, not a map | Communities are browsed as lists and pages; no graph or 3D view of them | With the 3D explorer, optional by design (ADR-003) |
| No counter-evidence search | The answer states it in its limitations | M7 |
| pdf.js has no standard font data or image decoders configured | Pages that rely on non-embedded standard fonts are drawn with fallback fonts; JPEG 2000 images may not show | Ship pdf.js's font and decoder files with the app |
| Development sign-in only | The web app sends `X-Dev-Subject`; deployments need the identity provider sign-in | M10 |
