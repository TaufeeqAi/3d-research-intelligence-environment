import type { HypothesisDetail } from "@research/api-client";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fakeApi, type FakeRequest } from "./fakeApi";
import {
  claim,
  claimsInScope,
  CREATED,
  GAP_RUN,
  gapRun,
  HYPOTHESIS,
  hypothesis,
  hypothesisDetail,
  me,
  ORG,
  P,
  project,
  projectClaim,
  resultTable,
  run,
  versionSummary,
  W,
  workspace,
} from "./fixtures";
import { currentLocation, renderApp } from "./render";

// Journey E: find gaps and work on hypotheses. A gap analysis states what it searched before
// any candidate, and never presents a missing result as proof. A hypothesis drafted by the
// system waits for a person; it goes to review only with a prediction, a falsification
// criterion, a coverage record and a counter-evidence search, and only a reviewer accepts it.
// Answers carry their counter-evidence, or say that none was found in the searched scope.

const base = {
  "GET /api/v1/me": { body: me() },
  "GET /api/v1/workspaces/:w": { body: workspace() },
  "GET /api/v1/workspaces/:w/projects": { body: { items: [project()] } },
  "GET /api/v1/workspaces/:w/projects/:p/results": { body: resultTable(null) },
  "GET /api/v1/workspaces/:w/claims": { body: { items: [] } },
};

const viewer = me({
  roles: [
    {
      organization_id: ORG,
      organization_name: "Vision Lab",
      role: "viewer",
      permissions: ["read"],
    },
  ],
});

const PROJECT = `/w/${W}/projects/${P}`;

const HYPOTHESIS_ROUTE = "/api/v1/workspaces/:w/projects/:p/hypotheses/:h";

const STALE = {
  status: 409,
  body: {
    type: "about:blank",
    title: "Conflict",
    status: 409,
    detail: "the record changed since it was read; reload it and try again",
    code: "conflict",
  },
};

interface Sent {
  expected_version?: number | null;
  [field: string]: unknown;
}

/**
 * One hypothesis on a server that behaves as the API does: adding or removing evidence,
 * criteria and proposals bumps its row_version, and a stale expected_version (in the body of a
 * POST, in the query of a DELETE) is refused with 409 and changes nothing.
 */
