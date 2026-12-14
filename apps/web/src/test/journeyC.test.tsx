import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { eventStream, fakeApi, json } from "./fakeApi";
import { id, me, P, project, resultTable, run, version, W, workspace } from "./fixtures";
import { currentLocation, renderApp } from "./render";

// Journey C: ask a cross-paper question and compare results. Progress is reported while the
// answer is worked out; the answer cites its sources, lists what it left out and why, and
// says what was searched. Results are compared against a chosen reference with reasons.

const base = {
  "GET /api/v1/me": { body: me() },
  "GET /api/v1/workspaces/:w": { body: workspace() },
  "GET /api/v1/workspaces/:w/projects": { body: { items: [project()] } },
};

let downloads: Blob[] = [];

beforeEach(() => {
  downloads = [];
  URL.createObjectURL = vi.fn((blob: Blob) => {
    downloads.push(blob);
    return "blob:download";
  });
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("journey C: asking and comparing", () => {
  it("streams progress, then shows the cited answer, what was left out and what was searched", async () => {
    const answered = run();
    const api = fakeApi({
      ...base,
      "POST /api/v1/workspaces/:w/projects/:p/research-runs/stream": () =>
        eventStream([
          { event: "started", data: { run_id: answered.id, papers_in_scope: 3 } },
          {
            event: "retrieved",
            data: {
              passages: 12,
              mode: "hybrid",
              queries: ["WorldSim FVD BAIR"],
              paths: ["text", "structured"],
            },
          },
          { event: "drafted", data: { statements: 2 } },
          { event: "checked", data: { supported: 1, unsupported: 1 } },
          { event: "counterevidence", data: { status: "completed", searched: 1, found: 1 } },
          { event: "completed", data: answered },
        ]),
      "GET /api/v1/workspaces/:w/projects/:p/research-runs": { body: { items: [answered] } },
    });
    renderApp(`/w/${W}/projects/${P}`, api);

    fireEvent.change(await screen.findByLabelText("Question"), {
      target: { value: answered.question },
    });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByText("Searching the 3 papers in this project.")).toBeTruthy();
    expect(
      screen.getByText(
        "Found 12 passages with hybrid retrieval (1 query), also searching reported results.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText("Checked each statement against its sources: 1 supported, 1 left out."),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Searched the same papers for counter-evidence to 1 statement: 1 passage may contradict or qualify them.",
      ),
    ).toBeTruthy();

    const answer = await screen.findByRole("article", { name: "Answer" });
    expect(within(answer).getByText("Partly answered")).toBeTruthy();
    // Once in the answer, once as the statement the counter-evidence search was against.
    expect(
      within(answer).getAllByText(/WorldSim reports an FVD of 95.1 on BAIR Robot Pushing\./),
    ).toHaveLength(2);
    const mark = within(answer).getByRole("link", { name: "Source 1" });
    expect(mark.getAttribute("href")).toBe(`#source-${answered.id}-1`);

    const source = answer.querySelector(`#source-${answered.id}-1`)!;
    expect(source.textContent).toContain("WorldSim reaches an FVD of 95.1 on BAIR Robot Pushing.");
    expect(source.textContent).toContain("4 Experiments");
    expect(
      within(source as HTMLElement)
        .getByRole("link", { name: "Open in PDF" })
        .getAttribute("href"),
    ).toBe(`/w/${W}/read/${version().id}?span=${id(60)}`);

    expect(within(answer).getByText(/Left out: 1 statement/)).toBeTruthy();
    expect(within(answer).getByText("WorldSim is the best model on every benchmark.")).toBeTruthy();
    expect(
      within(answer).getByText(/the support check found the cited passages do not establish it/),
    ).toBeTruthy();
    expect(within(answer).getByText("What was searched")).toBeTruthy();
    expect(within(answer).getByText("Figures are not searched.")).toBeTruthy();

    const [sent] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/research-runs/stream");
    expect(await sent!.request.json()).toEqual({ question: answered.question, mode: null });

    fireEvent.click(within(answer).getByRole("button", { name: "Export as Markdown" }));
    expect(downloads).toHaveLength(1);
    const markdown = await downloads[0]!.text();
    expect(markdown).toContain("# Which FVD does WorldSim report on BAIR?");
    expect(markdown).toContain("WorldSim reports an FVD of 95.1 on BAIR Robot Pushing. [1]");
    expect(markdown).toContain(
      "[1] WorldSim: Long-Horizon Video World Models, v1, 4 Experiments, p. 6.",
    );
    expect(markdown).toContain("## Left out");
  });

  it("reports a refused question as an error, not as an answer", async () => {
    const api = fakeApi({
      ...base,
      "POST /api/v1/workspaces/:w/projects/:p/research-runs/stream": () =>
        json(
          {
            type: "about:blank",
            title: "Forbidden",
            status: 403,
            detail: "this project is not yours",
            code: "forbidden",
          },
          403,
        ),
    });
    renderApp(`/w/${W}/projects/${P}/ask`, api);

    fireEvent.change(await screen.findByLabelText("Question"), { target: { value: "Anything?" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByText("Not allowed: this project is not yours")).toBeTruthy();
    expect(screen.queryByRole("article", { name: "Answer" })).toBeNull();
  });

  it("compares results against a chosen reference, with the conditions that decided it", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/results": ({ url }) => ({
        body: resultTable(url.searchParams.get("reference_result_id")),
      }),
    });
    renderApp(`/w/${W}/projects/${P}/results`, api);

    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => within(row).getByRole("rowheader").textContent)).toEqual([
      expect.stringContaining("PushSim"),
      expect.stringContaining("WorldSim"),
    ]);
    expect(within(table).getByText("BAIR (inferred)")).toBeTruthy();
    expect(screen.getByText(/lower is better/)).toBeTruthy();

    fireEvent.click(
      within(rows[1]!).getByRole("button", { name: /Compare every row with WorldSim/ }),
    );

    await waitFor(() => expect(currentLocation()).toContain(`reference=${id(120)}`));
    expect(await within(table).findByText("Comparable with caveats")).toBeTruthy();
    expect(within(table).getByText("Not confirmed: resolution.")).toBeTruthy();
    expect(within(table).getByText(/Inferred values differ \(dataset\)/)).toBeTruthy();
    expect(within(table).getByText(/not been reviewed by a person/)).toBeTruthy();
    expect(within(table).getByText("Reference")).toBeTruthy();
    expect(api.calls.at(-1)?.url.searchParams.get("reference_result_id")).toBe(id(120));

    fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
    const csv = await downloads[0]!.text();
    expect(csv.split("\r\n")[0]).toBe(
      "Paper,Version,Method,FVD,dataset,resolution,Review,Comparability",
    );
    expect(csv).toContain("comparable with caveats");
    expect(csv).toContain("reference");
  });

  it("keeps every answer in the project's history", async () => {
    const saved = run();
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/research-runs": { body: { items: [saved] } },
      "GET /api/v1/workspaces/:w/projects/:p/research-runs/:r": { body: saved },
    });
    renderApp(`/w/${W}/projects/${P}/runs`, api);

    fireEvent.click(await screen.findByRole("link", { name: saved.question }));
    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/projects/${P}/runs/${saved.id}`));
    expect(await screen.findByRole("article", { name: "Answer" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Saved answers" }).getAttribute("aria-current")).toBe(
      "page",
    );
  });
});
