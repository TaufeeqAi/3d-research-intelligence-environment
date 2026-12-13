import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fakeApi } from "./fakeApi";
import {
  build,
  community,
  communityDetail,
  comparedResult,
  DRIVING,
  id,
  LANEGEN_GROUP,
  me,
  P,
  project,
  run,
  themeIndex,
  W,
  workspace,
} from "./fixtures";
import { renderApp } from "./render";

afterEach(cleanup);

// Corpus intelligence: themes of the corpus found in the knowledge graph, reported results
// with their conditions in answers, and the retrieval paths an answer or a search took.

const base = {
  "GET /api/v1/me": { body: me() },
  "GET /api/v1/workspaces/:w": { body: workspace() },
};

const viewer = me({
  roles: [
    {
      organization_id: me().roles[0]!.organization_id,
      organization_name: "Vision Lab",
      role: "viewer",
      permissions: ["read"],
    },
  ],
});

describe("themes of the corpus", () => {
  it("lists the broadest groups, says how the index was built and lets an owner rebuild it", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/graphrag": { body: themeIndex() },
      "GET /api/v1/workspaces/:w/graphrag/communities": { body: { items: [community()] } },
      "POST /api/v1/workspaces/:w/graphrag/builds": {
        status: 202,
        body: { build: build({ id: id(202), version: 2, status: "requested" }), created: true },
      },
    });
    renderApp(`/w/${W}/themes`, api);

    const group = await screen.findByRole("link", { name: "nuScenes, FVD, video generation" });
    expect(group.getAttribute("href")).toBe(`/w/${W}/themes/${DRIVING}`);
    const item = group.closest("li")!;
    expect(within(item).getByText("Assembled from the graph")).toBeTruthy();
    expect(within(item).getByText(/3 papers · 4 entities/)).toBeTruthy();
    expect(screen.getByText(/Summaries assembled from the graph, without a model/)).toBeTruthy();
    expect(screen.getByText(/generated guides, not evidence/)).toBeTruthy();
    const [list] = api.callsTo("GET /api/v1/workspaces/:w/graphrag/communities");
    expect(list!.url.searchParams.get("level")).toBe("0");

    fireEvent.click(screen.getByRole("button", { name: "Rebuild the themes" }));
    await waitFor(() =>
      expect(api.callsTo("POST /api/v1/workspaces/:w/graphrag/builds")).toHaveLength(1),
    );
  });

  it("warns that a stale index is still used, and offers no rebuild to a viewer", async () => {
    const api = fakeApi({
      "GET /api/v1/me": { body: viewer },
      "GET /api/v1/workspaces/:w": { body: workspace() },
      "GET /api/v1/workspaces/:w/graphrag": {
        body: themeIndex({ stale: true, current: build({ stale_since: "2026-11-03T10:00:00Z" }) }),
      },
      "GET /api/v1/workspaces/:w/graphrag/communities": { body: { items: [community()] } },
    });
    renderApp(`/w/${W}/themes`, api);

    expect(await screen.findByText("The knowledge graph has changed")).toBeTruthy();
    expect(screen.getByText(/Answers still use it, and say so/)).toBeTruthy();
    await screen.findByRole("link", { name: "nuScenes, FVD, video generation" });
    expect(screen.queryByRole("button", { name: "Rebuild the themes" })).toBeNull();
  });

  it("says when there is no index yet and shows a failed build", async () => {
    const failed = build({
      status: "failed",
      error: {
        failure_class: "invalid_input",
        message: "the workspace has no knowledge graph yet",
      },
    });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/graphrag": {
        body: themeIndex({ current: null, builds: [failed], levels: [] }),
      },
    });
    renderApp(`/w/${W}/themes`, api);

    expect(await screen.findByText("No themes yet")).toBeTruthy();
    expect(screen.getByText("the workspace has no knowledge graph yet")).toBeTruthy();
    expect(api.callsTo("GET /api/v1/workspaces/:w/graphrag/communities")).toHaveLength(0);
  });

  it("shows a group as a guide whose findings lead to the evidence", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/graphrag/communities/:c": { body: communityDetail() },
    });
    renderApp(`/w/${W}/themes/${DRIVING}`, api);

    expect(
      await screen.findByRole("heading", { level: 1, name: "nuScenes, FVD, video generation" }),
    ).toBeTruthy();
    expect(screen.getByText("A guide, not evidence")).toBeTruthy();
    const findings = screen.getByRole("region", { name: "Findings" });
    expect(within(findings).getByRole("link", { name: "Evidence 1" }).getAttribute("href")).toBe(
      `/w/${W}/evidence/${id(220)}`,
    );
    const members = screen.getByRole("region", { name: "Members" });
    expect(
      within(members)
        .getByRole("link", { name: "LaneGen: Lane-Aware Driving Video Generation" })
        .getAttribute("href"),
    ).toBe(`/w/${W}/papers/${id(230)}`);
    expect(within(members).getByRole("link", { name: "nuScenes" }).getAttribute("href")).toBe(
      `/w/${W}/entities/${id(240)}`,
    );
    expect(screen.getByRole("link", { name: "LaneGen" }).getAttribute("href")).toBe(
      `/w/${W}/themes/${LANEGEN_GROUP}`,
    );
  });
});