function hypothesisServer(initial: HypothesisDetail, labels: Record<string, string> = {}) {
  let current = initial;
  let made = 0;
  const change = (
    expected: number | null | undefined,
    next: (h: HypothesisDetail) => HypothesisDetail,
  ) => {
    if (expected !== current.row_version) return STALE;
    current = { ...next(current), row_version: current.row_version + 1 };
    return { body: current };
  };
  const sent = async (request: Request) => (await request.clone().json()) as Sent;
  const queried = (url: URL) => {
    const value = url.searchParams.get("expected_version");
    return value === null ? null : Number(value);
  };
  const routes = {
    [`GET ${HYPOTHESIS_ROUTE}`]: () => ({ body: current }),
    [`POST ${HYPOTHESIS_ROUTE}/evidence`]: async ({ request }: FakeRequest) => {
      const body = await sent(request);
      const source = String(body["claim_id"] ?? body["result_id"] ?? "");
      return change(body.expected_version, (h) => ({
        ...h,
        evidence: [
          ...h.evidence,
          {
            id: `evidence-${(made += 1)}`,
            evidence_role: body[
              "evidence_role"
            ] as HypothesisDetail["evidence"][number]["evidence_role"],
            evidence_span_id: null,
            claim_id: (body["claim_id"] as string | undefined) ?? null,
            result_id: (body["result_id"] as string | undefined) ?? null,
            note: (body["note"] as string | null | undefined) ?? null,
            label: labels[source] ?? null,
            paper_title: null,
            version_label: null,
            page_start: null,
            page_end: null,
            created_at: CREATED,
          },
        ],
      }));
    },
    [`DELETE ${HYPOTHESIS_ROUTE}/evidence/:link`]: ({ url, params }: FakeRequest) =>
      change(queried(url), (h) => ({
        ...h,
        evidence: h.evidence.filter((item) => item.id !== params["link"]),
      })),
    [`POST ${HYPOTHESIS_ROUTE}/criteria`]: async ({ request }: FakeRequest) => {
      const body = await sent(request);
      return change(body.expected_version, (h) => ({
        ...h,
        criteria: [
          ...h.criteria,
          {
            id: `criterion-${(made += 1)}`,
            observable_outcome: String(body["observable_outcome"]),
            decision_rule: String(body["decision_rule"]),
            experiment_proposal_id: (body["experiment_proposal_id"] as string | null) ?? null,
            created_at: CREATED,
          },
        ],
      }));
    },
    [`DELETE ${HYPOTHESIS_ROUTE}/criteria/:criterion`]: ({ url, params }: FakeRequest) =>
      change(queried(url), (h) => ({
        ...h,
        criteria: h.criteria.filter((item) => item.id !== params["criterion"]),
      })),
    [`POST ${HYPOTHESIS_ROUTE}/proposals`]: async ({ request }: FakeRequest) => {
      const body = await sent(request);
      return change(body.expected_version, (h) => ({
        ...h,
        proposals: [
          ...h.proposals,
          {
            id: `proposal-${(made += 1)}`,
            design_summary: String(body["design_summary"]),
            datasets: [],
            metrics: [],
            controls: [],
            seeds: [],
            compute_estimate: {},
            status: "draft",
            planned_conditions: [],
            baselines: [],
            created_at: CREATED,
          },
        ],
      }));
    },
    [`DELETE ${HYPOTHESIS_ROUTE}/proposals/:proposal`]: ({ url, params }: FakeRequest) =>
      change(queried(url), (h) => ({
        ...h,
        proposals: h.proposals.filter((item) => item.id !== params["proposal"]),
        criteria: h.criteria.map((item) =>
          item.experiment_proposal_id === params["proposal"]
            ? { ...item, experiment_proposal_id: null }
            : item,
        ),
      })),
  };
  return {
    routes,
    get current() {
      return current;
    },
    /** Someone else changes the hypothesis after the page read it. */
    changeElsewhere() {
      current = { ...current, row_version: current.row_version + 1 };
    },
  };
}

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

