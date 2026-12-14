import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fakeApi } from "./fakeApi";
import {
  ASSESSMENT,
  assessment,
  claim,
  claimsInScope,
  CREATED,
  id,
  me,
  ORG,
  P,
  project,
  projectClaim,
  resultTable,
  versionSummary,
  W,
  workspace,
} from "./fixtures";
import { currentLocation, renderApp } from "./render";

// Journey D: assess a conflict. The rules propose candidates and a type; a person opens an
// assessment of two results; the page shows how their conditions compare, what else could
// explain the difference and the evidence of each side; a reviewer decides, and every
// revision is kept.

const base = {
  "GET /api/v1/me": { body: me() },
  "GET /api/v1/workspaces/:w": { body: workspace() },
  "GET /api/v1/workspaces/:w/projects": { body: { items: [project()] } },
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

const CONFLICTS = `/w/${W}/projects/${P}/conflicts`;

afterEach(() => cleanup());

describe("journey D: conflict assessment", () => {
  it("finds candidates and shows an assessment with its conditions, explanations and evidence", async () => {
    const candidate = assessment();
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/conflicts": { body: { items: [candidate] } },
      "POST /api/v1/workspaces/:w/projects/:p/conflicts/discover": {
        body: {
          rules: "conflict-rules-1",
          results_considered: 4,
          claims_considered: 2,
          pairs_found: 1,
          already_assessed: 0,
          truncated: false,
          created: [candidate],
        },
      },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a": { body: candidate },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a/history": {
        body: { items: [candidate] },
      },
    });
    renderApp(CONFLICTS, api);

    fireEvent.click(await screen.findByRole("button", { name: "Find candidate conflicts" }));
    expect(await screen.findByText("1 new candidate to review")).toBeTruthy();
    expect(screen.getByText(/A candidate is not a conflict: a person decides\./)).toBeTruthy();

    fireEvent.click(
      await screen.findByRole("link", { name: /WorldSim: FVD 95.1 versus WorldSim: FVD 120.0/ }),
    );
    await waitFor(() => expect(currentLocation()).toBe(`${CONFLICTS}/${ASSESSMENT}`));

    const types = await screen.findByLabelText("Conflict type");
    expect(within(types).getByText("Not enough evidence to tell")).toBeTruthy();
    expect(within(types).getByText("Not decided yet")).toBeTruthy();
    const sideB = screen.getByRole("region", { name: "Side B" });
    expect(
      within(sideB).getByRole("link", { name: "Revisiting WorldSim for Robot Pushing" }),
    ).toBeTruthy();

    const table = screen.getByRole("table");
    const resolution = within(table).getByRole("row", { name: /resolution/i });
    expect(within(resolution).getByText("256 px")).toBeTruthy();
    expect(within(resolution).getByText("64 px")).toBeTruthy();
    expect(within(resolution).getByText("Differ")).toBeTruthy();
    const dataset = within(table).getByRole("row", { name: /dataset/i });
    expect(within(dataset).getByText("BAIR (inferred)")).toBeTruthy();
    expect(within(dataset).getByText(/inferred values never decide/)).toBeTruthy();
    expect(screen.getByText(/may have been read wrongly from the paper/)).toBeTruthy();

    const evidenceB = screen.getByRole("region", { name: "Evidence of side B" });
    expect(within(evidenceB).getByText("WorldSim 120.0")).toBeTruthy();
    expect(within(evidenceB).getByRole("link", { name: "Open in PDF" }).getAttribute("href")).toBe(
      `/w/${W}/evidence/${id(62)}`,
    );
    expect(await screen.findByText("This revision")).toBeTruthy();
  });

  it("records a reviewer's decision with the version the reviewer read", async () => {
    const candidate = assessment();
    const reviewing = assessment({ status: "under_review", row_version: 2 });
    const decided = assessment({
      status: "assessed",
      row_version: 3,
      conflict_type: "conditional",
      decision: "The resolutions differ, so the numbers are not comparable.",
      decided_at: CREATED,
    });
    let current = candidate;
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a": () => ({ body: current }),
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a/history": () => ({
        body: { items: [current] },
      }),
      "POST /api/v1/workspaces/:w/projects/:p/conflicts/:a/start-review": () => {
        current = reviewing;
        return { body: reviewing };
      },
      "POST /api/v1/workspaces/:w/projects/:p/conflicts/:a/assess": () => {
        current = decided;
        return { body: decided };
      },
    });
    renderApp(`${CONFLICTS}/${ASSESSMENT}`, api);

    fireEvent.click(await screen.findByRole("button", { name: "Start review" }));
    const form = await screen.findByRole("form", { name: "Assess the conflict" });
    fireEvent.change(within(form).getByLabelText("Conflict type"), {
      target: { value: "conditional" },
    });
    fireEvent.change(within(form).getByLabelText("Conclusion"), {
      target: { value: decided.decision },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Record the decision" }));

    // The typed conclusion is also the text of the textarea, so wait for the form to go.
    expect(await screen.findByRole("button", { name: "Revise this decision" })).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Assess the conflict" })).toBeNull();
    // Once in the decision itself and once in the history.
    expect(screen.getAllByText(decided.decision!)).toHaveLength(2);
    const history = screen.getByRole("region", { name: "History" });
    expect(within(history).getByText(decided.decision!)).toBeTruthy();
    const [start] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/conflicts/:a/start-review");
    expect(await start!.request.json()).toEqual({ expected_version: 1 });
    const [assess] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/conflicts/:a/assess");
    expect(await assess!.request.json()).toEqual({
      expected_version: 2,
      conflict_type: "conditional",
      decision: decided.decision,
      rationale: null,
    });
    const types = screen.getByLabelText("Conflict type");
    expect(within(types).getByText("Depends on a condition")).toBeTruthy();
  });

  it("refuses a decision on a record that changed, and offers the current version", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a": { body: assessment() },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a/history": {
        body: { items: [assessment()] },
      },
      "POST /api/v1/workspaces/:w/projects/:p/conflicts/:a/start-review": {
        status: 409,
        body: {
          type: "about:blank",
          title: "Conflict",
          status: 409,
          detail: "the record changed since it was read; reload it and try again",
          code: "conflict",
        },
      },
    });
    renderApp(`${CONFLICTS}/${ASSESSMENT}`, api);

    fireEvent.click(await screen.findByRole("button", { name: "Start review" }));

    expect(await screen.findByText("This record changed since you opened it")).toBeTruthy();
    expect(screen.getByText(/Nothing was saved\./)).toBeTruthy();
    const before = api.callsTo("GET /api/v1/workspaces/:w/projects/:p/conflicts/:a").length;
    fireEvent.click(screen.getByRole("button", { name: "Load the current version" }));
    await waitFor(() =>
      expect(api.callsTo("GET /api/v1/workspaces/:w/projects/:p/conflicts/:a").length).toBe(
        before + 1,
      ),
    );
  });

  it("revising a decision opens a new revision and keeps the old one in the history", async () => {
    const decided = assessment({
      status: "assessed",
      conflict_type: "direct_empirical",
      decision: "They disagree.",
      decided_at: CREATED,
      row_version: 3,
    });
    const revised = assessment({ id: id(301), supersedes_id: ASSESSMENT, revisions: 2 });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a": ({ params }) => ({
        body: params.a === ASSESSMENT ? decided : revised,
      }),
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a/history": {
        body: { items: [{ ...decided, is_current: false }, revised] },
      },
      "POST /api/v1/workspaces/:w/projects/:p/conflicts/:a/revise": { status: 201, body: revised },
    });
    renderApp(`${CONFLICTS}/${ASSESSMENT}`, api);

    fireEvent.click(await screen.findByRole("button", { name: "Revise this decision" }));

    await waitFor(() => expect(currentLocation()).toBe(`${CONFLICTS}/${id(301)}`));
    const [sent] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/conflicts/:a/revise");
    expect(await sent!.request.json()).toEqual({ expected_version: 3 });
    const history = await screen.findByRole("region", { name: "History" });
    expect(await within(history).findByText("They disagree.")).toBeTruthy();
    expect(within(history).getByRole("link", { name: "Open this revision" })).toBeTruthy();
    expect(screen.getByText(/revision 2/)).toBeTruthy();
  });

  it("opens an assessment of two results selected in the results table", async () => {
    const opened = assessment({ origin: "human" });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/projects/:p/results": { body: resultTable(null) },
      "POST /api/v1/workspaces/:w/projects/:p/conflicts": { status: 201, body: opened },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a": { body: opened },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a/history": { body: { items: [opened] } },
    });
    renderApp(`/w/${W}/projects/${P}/results`, api);

    const assess = await screen.findByRole("button", { name: "Assess these two for a conflict" });
    expect((assess as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(
      await screen.findByLabelText(/Select PushSim: Video Prediction for Robot Pushing, PushSim/),
    );
    fireEvent.click(
      screen.getByLabelText(/Select WorldSim: Long-Horizon Video World Models, WorldSim/),
    );
    fireEvent.click(assess);

    await waitFor(() => expect(currentLocation()).toBe(`${CONFLICTS}/${ASSESSMENT}`));
    const [sent] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/conflicts");
    expect(await sent!.request.json()).toEqual({
      side_a: { type: "result", id: id(140) },
      side_b: { type: "result", id: id(120) },
    });
  });

  it("pairs a claim of the project with a claim read from one of its papers", async () => {
    const own = projectClaim();
    const fromPaper = claim();
    const opened = assessment({
      side_a: { type: "claim", id: own.id },
      side_b: { type: "claim", id: fromPaper.id },
    });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/claims": claimsInScope([own, fromPaper]),
      "GET /api/v1/workspaces/:w/paper-versions": { body: { items: [versionSummary()] } },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts": { body: { items: [] } },
      "POST /api/v1/workspaces/:w/projects/:p/conflicts": { status: 201, body: opened },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a": { body: opened },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a/history": {
        body: { items: [opened] },
      },
    });
    renderApp(CONFLICTS, api);

    fireEvent.click(await screen.findByText("Compare two claims of this project"));
    const first = screen.getByLabelText("First claim");
    await waitFor(() =>
      expect(
        within(first).getByRole("group", { name: "WorldSim: Long-Horizon Video World Models, v1" }),
      ).toBeTruthy(),
    );
    const ownGroup = within(first).getByRole("group", { name: "Asserted in this project" });
    expect(
      within(ownGroup).getByRole("option", {
        name: "Latent rollouts drift less when trained on longer clips. (proposed)",
      }),
    ).toBeTruthy();
    const [listed] = api.callsTo("GET /api/v1/workspaces/:w/claims");
    expect(listed!.url.searchParams.get("project_id")).toBe(P);
    expect(listed!.url.searchParams.get("include_papers")).toBe("true");

    fireEvent.change(first, { target: { value: own.id } });
    fireEvent.change(screen.getByLabelText("Second claim"), { target: { value: fromPaper.id } });
    fireEvent.click(screen.getByRole("button", { name: "Open an assessment" }));

    await waitFor(() => expect(currentLocation()).toBe(`${CONFLICTS}/${ASSESSMENT}`));
    const [sent] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/conflicts");
    expect(await sent!.request.json()).toEqual({
      side_a: { type: "claim", id: own.id },
      side_b: { type: "claim", id: fromPaper.id },
    });
  });

  it("lets a viewer read assessments but offers no action that changes them", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/me": { body: viewer },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts": { body: { items: [assessment()] } },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a": { body: assessment() },
      "GET /api/v1/workspaces/:w/projects/:p/conflicts/:a/history": {
        body: { items: [assessment()] },
      },
      "GET /api/v1/workspaces/:w/projects/:p/results": { body: resultTable(null) },
    });
    const view = renderApp(`${CONFLICTS}?status=candidate`, api);

    expect(await screen.findByRole("link", { name: /WorldSim: FVD 95.1 versus/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Find candidate conflicts" })).toBeNull();
    const [listed] = api.callsTo("GET /api/v1/workspaces/:w/projects/:p/conflicts");
    expect(listed!.url.searchParams.get("status")).toBe("candidate");
    expect((screen.getByLabelText("Status") as HTMLSelectElement).value).toBe("candidate");

    fireEvent.click(screen.getByRole("link", { name: /WorldSim: FVD 95.1 versus/ }));
    expect(await screen.findByRole("table")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Start review" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Decide" })).toBeNull();
    view.unmount();

    renderApp(`/w/${W}/projects/${P}/results`, api);
    expect(await screen.findByRole("table")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Assess these two for a conflict" })).toBeNull();
  });
});