describe("corpus intelligence in answers and search", () => {
  const projectBase = {
    ...base,
    "GET /api/v1/workspaces/:w/projects": { body: { items: [project()] } },
  };

  it("shows reported results with their conditions, the paths taken and the themes consulted", async () => {
    const reference = comparedResult();
    const other = comparedResult({
      result_id: id(251),
      paper_id: id(14),
      paper_title: "PushSim: Video Prediction for Robot Pushing",
      paper_version_id: id(15),
      subject: null,
      value_text: "120.4",
      reference: false,
      conditions_accepted: false,
      comparability: {
        level: "not_comparable",
        metric_family: "distributional",
        same_metric: true,
        differing: ["resolution"],
        unconfirmed: [],
        non_key_differences: [],
        inferred_differences: [],
        flags: [],
      },
    });
    const base = run();
    const answered = run({
      answer: {
        ...base.answer!,
        statements: [{ ...base.answer!.statements[0]!, results: [reference.result_id] }],
        comparisons: [
          {
            metric_id: id(110),
            metric_name: "FVD",
            direction: "lower_is_better",
            reference_result_id: reference.result_id,
            rows: [reference, other],
            truncated: true,
          },
        ],
        coverage: {
          ...base.answer!.coverage,
          paths: ["text", "structured", "graphrag_local"],
          path_reasons: {
            text: "every question searches the text",
            structured: "names the metric FVD",
            graphrag_local: "asks what the papers say about BAIR Robot Pushing",
          },
          communities: [
            {
              id: DRIVING,
              title: "BAIR Robot Pushing, SSIM",
              level: 0,
              anchors: ["BAIR Robot Pushing"],
              path: "graphrag_local",
              index_version: 2,
            },
          ],
        },
      },
    });
    const api = fakeApi({
      ...projectBase,
      "GET /api/v1/workspaces/:w/projects/:p/research-runs/:r": { body: answered },
    });
    renderApp(`/w/${W}/projects/${P}/runs/${answered.id}`, api);

    const table = await screen.findByRole("table", { name: /FVD/ });
    const rows = within(table).getAllByRole("row");
    expect(within(rows[1]!).getByText("Reference")).toBeTruthy();
    expect(within(rows[1]!).getByText("dataset: BAIR Robot Pushing")).toBeTruthy();
    expect(within(rows[2]!).getByText("Method not named")).toBeTruthy();
    expect(within(rows[2]!).getByText("Not comparable")).toBeTruthy();
    expect(within(rows[2]!).getByText("Differs in resolution.")).toBeTruthy();
    expect(within(rows[2]!).getByText("Not reviewed yet.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "results table" }).getAttribute("href")).toBe(
      `/w/${W}/projects/${P}/results`,
    );
    // The statement links to the result it states.
    const chip = screen.getByRole("link", { name: "FVD 95.1 · WorldSim" });
    expect(chip.getAttribute("href")).toBe(`#result-${answered.id}-${reference.result_id}`);

    fireEvent.click(screen.getByText("What was searched"));
    const searched = within(screen.getByText("What was searched").closest("details")!);
    expect(searched.getByText("Reported results")).toBeTruthy();
    expect(searched.getByText(/names the metric FVD/)).toBeTruthy();
    const theme = searched.getByRole("link", { name: "BAIR Robot Pushing, SSIM" });
    expect(theme.getAttribute("href")).toBe(`/w/${W}/themes/${DRIVING}`);
    expect(searched.getByText(/never a summary/)).toBeTruthy();
  });

  it("searches exactly the paths chosen and says what routing would have added", async () => {
    const api = fakeApi({
      ...projectBase,
      "POST /api/v1/workspaces/:w/projects/:p/search": {
        body: {
          retrieval_run_id: id(300),
          mode: "hybrid",
          plan: { planner: "rules-2", intent: "corpus", mode: "hybrid", queries: [] },
          coverage: {
            corpus_snapshot_id: "snapshot-1",
            papers_in_scope: 6,
            papers_indexed: 6,
            paper_versions_indexed: 6,
          },
          candidates_considered: 40,
          duplicates_removed: 0,
          reranker: null,
          hits: [],
          routing: {
            router: "router-1",
            paths: ["text", "graphrag_global"],
            proposed: ["text", "graphrag_global"],
            reasons: { graphrag_global: "asks about the papers as a whole" },
            required: ["graphrag_global"],
            enabled: ["structured"],
          },
          graph: null,
          structured: null,
          graphrag_local: null,
          graphrag_global: {
            path: "graphrag_global",
            index_id: BUILD_ID,
            index_version: 1,
            stale: true,
            communities: [{ id: DRIVING, title: "nuScenes, FVD", level: 0, anchors: [] }],
            spans: 9,
            chunks: 7,
            selection: "broadest",
          },
        },
      },
    });
    renderApp(`/w/${W}/projects/${P}/search`, api);

    fireEvent.change(await screen.findByLabelText("Search the project's papers"), {
      target: { value: "What are the main themes?" },
    });
    fireEvent.click(screen.getByLabelText("Themes across the papers"));
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByText(/Also searched: Themes across the papers/)).toBeTruthy();
    const [call] = api.callsTo("POST /api/v1/workspaces/:w/projects/:p/search");
    const body = (await call!.request.clone().json()) as { paths?: string[] };
    expect(body.paths).toEqual(["graphrag_global"]);
    expect(screen.getByRole("link", { name: "nuScenes, FVD" }).getAttribute("href")).toBe(
      `/w/${W}/themes/${DRIVING}`,
    );
    expect(screen.getByText(/older than the knowledge graph/)).toBeTruthy();
  });
});

const BUILD_ID = id(200);