describe("journey E: gaps and hypotheses", () => {
  it("states the searched scope before the candidates, and drafts a hypothesis that waits for a person", async () => {
    const analysis = gapRun();
    const draft = hypothesisDetail();
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/gap-analyses": { body: { items: [] } },
      "POST /api/v1/workspaces/:w/projects/:p/gap-analyses": { status: 201, body: analysis },
      "GET /api/v1/workspaces/:w/projects/:p/gap-analyses/:r": { body: analysis },
      "POST /api/v1/workspaces/:w/projects/:p/hypotheses/drafts/from-gap": {
        status: 201,
        body: draft,
      },
      "GET /api/v1/workspaces/:w/projects/:p/hypotheses/:h": { body: draft },
    });
    renderApp(`${PROJECT}/gaps`, api);

    expect(await screen.findByText("No gap analysis yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Look for gaps" }));

    await waitFor(() => expect(currentLocation()).toBe(`${PROJECT}/gaps/${GAP_RUN}`));
    const scope = await screen.findByRole("region", { name: "What was searched" });
    expect(
      within(scope).getByText(/3 \(3 indexed for search, 2 with reported results\)/),
    ).toBeTruthy();
    expect(
      within(scope).getByText("None: no source outside this project was searched."),
    ).toBeTruthy();
    expect(
      within(scope).getByText(
        "A missing result is a place to look, not evidence that nobody has done the work.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("PushSim on Kinetics-600: no FVD reported")).toBeTruthy();
    expect(screen.getByText("No mention found in the searched papers")).toBeTruthy();
    expect(screen.getByText(/Best reported on Kinetics-600: WorldSim, 94.1\./)).toBeTruthy();
    const [sent] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/gap-analyses");
    expect(await sent!.request.json()).toEqual({ metric_id: null });

    fireEvent.click(
      screen.getByRole("button", { name: "Draft a hypothesis: PushSim on Kinetics-600" }),
    );

    await waitFor(() => expect(currentLocation()).toBe(`${PROJECT}/hypotheses/${HYPOTHESIS}`));
    const [drafted] = api.callsTo(
      "POST /api/v1/workspaces/:w/projects/:p/hypotheses/drafts/from-gap",
    );
    expect(await drafted!.request.json()).toEqual({ gap_run_id: GAP_RUN, candidate_index: 0 });
    expect(await screen.findByText("System draft: waiting for a person")).toBeTruthy();
    expect(screen.getByText("Drafted by the system")).toBeTruthy();
    expect(screen.getByText(/only a reviewer\s+accepts it/)).toBeTruthy();
    const coverage = screen.getByRole("region", { name: "What was searched" });
    expect(within(coverage).getByText(/no other literature was searched/)).toBeTruthy();
    const refuted = screen.getByRole("region", { name: "What would refute it" });
    expect(within(refuted).getByText(/Refuted if the FVD is 94.1 or higher/)).toBeTruthy();
    const context = screen.getByRole("region", { name: "Context" });
    expect(within(context).getByText("Counter-evidence")).toBeTruthy();
    expect(within(context).getByRole("link", { name: "Open in PDF" })).toBeTruthy();
    const checks = screen.getByRole("region", { name: "Before review" });
    expect(within(checks).getAllByText("(done)")).toHaveLength(5);
    const baselines = screen.getByRole("table");
    expect(within(baselines).getByText("Comparable with caveats")).toBeTruthy();
    expect(within(baselines).getByText("Not confirmed: resolution.")).toBeTruthy();
  });

  it("goes to review only when complete, and a reviewer's rejection needs a reason", async () => {
    const incomplete = hypothesisDetail({
      origin: "human",
      generating_run_id: null,
      basis: {},
      coverage_record_id: null,
      counterevidence_searched_at: null,
      coverage: null,
      evidence: [],
      missing_for_review: [
        { key: "coverage_record", description: "a record of what was searched" },
        { key: "counterevidence_search", description: "a search for counter-evidence" },
      ],
    });
    const searched = hypothesisDetail({ origin: "human", basis: {}, row_version: 2 });
    const reviewing = hypothesisDetail({
      origin: "human",
      basis: {},
      status: "under_review",
      row_version: 3,
    });
    const rejected = hypothesisDetail({
      origin: "human",
      basis: {},
      status: "rejected",
      row_version: 4,
      reviews: [
        {
          id: "r1",
          reviewer_id: "u2",
          decision: "rejected",
          rationale: "The baseline is not comparable.",
          created_at: "2026-11-03T10:00:00Z",
        },
      ],
    });
    let current = incomplete;
    const step = (next: typeof current) => () => {
      current = next;
      return { body: next };
    };
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/hypotheses/:h": () => ({ body: current }),
      "POST /api/v1/workspaces/:w/projects/:p/hypotheses/:h/counterevidence-search": step(searched),
      "POST /api/v1/workspaces/:w/projects/:p/hypotheses/:h/submit": step(reviewing),
      "POST /api/v1/workspaces/:w/projects/:p/hypotheses/:h/review": step(rejected),
    });
    renderApp(`${PROJECT}/hypotheses/${HYPOTHESIS}`, api);

    const submit = await screen.findByRole("button", { name: "Submit for review" });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Submitting needs everything under Before review.")).toBeTruthy();
    const checks = screen.getByRole("region", { name: "Before review" });
    expect(within(checks).getAllByText("(missing)")).toHaveLength(2);
    expect(screen.getByText(/Nothing has been searched for this hypothesis yet/)).toBeTruthy();
    expect(screen.queryByText("System draft: waiting for a person")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Search for counter-evidence" }));
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "Submit for review" }) as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "Submit for review" }));

    const form = await screen.findByRole("form", { name: "Review the hypothesis" });
    fireEvent.click(within(form).getByLabelText("Reject"));
    const record = within(form).getByRole("button", { name: "Record the review" });
    expect((record as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(within(form).getByLabelText("Rationale"), {
      target: { value: "The baseline is not comparable." },
    });
    fireEvent.click(record);

    // The typed rationale is also the text of the textarea, so wait for the form to go.
    await waitFor(() =>
      expect(screen.queryByRole("form", { name: "Review the hypothesis" })).toBeNull(),
    );
    const reviews = screen.getByRole("region", { name: "Review" });
    expect(within(reviews).getByText("Rejected")).toBeTruthy();
    expect(within(reviews).getByText("The baseline is not comparable.")).toBeTruthy();
    const calls = (route: string) =>
      api.callsTo(`POST /api/v1/workspaces/:w/projects/:p/hypotheses/:h/${route}`);
    expect(await calls("counterevidence-search")[0]!.request.json()).toEqual({
      expected_version: 1,
    });
    expect(await calls("submit")[0]!.request.json()).toEqual({ expected_version: 2 });
    expect(await calls("review")[0]!.request.json()).toEqual({
      expected_version: 3,
      decision: "rejected",
      rationale: "The baseline is not comparable.",
    });
    expect(screen.getAllByText("Rejected")).toHaveLength(2);
  });

  it("lists hypotheses by status, and a viewer can read but not change them", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/me": { body: viewer },
      "GET /api/v1/workspaces/:w/projects/:p/hypotheses": ({ url }) => ({
        body: {
          items:
            url.searchParams.get("status") === "accepted"
              ? []
              : [hypothesis(), hypothesis({ id: "h2", origin: "human", statement: "A guess." })],
        },
      }),
      "GET /api/v1/workspaces/:w/projects/:p/hypotheses/:h": { body: hypothesisDetail() },
    });
    renderApp(`${PROJECT}/hypotheses`, api);

    expect(await screen.findByRole("link", { name: "A guess." })).toBeTruthy();
    expect(screen.getAllByText("System draft: waiting for a person")).toHaveLength(1);
    expect(screen.queryByText("Write a hypothesis")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Accepted" }));
    expect(await screen.findByText("None has this status.")).toBeTruthy();
    expect(currentLocation()).toBe(`${PROJECT}/hypotheses?status=accepted`);

    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.click(await screen.findByRole("link", { name: hypothesis().statement }));
    expect(await screen.findByRole("region", { name: "Before review" })).toBeTruthy();
    for (const name of [
      "Edit the text",
      "Search for counter-evidence",
      "Submit for review",
      "Archive",
    ]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(screen.queryByText("Propose an experiment")).toBeNull();
  });

  it("writes a draft from what a researcher types", async () => {
    const created = hypothesisDetail({
      origin: "human",
      status: "draft",
      statement: "Latent rollouts drift less with a value head.",
    });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/hypotheses": { body: { items: [] } },
      "POST /api/v1/workspaces/:w/projects/:p/hypotheses": { status: 201, body: created },
      "GET /api/v1/workspaces/:w/projects/:p/hypotheses/:h": { body: created },
    });
    renderApp(`${PROJECT}/hypotheses`, api);

    fireEvent.click(await screen.findByText("Write a hypothesis"));
    fireEvent.change(screen.getByLabelText("Statement"), { target: { value: created.statement } });
    fireEvent.click(screen.getByRole("button", { name: "Create the draft" }));

    await waitFor(() => expect(currentLocation()).toBe(`${PROJECT}/hypotheses/${HYPOTHESIS}`));
    const [sent] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/hypotheses");
    expect(await sent!.request.json()).toEqual({
      statement: created.statement,
      null_hypothesis: null,
      predicted_observation: null,
      assumptions: [],
      feasibility: {},
    });
    expect(await screen.findByRole("button", { name: "Propose" })).toBeTruthy();
  });

  it("adds a claim read from a paper as evidence, sending the version on screen with every change", async () => {
    const fromPaper = claim();
    const server = hypothesisServer(hypothesisDetail({ origin: "human", basis: {} }), {
      [fromPaper.id]: fromPaper.proposition,
    });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/claims": claimsInScope([projectClaim(), fromPaper]),
      "GET /api/v1/workspaces/:w/paper-versions": { body: { items: [versionSummary()] } },
      ...server.routes,
    });
    renderApp(`${PROJECT}/hypotheses/${HYPOTHESIS}`, api);

    fireEvent.click(await screen.findByText("Add evidence"));
    const form = screen.getByRole("form", { name: "Add evidence" });
    fireEvent.change(within(form).getByLabelText("Role"), { target: { value: "refute" } });
    await waitFor(() =>
      expect(
        (
          within(form).getByRole("option", {
            name: "A claim of this project or its papers",
          }) as HTMLOptionElement
        ).disabled,
      ).toBe(false),
    );
    fireEvent.change(within(form).getByLabelText("Evidence"), { target: { value: "claim" } });
    const picker = within(form).getByLabelText("Claim");
    const paper = await within(picker).findByRole("group", {
      name: "WorldSim: Long-Horizon Video World Models, v1",
    });
    expect(within(paper).getByRole("option", { name: fromPaper.proposition })).toBeTruthy();
    fireEvent.change(picker, { target: { value: fromPaper.id } });
    fireEvent.click(within(form).getByRole("button", { name: "Add the evidence" }));

    const refutes = screen.getByRole("region", { name: "Refutes" });
    expect(await within(refutes).findByText(fromPaper.proposition)).toBeTruthy();
    const [added] = api.callsTo(`POST ${HYPOTHESIS_ROUTE}/evidence`);
    expect(await added!.request.json()).toEqual({
      expected_version: 1,
      evidence_role: "refute",
      claim_id: fromPaper.id,
      note: null,
    });

    fireEvent.click(
      screen.getByRole("button", {
        name: "Remove the criterion: PushSim's FVD on Kinetics-600 under the planned conditions",
      }),
    );
    expect(await screen.findByText("No falsification criterion yet.")).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", {
        name: "Remove the proposal: Train PushSim on Kinetics-600 and evaluate it as WorldSim was.",
      }),
    );
    expect(await screen.findByText("No experiment proposal yet.")).toBeTruthy();
    const versions = (route: string) =>
      api.callsTo(route).map((call) => call.url.searchParams.get("expected_version"));
    expect(versions(`DELETE ${HYPOTHESIS_ROUTE}/criteria/:c`)).toEqual(["2"]);
    expect(versions(`DELETE ${HYPOTHESIS_ROUTE}/proposals/:x`)).toEqual(["3"]);
    expect(server.current.row_version).toBe(4);
  });

  it("refuses a change to a hypothesis that changed since it was read, and offers the current version", async () => {
    const server = hypothesisServer(hypothesisDetail({ origin: "human", basis: {} }));
    const api = fakeApi({ ...base, ...server.routes });
    renderApp(`${PROJECT}/hypotheses/${HYPOTHESIS}`, api);

    fireEvent.click(await screen.findByText("Add a falsification criterion"));
    server.changeElsewhere();
    const outcome = "PushSim's FVD on Kinetics-600 at 128 px";
    fireEvent.change(screen.getByLabelText("Observable outcome"), { target: { value: outcome } });
    fireEvent.change(screen.getByLabelText("Decision rule that would refute the hypothesis"), {
      target: { value: "Refuted if the FVD is 94.1 or higher." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add the criterion" }));

    expect(await screen.findByText("This record changed since you opened it")).toBeTruthy();
    expect(screen.getByText(/Nothing was saved\./)).toBeTruthy();
    expect(server.current.criteria).toHaveLength(1);
    const reads = api.callsTo(`GET ${HYPOTHESIS_ROUTE}`).length;
    fireEvent.click(screen.getByRole("button", { name: "Load the current version" }));
    await waitFor(() =>
      expect(screen.queryByText("This record changed since you opened it")).toBeNull(),
    );
    await waitFor(() =>
      expect(api.callsTo(`GET ${HYPOTHESIS_ROUTE}`).length).toBeGreaterThan(reads),
    );

    // What was typed is kept, so the same criterion is sent again on the current version.
    fireEvent.click(screen.getByRole("button", { name: "Add the criterion" }));
    await waitFor(() => expect(server.current.criteria).toHaveLength(2));
    await waitFor(() =>
      expect((screen.getByLabelText("Observable outcome") as HTMLTextAreaElement).value).toBe(""),
    );
    const criteria = screen.getByRole("region", { name: "What would refute it" });
    expect(within(criteria).getByText(outcome)).toBeTruthy();
    const posted = await Promise.all(
      api.callsTo(`POST ${HYPOTHESIS_ROUTE}/criteria`).map(async (call) => {
        const body = (await call.request.json()) as Sent;
        return body.expected_version;
      }),
    );
    expect(posted).toEqual([1, 2]);

    server.changeElsewhere();
    const remove = screen.getByRole("button", {
      name: "Remove the proposal: Train PushSim on Kinetics-600 and evaluate it as WorldSim was.",
    });
    fireEvent.click(remove);
    expect(await screen.findByText("This record changed since you opened it")).toBeTruthy();
    expect(server.current.proposals).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Load the current version" }));
    await waitFor(() =>
      expect(screen.queryByText("This record changed since you opened it")).toBeNull(),
    );
    await waitFor(() => expect(server.current.row_version).toBe(4));
    fireEvent.click(
      screen.getByRole("button", {
        name: "Remove the proposal: Train PushSim on Kinetics-600 and evaluate it as WorldSim was.",
      }),
    );
    expect(await screen.findByText("No experiment proposal yet.")).toBeTruthy();
    expect(
      api
        .callsTo(`DELETE ${HYPOTHESIS_ROUTE}/proposals/:x`)
        .map((call) => call.url.searchParams.get("expected_version")),
    ).toEqual(["3", "4"]);
  });
});

describe("counter-evidence in answers", () => {
  it("shows what may contradict a statement, says none found elsewhere, and exports both", async () => {
    const saved = run();
    const answer = saved.answer!;
    const withNone = run({
      answer: {
        ...answer,
        counterevidence: {
          ...answer.counterevidence,
          searches: [
            ...answer.counterevidence.searches,
            {
              key: "1",
              statement: "WorldSim was trained on BAIR.",
              status: "none_found",
              note: "None found in the searched scope.",
              passages_considered: 6,
              findings: [],
              unlocated: 0,
            },
          ],
        },
      },
    });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/research-runs/:r": { body: withNone },
    });
    renderApp(`${PROJECT}/runs/${saved.id}`, api);

    const section = await screen.findByRole("region", { name: "Counter-evidence" });
    expect(
      within(section).getByText("1 passage may contradict or qualify what was searched for."),
    ).toBeTruthy();
    expect(within(section).getByText(/Judged by the built-in cue judge\./)).toBeTruthy();
    expect(within(section).getByText("Qualifies")).toBeTruthy();
    expect(
      within(section).getByText("However, WorldSim drifts after sixty-four frames."),
    ).toBeTruthy();
    expect(within(section).getByText("None found in the searched scope.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Export as Markdown" }));
    const markdown = await downloads[0]!.text();
    expect(markdown).toContain("## Counter-evidence");
    expect(markdown).toContain(
      "- Against: WorldSim was trained on BAIR.\n  - None found in the searched scope.",
    );
    expect(markdown).toContain(
      "  - Qualifies: The passage says the number does not hold on long rollouts.",
    );
  });

  it("says when the search failed or did not run, instead of showing silence as agreement", async () => {
    const saved = run();
    const failed = run({
      answer: {
        ...saved.answer!,
        counterevidence: { status: "failed", reason: "the judge timed out", searches: [] },
      },
    });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/research-runs/:r": { body: failed },
    });
    const view = renderApp(`${PROJECT}/runs/${saved.id}`, api);

    expect(await screen.findByText("The search for counter-evidence failed")).toBeTruthy();
    expect(screen.getByText(/the judge timed out/)).toBeTruthy();
    view.unmount();

    api.on("GET /api/v1/workspaces/:w/projects/:p/research-runs/:r", {
      body: run({
        answer: {
          ...saved.answer!,
          counterevidence: {
            status: "not_run",
            reason: "this answer was given before counter-evidence was searched",
            searches: [],
          },
        },
      }),
    });
    renderApp(`${PROJECT}/runs/${saved.id}`, api);
    expect(
      await screen.findByText(
        /Not searched: this answer was given before counter-evidence was searched/,
      ),
    ).toBeTruthy();
  });
});
