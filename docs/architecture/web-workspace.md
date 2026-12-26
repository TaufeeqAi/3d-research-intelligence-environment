# Web Research Workspace

| Field | Value |
|---|---|
| Document | Web Research Workspace |
| Version | 1.4 |
| Date | 2026-12-14 |
| Owner | Research experience |
| Status | Implemented (milestone M8, with the screens of M6, M7 and M9) |
| Related | [Product Requirements](../product/product-requirements.md) §3, [Architecture Charter](architecture-charter.md) §2, [Retrieval](retrieval.md), [Scientific Knowledge Graph](knowledge-graph.md), [GraphRAG and Corpus Intelligence](graphrag.md), [Research Intelligence](research-intelligence.md), [Research Map](visualization.md), [Domain Specification](../research/domain-specification.md) §6, ADR-002, ADR-003, ADR-013, ADR-019, ADR-020, ADR-022, ADR-023, ADR-024, ADR-025, ADR-026, ADR-028 |

This document describes the research screens of the web application (`apps/web`): what each screen does, which API it uses, how state is kept, how PDFs are shown with their evidence, how answers stream, how results are compared, and how conflicts, gaps and hypotheses are worked on. The desktop shell loads the same application (ADR-002, ADR-019).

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
| C4 Counter-evidence and caveats, what was searched | "Counter-evidence" section of an answer, "Left out" with reasons, "What was searched" with limitations | Done since M7: each supported statement's search, its findings with links to their passages, "None found in the searched scope." when a search found nothing, and a plain statement when the search failed or did not run |
| C5 Save and export with citations intact | Project → Saved answers, "Export as Markdown" | Done; the export includes the counter-evidence |
| D1 Select two claims or results and open an assessment | Compare results (select two rows), Conflicts ("Compare two claims of this project", "Find candidate conflicts") | Done, for results and for any claim in the project's scope: its own claims and the current claims of its papers |
| D2 Matching, differing and unknown conditions | Assessment page, condition table | Done |
| D3 Evidence per side, alternative explanations, proposed type | Assessment page | Done |
| D4 A reviewer decides; the history is kept | Assessment page: Decide, History | Done |
| E1 Review needs a prediction, a falsification criterion, a coverage record and a counter-evidence search | Hypothesis page: "Before review" checklist; "Submit for review" stays disabled until it is complete | Done |
| E2 Gaps state the searched scope; "nothing found" is never proof | Gaps: "What was searched" shown before the candidates, with its limitations | Done |
| E3 Experiment proposals with comparable baselines | Hypothesis page: "Experiments that would test it" | Done |
| E4 AI drafts wait for a person | "System draft: waiting for a person" tag and the "Drafted by the system" notice; only a reviewer accepts | Done |

## 2. Routes

Shareable context lives in the URL (charter, state ownership): a link to a reader position, a comparison with its reference row or a saved answer opens the same view for a colleague with access.

