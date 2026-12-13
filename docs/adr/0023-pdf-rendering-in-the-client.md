# ADR-023: Uploaded PDFs are drawn in the client with pdf.js

| Field | Value |
|---|---|
| ID | ADR-023 |
| Title | Uploaded PDFs are drawn in the client with pdf.js |
| Status | Proposed |
| Date | 2026-12-13 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M8 Web research workspace |

## Context

Requirement A5 asks that every accepted item open the PDF at its highlighted source span in one action. The evidence spans are stored as boxes in points from the top-left corner of the parser's page (Evidence and Citation Policy §4), and their text is checked against the stored parse. The PDF files are untrusted content uploaded by users (ADR-020). The same application runs in browsers and in the Tauri shell, whose content security policy allows only the app's own scripts (ADR-004, ADR-019).

## Problem

How does the client show a page of an uploaded PDF with the evidence boxes drawn exactly over the cited text, without running anything from the file and without a second rendering service?

## Decision

- **The client draws the page with pdf.js** (`pdfjs-dist`), in its web worker, from the bytes served by `GET /assets/{id}/content`. The app must not hand the file to the browser's built-in viewer or an `<iframe>`: their highlights cannot be placed and their behaviour differs between browsers and the desktop shell.
- **No script, form or XFA content of the file is run.** Documents are opened with XFA disabled; pdf.js does not run PDF JavaScript, and the app configures no scripting.
- **Highlights are computed, not searched for.** Each stored box is converted from the parser's top-left coordinates to PDF user space with the page's visible area, then mapped by pdf.js onto the rendered page. The reader does not find the span by searching the text layer.
- **The text layer is always drawn**, so the page can be selected, searched with the browser and read by assistive technology.
- **pdf.js is loaded on demand**: the reader's rendering component and the worker are separate chunks, fetched when a PDF is first opened.
- **The view is addressed by the URL** (`/read/{version}?page=&span=&claim=`), so a cited place can be shared and reopened.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| The browser's built-in PDF viewer in an `<iframe>` | Highlights cannot be drawn; behaviour differs by browser and in the desktop shell; some viewers run PDF scripts. |
| Render pages to images on the server | A second rendering path to secure, scale and cache; no selectable text. Reconsider for thumbnails or for clients that cannot run pdf.js. |
| Show only the parsed text, without the page | Loses tables, figures and layout, which researchers use to judge a result. The parsed text remains available in the evidence panel. |

## Consequences

**Positive**

- Highlights land on the exact boxes that the location checks used.
- One rendering path for web and desktop, inside the existing content security policy (`script-src` and `worker-src` `'self'`).
- The main bundle does not grow by the size of pdf.js.

**Negative / costs**

- pdf.js is a large dependency to keep current; it parses untrusted files in the user's browser.
- Without pdf.js's standard font data and image decoders shipped with the app, pages relying on non-embedded standard fonts use fallback fonts and JPEG 2000 images may not show.
- If a file's crop box differs from its media box, highlights may be offset by the difference.

## Security implications

The file is parsed by pdf.js in a web worker, isolated from the page's DOM and the session. No scripting, forms or XFA are enabled. The PDF is fetched with the user's credentials from the API, which serves it with `nosniff` and checks tenant and workspace access (ADR-017); no third-party origin is contacted. pdf.js updates are treated as security updates (dependency audit in CI).

## Operational implications

None on the server. Client errors in rendering show a message in place of the page; the evidence panel and parsed text remain usable.

## Migration implications

The reader is one component (`features/reader/PdfDocument.tsx`) behind a small interface (bytes, page, zoom, boxes). Replacing pdf.js, or adding server-rendered images, changes that component only.

## Validation criteria

- [x] Span boxes map to the rendered page for pages with and without an offset visible area (`geometry.test.ts`).
- [x] "Open in PDF" links carry the version and span or claim, from lists, answers and search hits (journey tests A, B, C).
- [ ] A reviewer confirms highlights on the curated corpus, including two-column papers and rotated pages.
- [ ] Standard font data and image decoders are shipped and loaded from the app's own origin.

## Reconsider when

A supported client cannot run pdf.js; or highlight placement errors exceed 1% of spans on the curated corpus; or server-rendered pages are needed for another reason (thumbnails, exports).

## Related documents

- [Web Research Workspace](../architecture/web-workspace.md)
- [Evidence and Citation Policy](../research/evidence-and-citation-policy.md)
- [ADR-020](0020-sandboxed-parsing-and-untrusted-content.md), [ADR-004](0004-tauri-2-desktop-shell.md), [ADR-019](0019-remote-connected-desktop-first.md)
