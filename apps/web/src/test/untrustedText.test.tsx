import { cleanup, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { NOTE_TITLE } from "../lib/export";
import { fakeApi } from "./fakeApi";
import {
  citation,
  counterFinding,
  id,
  job,
  me,
  P,
  paper,
  project,
  run,
  W,
  workspace,
} from "./fixtures";
import { renderApp } from "./render";

afterEach(cleanup);

// Titles, names, quotations and model output come from files that anybody can write. They are
// shown as text everywhere: no markup, no address and no picture of theirs is ever acted on.

/** Every source file of the app and of the packages it shows papers with, tests left out. */
const SOURCES = Object.entries(
  import.meta.glob<string>(
    ["../**/*.{ts,tsx}", "../../../../packages/{ui,scene,state}/src/**/*.{ts,tsx}", "!**/*.test.*"],
    { query: "?raw", import: "default", eager: true },
  ),
).filter(([path]) => !path.startsWith("./"));

/** Ways to turn text into markup or code. React needs none of them to show text. */
const SINKS =
  /dangerouslySetInnerHTML|\b(?:inner|outer)HTML\b|insertAdjacentHTML|document\.write|srcDoc|createContextualFragment|DOMParser|\beval\s*\(|new Function\b|javascript:/;
/** Addresses that are not written in the code. Each place is listed with what it may point to. */
const ADDRESS = /\b(?:href|src|formAction|poster)=\{(?!`#)([^}]*)\}/g;
const KNOWN_ADDRESSES = new Set([
  // The page of a known provider where keys are made: a list in the backend's own code.
  "ProviderKeys.tsx: provider.key_url",
]);

describe("the source of the app", () => {
  it("is all here", () => {
    expect(SOURCES.length).toBeGreaterThan(100);
  });

  it("has no way to turn text into markup or code", () => {
    expect(SOURCES.filter(([, text]) => SINKS.test(text)).map(([path]) => path)).toEqual([]);
  });

  it("follows no address that comes from data", () => {
    const found = SOURCES.flatMap(([path, text]) =>
      [...text.matchAll(ADDRESS)].map((match) => `${path.split("/").at(-1)}: ${match[1]!.trim()}`),
    );
    expect(found.filter((place) => !KNOWN_ADDRESSES.has(place))).toEqual([]);
  });

  it("opens other sites without giving them a handle on this page", () => {
    for (const [path, text] of SOURCES) {
      const outside = text.match(/target="_blank"/g)?.length ?? 0;
      const guarded = text.match(/target="_blank"\s+rel="noreferrer noopener"/g)?.length ?? 0;
      expect([path, guarded]).toEqual([path, outside]);
    }
  });

  it("uses only the parts of pdf.js that draw a page and its text", () => {
    const imports = SOURCES.flatMap(([, text]) =>
      [...text.matchAll(/import\s*\{([^}]*)\}\s*from "pdfjs-dist[^"]*"/g)].flatMap((match) =>
        match[1]!
          .split(",")
          .map((name) => name.replace(/^\s*type\s+/, "").trim())
          .filter(Boolean),
      ),
    );
    // Not among them: AnnotationLayer (links and forms), the scripting engine, the viewer.
    expect(imports.sort()).toEqual([
      "GlobalWorkerOptions",
      "PDFDocumentProxy",
      "PageViewport",
      "TextLayer",
      "getDocument",
    ]);
  });
});

const HOSTILE = [
  '<img src="http://evil.example/x.png" onerror="window.hacked = true">',
  "<script>window.hacked = true</script>",
  '<a href="javascript:window.hacked = true">open</a>',
  '"><svg onload="window.hacked = true">',
  "[open](javascript:alert(1)) ![x](http://evil.example/x.png)",
].join(" ");

const base = {
  "GET /api/v1/me": { body: me() },
  "GET /api/v1/workspaces/:w": { body: workspace() },
  "GET /api/v1/workspaces/:w/projects": { body: { items: [project()] } },
  "GET /api/v1/workspaces/:w/projects/:p": { body: project() },
};

function expectOnlyText() {
  const page = document.body;
  expect(page.textContent).toContain(HOSTILE);
  expect(page.querySelectorAll("script, img, iframe, object, embed").length).toBe(0);
  expect(page.innerHTML).not.toMatch(/<svg[^>]*onload/i);
  for (const link of page.querySelectorAll("a[href]")) {
    expect(link.getAttribute("href")).toMatch(/^[/#]/);
  }
  expect((window as unknown as { hacked?: boolean }).hacked).toBeUndefined();
}

describe("a page with hostile text", () => {
  it("shows an answer, its note, sources and counter-evidence as text", async () => {
    const answer = run().answer!;
    const hostile = run({
      question: HOSTILE,
      answer: {
        ...answer,
        note: HOSTILE,
        statements: [{ ...answer.statements[0]!, text: HOSTILE }],
        citations: [
          citation({
            paper_title: HOSTILE,
            section: HOSTILE,
            version_label: HOSTILE,
            exact_text: HOSTILE,
            display_text: HOSTILE,
            layers: { V1: { outcome: "passed", rules: ["nfkc", "text_over_image"] } },
          }),
        ],
        unsupported: [{ ...answer.unsupported[0]!, text: HOSTILE, quotes: [HOSTILE] }],
        counterevidence: {
          ...answer.counterevidence,
          searches: [
            {
              ...answer.counterevidence.searches[0]!,
              statement: HOSTILE,
              findings: [
                counterFinding({ reason: HOSTILE, paper_title: HOSTILE, exact_text: HOSTILE }),
              ],
            },
          ],
        },
        coverage: { ...answer.coverage, queries: [HOSTILE], limitations: [HOSTILE] },
      },
    });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/research-runs/:r": { body: hostile },
    });
    renderApp(`/w/${W}/projects/${P}/runs/${hostile.id}`, api);
    const view = await screen.findByRole("article", { name: "Answer" });
    expectOnlyText();
    // What a model wrote without a check is named as such, and a quotation from a scan too.
    expect(within(view).getByText(NOTE_TITLE)).toBeTruthy();
    expect(within(view).getByText(/may differ from what the picture shows/)).toBeTruthy();
  });

  it("shows the message of a failed job as text", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/ingestion-jobs": {
        body: {
          items: [
            job({
              state: "FAILED",
              failed_stage: "PARSING",
              failure_class: "parser_error",
              error: { message: HOSTILE },
            }),
          ],
        },
      },
    });
    renderApp(`/w/${W}/ingestion`, api);
    await screen.findByText(/window\.hacked/);
    expectOnlyText();
  });

  it("shows the title and headings of a paper as text", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/papers": { body: { items: [paper({ title: HOSTILE })] } },
    });
    renderApp(`/w/${W}/library`, api);
    await screen.findByText(/window\.hacked/);
    expectOnlyText();
  });
});

describe("text that a page does not show", () => {
  it("is reported where the upload is followed", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/ingestion-jobs": {
        body: {
          items: [
            job({
              state: "COMPLETED",
              stage_outputs: {
                hidden_text: [
                  { page: 4, reason: "same_colour", characters: 60 },
                  { page: 2, reason: "invisible", characters: 24 },
                ],
                hidden_characters: 84,
                pages_with_text_over_images: [1],
              },
            }),
            job({ id: id(21), state: "COMPLETED" }),
          ],
        },
      },
    });
    renderApp(`/w/${W}/ingestion`, api);
    expect(
      await screen.findByText(
        "84 characters on pages 2, 4 cannot be seen by a reader and were left out.",
      ),
    ).toBeTruthy();
    expect(screen.getByText(/The text of page 1 lies over a picture/)).toBeTruthy();
  });
});