| Path | Screen |
|---|---|
| `/sign-in?next=` | Sign-in by the server's method: development sign-in, or the organization's provider (`next` must be an internal path) |
| `/auth/callback?code=&state=` | Where the identity provider sends the browser back; finishes OIDC sign-in and opens `next` (browser only) |
| `/system` | API and dependency health |
| `/lab/scene?nodes=&edges=&layout=&quality=&dimensions=` | The map engine's performance harness: a synthetic graph with a frame-rate and draw-call readout; calls no API |
| `/` | Workspaces; create one where the role allows |
| `/w/:w`, `/w/:w/overview` | The workspace at a glance (the bare workspace path opens it) |
| `/w/:w/library` | Papers, upload |
| `/w/:w/ingestion?state=` | Ingestion history with retry, approve and cancel |
| `/w/:w/papers/:p?version=&tab=` | A paper: overview, claims, results, research questions, relationships, citations |
| `/w/:w/read/:version?page=&span=&claim=` | The PDF reader at a page, a span or a claim's evidence |
| `/w/:w/evidence/:span` | Resolves a span to its version, then opens the reader |
| `/w/:w/review` | Review queues for claims and relationships |
| `/w/:w/entities?type=&q=`, `/w/:w/entities/:e` | Entities, possible duplicates, merges and their history |
| `/w/:w/map?view=&display=&node=&edge=&focus=…` | The research map: the knowledge graph in 3D, 2D or as a table, with filters and the selection in the URL ([Research Map](visualization.md) §4, M9) |
| `/w/:w/explore?node=&target=` | Neighbourhood of a node and paths to another |
| `/w/:w/themes?level=&q=`, `/w/:w/themes/:community` | Themes of the corpus (GraphRAG communities) and one theme with its findings and members (M6) |
| `/w/:w/projects`, `/w/:w/projects/:p/{papers,ask,search,results,runs,conflicts,gaps,hypotheses}` | Projects and their sections |
| `/w/:w/projects/:p/results?metric=&reference=` | The comparison matrix |
| `/w/:w/projects/:p/runs/:run` | A saved answer |
| `/w/:w/projects/:p/conflicts?status=&type=&origin=` | Conflict assessments of the project, filtered (M7) |
| `/w/:w/projects/:p/conflicts/:assessment` | One assessment, or an earlier revision of it (M7) |
| `/w/:w/projects/:p/gaps`, `/w/:w/projects/:p/gaps/:run` | Gap analysis and one stored run (M7) |
| `/w/:w/projects/:p/hypotheses?status=` | Hypotheses of the project, filtered by status (M7) |
| `/w/:w/projects/:p/hypotheses/:hypothesis` | The hypothesis workbench (M7) |
| `/w/:w/data`, `/w/:w/projects/:p/data` | Export and deletion of a workspace or a project (M11) |
| `/w/:w/access` | API tokens and sessions, one's own and for administrators the organization's (M11) |

The browser build uses real paths (`BrowserRouter`). The desktop build (`--mode desktop`) uses hash routes, because the shell serves files and only the hash part of its URL is free to change. Before any route renders, the app checks the server (§2.2).

## 2.1 Design system and shell

The screens are built from the components of `packages/ui` on Tailwind CSS v4 and Radix primitives (ADR-026). Colours, surfaces and states are semantic tokens (`packages/ui/src/theme.css`) with a light and a dark set; the user picks light, dark or the system setting from the top bar or the command palette.

| Part | What it does |
|---|---|
| Sidebar | The workspace switcher (each workspace with its organization), the workspace sections grouped as Workspace (Overview, Library, Ingestion, Review, Projects) and Knowledge (Entities, Research map, Explore, Themes), the workspace's projects, and System status. Below 1024 px it opens as a side sheet from the menu button. |
| Top bar | Breadcrumbs (workspace, section, project, project section), search, theme menu and the account menu (organizations and roles, System status, Sign out). |
| Command palette | Ctrl+K or ⌘K, or the search box: every section, actions (upload papers, new project, switch theme, sign out), the workspace's projects, its papers by title or identifier (the first 200), the research map and each of its views, and the other workspaces. |
| Overview | The workspace at a glance from one call (`GET /workspaces/{w}/overview`): papers and versions, the share processed, claims waiting for review, open conflicts and hypotheses; ingestion as a segmented bar with a legend of counts (it follows ingestion while papers are still being processed); recently added papers, the latest ingestion jobs, "Needs attention" links, projects and what the papers yielded. |
| Sign-in | By the server's method (§2.2). The development form checks the subject with the API before the session changes, so an unregistered or inactive subject is reported on the sign-in page ("No active user is registered with the subject …") instead of the page reloading; OIDC sign-in does the same with the provider's account. |

Shared states look the same everywhere: a spinner or skeleton while loading, a `Notice` with "Try again" when a load fails, an `EmptyState` that names the next step, and a toast after an action succeeds.

## 2.2 Server check and sign-in

The app learns how to sign in from the server (ADR-029). `src/server/ServerGate.tsx` reads `GET /api/v1/meta` before anything else renders: from the page's own API in the browser, from the stored server in the desktop app.

| Result | Screen |
|---|---|
| Desktop app with no server set | Connect to a server: the address goes to the app, which validates it, stores it and restarts (errors `invalid_address`, `insecure_address`, `storage_failed` are explained) |
| No answer, an error status, or an answer that is not this API | "Can't reach the server" with Retry (and Change server in the desktop app) |
| `api_version` not in the versions this build speaks (`["1"]`, `src/server/versions.ts`) | "This server needs a different version of the app": Reload in the browser; Check for updates and Change server in the desktop app |
| Desktop app older than `min_desktop_version` | "Update the app to connect" with Check for updates, Install and its progress |
| Usable | The session for `sign_in.mode`, then the routes |

One `Session` interface (`src/session.ts`) has three implementations (`src/auth/`), chosen by `SessionProvider`:

| Sign-in | How | Tokens |
|---|---|---|
| `dev` | The subject of a registered user, sent as `X-Dev-Subject` (local, test and CI only) | None |
| `oidc` in the browser | `oidc-client-ts`: authorization code with PKCE on the provider's page, back to `/auth/callback`; the `audience` parameter is sent when the server names one; sign-out revokes the refresh token and ends the provider session when the provider offers those endpoints | Session storage; renewed with the refresh token shortly before the access token expires, or when a request finds it expired, never in hidden iframes. One renewal runs at a time for every caller, since the provider rotates refresh tokens |
| `oidc` in the desktop app | `auth_sign_in`: Rust signs in through the system browser (desktop.md §5); the page waits with Cancel and explains each error code | Rust keeps the refresh token in the OS credential store; the page asks `auth_access_token` and holds only the access token |

After an OIDC sign-in the API is asked who the token belongs to before the session changes, so an account the server does not know is reported on the sign-in page ("This account is not registered here") instead of looping. A 401 from the API ends an OIDC session and the sign-in page says "Your session has ended". In the desktop app the page first asks `auth_access_token` once more and sends the request again; a second 401, or no token, ends the session in the window only, without `auth_sign_out`, so only signing out or switching servers revokes the refresh token. In the browser a renewal ends the session only when the provider answers with an OAuth error that means the grant is gone (`invalid_grant`, `login_required` and the like); when the provider does not answer, the session stays and the page says the provider cannot be reached. Only a 401 does: a 503 (the API could not load the provider's signing keys) or no answer at all, even right after signing in, keeps the session, and each page shows the error with Try again. The status alone decides, since CORS does not expose `WWW-Authenticate`. In the desktop app, when the provider cannot be reached to renew a token (`provider_unreachable`), the session is kept in Rust and the sign-in page offers Try again.

## 2.3 The desktop app

The desktop app runs this application in the Tauri shell and calls native code only through `src/desktop/bridge.ts`, which mirrors [Desktop Application](desktop.md) §2–3. The Tauri implementation (`src/desktop/tauri.ts`) is loaded only by the desktop build; tests use a fake (`src/test/fakeBridge.ts`).

| Feature | Behaviour |
|---|---|
| Import | "Choose files" on the Library page opens the native chooser; File > Import PDFs… imports into the open workspace, or asks which one; files dropped on the window show a full-window drop area and are imported into the open workspace. Each file is read once from its handle and uploaded with the same call as in the browser. Refused files are listed by name and reason; a person without the right to add papers is told so and the handles are discarded. Imports belong to the signed-in identity: when it changes (sign-out, a refused session, another server) waiting files are dropped, and every handle that will not be read (a cancelled choice, an empty file, a drop on the Connect page or before sign-in, files picked after signing out) is given back with `import_discard` |
| Notifications | When an ingestion job or research run the app follows finishes (completed, failed, needs review), once per change and never for what was already finished when first seen. Followed means: in any query the app holds, or a streamed answer. Rust shows them only while the window is in the background |
| Updates | A found update shows a card with its notes and "Restart to update" (download progress, signature errors explained); Help > Check for updates says "You're up to date" or shows the card |
| Help | About (version, system, server), Copy diagnostics (a redacted report to the clipboard, or shown to copy by hand), Switch server (asks first, then restarts on the Connect page) |
| Recovery | After an unclean exit a notice offers Copy diagnostics, once. The page last shown for the server is reopened at start (`localStorage`, `ri.lastRoute:<origin>`; pages of the app only, never sign-in, the sign-in callback or the test benches) |
| Errors | Uncaught errors go to the app log through `log_event`, redacted (no tokens, codes or e-mail addresses) and at most 10 a minute |

## 3. State

| State | Owner |
|---|---|
| Records from the API | TanStack Query cache, keyed by workspace (`["w", workspaceId, …]`) |
| Shareable view context (page, span, tab, metric, reference, node) | The URL |
| Signed-in identity | Development sign-in: `localStorage` (`ri.devSubject` in the browser, `ri.devSubject:<origin>` in the desktop app, so another server never inherits the subject). OIDC in the browser: session storage (`oidc-client-ts`). Desktop OIDC: Rust (refresh token in the OS credential store), the access token in memory. The whole query cache is cleared when the identity changes, so nothing read as one person is shown to the next |
| Server (desktop app) | Rust, in the app's configuration directory; the last page per server in `localStorage` (`ri.lastRoute:<origin>`) |
| Colour theme (light, dark or the system's) | `localStorage` (`ri.theme`), applied to `<html>` before the first paint by `public/theme-init.js` |
| Form drafts, open panels | Component state |

Role checks in the client (`useCan`) only decide which actions are offered. The API checks every request itself (ADR-017).

## 4. The PDF reader

The reader fetches the stored PDF (`GET /workspaces/{w}/assets/{id}/content`) as bytes and draws one page at a time with pdf.js in the browser (ADR-023):

- The page is painted to a canvas at the device pixel ratio, with pdf.js's text layer over it, so the text can be selected, found with the browser's search and read by assistive technology.
- Evidence boxes are stored in points from the top-left corner of the parser's page (`pdf_points_origin_top_left`). `geometry.ts` turns them into PDF user space using the page's visible area and pdf.js maps them onto the rendered page; the reader draws a highlight over each box and scrolls the first into view.
- The outline lists the sections the parser read; the evidence panel shows the span, its review state and the result of re-running the location checks (`GET /spans/{id}/resolution`). A claim opened from a list shows each of its evidence spans.
- pdf.js is loaded only when a PDF is opened, in its own chunk with its worker.

## 5. Asking a question

`POST /workspaces/{w}/projects/{p}/research-runs/stream` runs the same pipeline as `research-runs` (ADR-022) and reports each stage as a server-sent event: `started` (papers in scope), `retrieved` (passages, mode, queries), `drafted` (statements), `checked` (supported and left out), `counterevidence` (statements searched and passages found, since M7), then `completed` with the stored run, or `error` with a problem document. A comment line every 15 seconds keeps proxies from closing a quiet connection.

- Access to the project is checked before the stream starts, so a refused request gets an ordinary error response.
- The run is stored whether or not the client keeps listening. "Stop waiting" closes the connection; the answer appears under Saved answers when it finishes.
- The progress list is a polite live region, so screen readers announce each stage.

The answer view shows the status, the note, each statement with its numbered citations, the sources (paper, version, section, page, the exact passage, its verification state and "Open in PDF"), the statements that were left out with the reason in words, and what was searched. "Export as Markdown" writes the same content with every citation and passage (`lib/export.ts`).

Since M6 ([Retrieval](retrieval.md) §5.1 to §5.3):

- **Reported results.** When the answer is about reported results, a table per metric lists paper, method ("Method not named" when extraction found none), value with the reference row marked, conditions, review status, comparability with the reference, and evidence links. A statement that states a row's value shows it as a chip that leads to the row. The Markdown export writes the same table.
- **Paths.** "What was searched" lists the paths that ran, each with its reason in words ("Passages of the papers", "Reported results", "Knowledge graph", "Themes around the names in the question", "Themes across the papers"), and the themes consulted, each linking to its page with the note that a theme is never a source.
- **Search** offers "Also search" choices for the paths; with none chosen, the router decides. The result says which paths also ran, what routing would have added had a path been enabled, and which themes led the search, with a warning when the theme index is stale or missing.

Since M7 ([Research Intelligence](research-intelligence.md) §4.2), the answer has a **Counter-evidence** section after the sources:

- When the search ran: its summary, its scope and the judge that read the passages ("the built-in cue judge" or the provider and model), then one entry per supported statement ("Against: …"). Each finding says whether the passage may contradict or qualifies the statement, the judge's reason, the passage, the paper (marked when retracted), version, section and pages, and "Open in PDF". A search that found nothing says "None found in the searched scope.", never that the statement is uncontested.
- When the search failed, a warning says so and that none is reported. An answer given before the search existed says it was not searched and has not been checked against what speaks against it. An answer with no supported statement says there was nothing to search.
- The Markdown export writes the same section, before "Left out".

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

People who may write claims can tick two rows and choose "Assess these two for a conflict" (requirement D1). The checkboxes are labelled with the row's method and value; a third cannot be ticked while two are.

## 6.1 Conflict assessments

The screens of journey D use the conflict API of [Research Intelligence](research-intelligence.md) §3 and §8. The rules propose; a person decides (ADR-025).

**Opening one.** Two results ticked in the matrix, or two claims chosen under "Compare two claims of this project", are sent to `POST .../conflicts`. The claim pickers list the claims in the project's scope (`GET /workspaces/{w}/claims?project_id=&include_papers=true`, read page by page up to 1,000 claims): those asserted in the project and the current claims of its papers (latest versions, nothing superseded or rejected), grouped by paper and version, with the review status of claims not yet accepted. When more claims are in scope, the picker says that only the first 1,000 are offered. The API answers 201 for a new assessment and 200 with the existing one when the pair already has one, and the page opens it either way. "Find candidate conflicts" (`POST .../conflicts/discover`) runs the detection rules over the project and reports how many new candidates it opened, with the reminder that a candidate is not a conflict. Both actions are offered to people who may write claims.

**The list** (`/conflicts`) shows each assessment as "A versus B" with its status, its type (marked as decided by a reviewer or proposed by the rules), how it was opened and when. Status, type and origin filters are kept in the URL.

**The assessment page** shows:

- both sides, each with the paper and version (or that it was asserted in the project) and what it states: metric, method, value with its unit and origin for a result; type, direction, names and qualifiers for a claim; and its review status;
- the condition table: each condition with the value on side A and side B and whether they match, differ or are unknown on a side, written out in words. Key conditions are tagged, inferred values are marked and never decide, and conditions not confirmed by a reviewer are noted;
- the alternative explanations the rules found;
- the evidence of each side, each item opening the reader at its span;
- the proposed type next to the reviewer's type, and the decision with its rationale;
- the history (`GET .../conflicts/{id}/history`), every revision linking to its own page, the current one marked. An earlier revision says that a later one replaced it and offers no action.

**Deciding.** Reviewers start the review of a candidate, then record a decision (conflict type, conclusion, optional rationale) or dismiss it with a reason. People who may write claims can analyse an open assessment again with the current data, revise a final one (which opens a new revision and leaves the old one in the history), and draft a hypothesis that explains it. Every call sends the `expected_version` the page was showing. When the record changed meanwhile, the API answers 409 and the page says that the record changed since it was opened and that nothing was saved, with "Load the current version".

## 6.2 Gap analysis

`/gaps` runs `POST .../gap-analyses` for one metric or for every metric, and lists the earlier runs. A run's page shows **what was searched before anything else** (requirement E2): the papers in the project and how many were indexed and had reported results, that no source outside the project was searched, how many results were placed, the snapshot time and the limitations of the analysis. Each candidate reads "{method} on {setting}: no {metric} reported", with the best reported value in that setting and the text check: whether the papers mention the pair without a result, or no mention was found. An empty result says it is not evidence that the work has not been done. "Draft a hypothesis" turns a candidate into a draft (`POST .../hypotheses/drafts/from-gap`).

## 6.3 Hypotheses

`/hypotheses` lists the project's hypotheses with a status filter kept in the URL. People who may write claims can write a draft there: the statement, and optionally the null hypothesis and the predicted observation.

The hypothesis page is the workbench:

- the statement, the null hypothesis or the reason none applies, the predicted observation and the assumptions, editable while the hypothesis is a draft or proposed. Only the fields that changed are sent; changing the statement or the prediction clears the coverage record and the counter-evidence search, as the API does;
- the **Before review** checklist (requirement E1): each requirement marked done or missing, taken from `missing_for_review`;
- the coverage record: the papers considered, the searches run, the other literature (none outside the project), when counter-evidence was searched, the corpus snapshot and the limitations; or a statement that nothing has been searched yet;
- the falsification criteria, as "If … then refuted";
- the evidence, grouped as supports, refutes and context. Counter-evidence found by the search is tagged, and each item opens its passage. Evidence is added as a reported result or as a claim in the project's scope, chosen with the same grouped picker as conflicts;
- the experiment proposals (requirement E3): design, datasets, metrics with their protocols, planned conditions, controls, seeds, and the baselines with their comparability with the planned conditions, in the words of the comparison matrix;
- the reviews, with each decision and rationale.

Actions follow the lifecycle of [Research Intelligence](research-intelligence.md) §6.2: search for counter-evidence, propose a draft, submit for review (disabled, with the reason, until the checklist is complete), review (accept, request changes or reject; a reason is required except to accept) for reviewers, and archive for people who manage projects. Every change sends the `expected_version` the page was showing: edits and lifecycle actions in the body, adding evidence, criteria and proposals in the body, and removing them as a `?expected_version=` query parameter. Each of these changes moves the hypothesis to a new version. A stale version is refused with 409 and shown the same way as for an assessment: nothing was saved, with "Load the current version", which also clears the refusal; what was typed in a form is kept, so it can be sent again on the current version.

A hypothesis drafted by the system carries the tag "System draft: waiting for a person" while it is a draft or proposed, and its page says that it was written by fixed rules from a gap analysis or a conflict assessment, that it is a proposal and not a finding, and that only a reviewer accepts it (requirement E4).

## 6.4 The research map

The research map (`/w/:w/map`, M9) draws the knowledge graph as a space to move through, in five views (galaxy by theme, relations around a node, timeline, semantic, evidence canvas) and three displays (3D, 2D, table). Every line opens in the inspector to its statements and quoted passages, each with "Open in PDF"; the semantic view always says what its positions reflect. The 3D engine loads only with the map. The Explore page links to it and keeps its list explorer. Details: [Research Map](visualization.md).

## 6.5 Export and deletion

Export and deletion have a page for a workspace ("Export and deletion", `/w/:w/data`) and one for a project ("Data", `/w/:w/projects/:p/data`). It prepares and downloads exports, and it deletes: a dialog shows the counts of what goes and what stays, says how long the deletion can be cancelled, and asks for the typed name, which the server checks again. While a deletion waits or runs, a notice above every page of the target says so and offers to cancel it to those who may. The start page lists workspaces that were deleted, for administrators. Rules, formats and API are in [Data lifecycle](data-lifecycle.md).

## 6.6 Access and API tokens

`/w/:w/access`, in the settings of the sidebar (ADR-035). Everybody sees their own API tokens, of every organization, and can create one, rotate it and revoke it. Creating offers only the scopes the person's role covers, this workspace first, and only ends the server allows. The token is shown once, in the dialog that made it: it is held by that dialog's mutation (`gcTime: 0`) and is gone from the page and from the query cache when the dialog closes. A click beside the dialog does not close it. "Sign out everywhere" is here and in the user menu.

An administrator of the organization (`manage_access`) also sees every token for it, can revoke one or turn API tokens off, and can end the sessions of its people.

A 401 with the code `session_ended` is not followed by a renewal, in the browser or the desktop app: a renewed token belongs to the same ended session. The sign-in page says "You were signed out", and the next sign-in asks the provider for `prompt=login`, because its own session in the browser may still be open and would be refused again. The desktop app also forgets its refresh token.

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
| `GET /workspaces/{w}/claims?project_id=&include_papers=true` | The claims in a project's scope, paged, for the claim pickers (§6.1, §6.3) |
| `/workspaces/{w}/projects/{p}/conflicts…`, `.../gap-analyses…`, `.../hypotheses…` | Conflict assessments, gap analysis and hypotheses (§6.1 to §6.3, M7); listed in [Research Intelligence](research-intelligence.md) §8 |
| `GET /workspaces/{w}/overview` | Counts for the Overview (§2.1): papers, versions, active projects, active entities; the latest ingestion job of each version by state; current claims, results and relationships by review status; current conflict assessments and hypotheses by status. Each count is one aggregate query under row-level security |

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
| `src/test/journeyC.test.tsx` | Streamed progress including the counter-evidence stage, the cited answer, left-out statements, what was searched, Markdown export, a refused question, the comparison matrix with a reference row and CSV export, saved answers |
| `src/test/journeyD.test.tsx` | Finding candidate conflicts, the assessment page (sides, condition table, explanations, evidence per side), a reviewer's decision with the versions read, a stale version refused with the offer to reload, revising a final assessment and its history, opening an assessment from two ticked results, pairing a project claim with a claim read from a paper (the picker asks for `include_papers`), and a viewer offered no action |
| `src/test/journeyE.test.tsx` | A gap analysis showing its scope and limitations before the candidates, a draft from a gap labelled as a system draft, the hypothesis workbench (coverage, counter-evidence, criteria, checklist, comparable baselines), submit blocked until the checklist is complete, a rejection that needs a reason, the status filter, a viewer offered no action, writing a draft, adding a claim read from a paper as evidence, the version sent with every addition and removal, a stale version refused with 409 for an addition and a removal, then sent again after loading the current version; the counter-evidence section of an answer (found, none found, failed, not run) and its export |
| `src/test/journeyMap.test.tsx`, `src/features/map/*.test.ts` | The research map: a link's statements and quotes with "Open in PDF" at the span, the semantic caption, no remount on selection, table selection, the WebGL fallback, progressive loading, an unbuilt graph; its pure modules ([Research Map](visualization.md) §8) |
| `src/test/themes.test.tsx` | The theme index with its build state, stale and failed builds, rebuilding by role, a theme as a guide with evidence links; reported results, paths and themes in an answer; search with chosen paths and what routing would add |
| `src/test/server.test.tsx` | The server check: the Connect page and its refused addresses, an unreachable server with Retry and Change server, an unsupported API version (desktop and browser), an app too old with update and install, an address that is not this API |
| `src/test/browserSignIn.test.tsx` | OIDC in the browser against a stand-in for `oidc-client-ts`: the sign-in request built from the server's settings, the callback with bearer tokens, a return address outside the app refused, an unregistered account, a callback that cannot finish, a refused token ending the session, sign-out at the provider |
| `src/test/desktopSignIn.test.tsx` | OIDC in the desktop app against the fake bridge: sign-in through the system browser and bearer tokens, a kept session restored, each error code, Cancel, a refused token, an unregistered account, the provider away and Try again, no credential store, the account in the user menu |
| `src/test/desktopFeatures.test.tsx`, `src/desktop/desktop.test.ts` | Import by chooser, menu (with the workspace question) and drop, refused files and missing rights; notifications only on observed changes; the update card and install, up to date; About, diagnostics, switch server, sign-out from the menu; the crash notice once; the last page reopened; redacted error forwarding; version comparison, redaction, token claims, the notifier and the import queue |
| `src/test/access.test.tsx` | Creating, rotating and revoking API tokens; that a token is shown once and no copy is kept; the organization's tokens, its switch and ending a member's sessions; signing out everywhere |
| `src/test/dataLifecycle.test.tsx` | Deleting a project and a workspace with counts and the typed name, a refusal, cancelling, notices by state and role; preparing, downloading and expiring exports, in the browser and in the desktop app |
| `src/lib/export.test.ts`, `src/features/reader/geometry.test.ts` | Export formats and escaping, the counter-evidence section of the answer export; span geometry |
| `backend/tests/integration/test_workspace_api.py` | The API additions of §7 against PostgreSQL |
| `backend/tests/unit/domain/test_comparability.py` | The comparability rules |

The page tests render the whole application against a fake API (`src/test/fakeApi.ts`); pdf.js itself is not exercised in them.

## 10. Limits of this milestone

| Limit | Consequence | Planned |
|---|---|---|
| Claim pickers offer at most 1,000 claims | A project with more claims in scope shows only the first 1,000 in "Compare two claims of this project" and in hypothesis evidence, and says so | A searchable picker over the paged claim list |
| Hypothesis evidence by span | The API takes an evidence span, a claim or a result; the workbench offers results and claims in the project's scope, not a span picked in the reader | An "Add to a hypothesis" action in the reader |
| Results are not reviewed from the web app | There is no review endpoint for results yet; result review states are shown but changed only by the extraction checks | With the results review API |
| Import by DOI or arXiv identifier | Papers are added by PDF upload only | Open |
| Themes are browsed as lists | The Themes pages list communities; the research map's galaxy view groups nodes by them but does not open a theme's report | A link from a galaxy group to its theme page |
| pdf.js has no standard font data or image decoders configured | Pages that rely on non-embedded standard fonts are drawn with fallback fonts; JPEG 2000 images may not show | Ship pdf.js's font and decoder files with the app |
| OIDC sessions are not shared between tabs | Each browser tab signs in on its own (tokens are in session storage) | Open |
| A desktop import is held in memory while it uploads | Each PDF is read whole from its handle, then sent; the app's import size limit bounds it | A streamed upload |
