import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fakeApi } from "./fakeApi";
import { edge, id, me, node, paper, relationship, version, W, workspace } from "./fixtures";
import { renderApp } from "./render";

afterEach(cleanup);

// Journey B: explore relationships. From a paper to the methods, datasets and metrics it
// names, to the passage each was read from, to an entity, and along paths between papers.

const base = {
  "GET /api/v1/me": { body: me() },
  "GET /api/v1/workspaces/:w": { body: workspace() },
};

const PUSHSIM = id(14);
const BAIR = id(50);

describe("journey B: exploring relationships", () => {
  it("shows a paper's relationships with readable names and a link to the evidence", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/papers/:p": { body: paper() },
      "GET /api/v1/workspaces/:w/papers/:p/versions": { body: { items: [version()] } },
      "GET /api/v1/workspaces/:w/paper-versions/:v/relationships": {
        body: {
          items: [
            relationship(),
            relationship({
              id: id(41),
              predicate: "MEASURED_WITH",
              object_id: id(51),
              object_label: "FVD",
              review_status: "proposed",
            }),
          ],
        },
      },
    });
    renderApp(`/w/${W}/papers/${paper().id}?tab=relationships`, api);

    const dataset = await screen.findByRole("link", { name: "BAIR Robot Pushing" });
    expect(dataset.getAttribute("href")).toBe(`/w/${W}/entities/${BAIR}`);
    const item = dataset.closest("li")!;
    expect(within(item).getByText("uses dataset")).toBeTruthy();
    expect(within(item).getByText("Read from the paper")).toBeTruthy();
    expect(within(item).getByRole("link", { name: "Open in PDF" }).getAttribute("href")).toBe(
      `/w/${W}/read/${version().id}?span=${id(60)}`,
    );
    // The metric was proposed but not accepted: it waits in the review tray.
    const tray = screen.getByRole("region", { name: "Unverified relationships" });
    expect(within(tray).getByRole("link", { name: "FVD" })).toBeTruthy();
  });

  it("lists an entity's papers with the evidence for each", async () => {
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/entities/:e/history": {
        body: {
          entity: {
            id: BAIR,
            entity_type: "dataset",
            canonical_name: "BAIR Robot Pushing",
            status: "active",
            merged_into_id: null,
          },
          aliases: ["BAIR"],
          merges: [],
        },
      },
      "GET /api/v1/workspaces/:w/entities/:e/papers": {
        body: {
          projection_version: 3,
          items: [
            {
              paper: node(),
              predicates: ["USES_DATASET"],
              evidence_span_ids: [id(60)],
              edges: [edge()],
            },
          ],
        },
      },
    });
    renderApp(`/w/${W}/entities/${BAIR}`, api);

    expect(await screen.findByRole("heading", { name: "BAIR Robot Pushing" })).toBeTruthy();
    expect(screen.getByText(/also written BAIR/)).toBeTruthy();
    const link = await screen.findByRole("link", { name: paper().title });
    const item = link.closest("li")!;
    expect(within(item).getByText("uses dataset")).toBeTruthy();
    expect(within(item).getByRole("link", { name: "Open in PDF" }).getAttribute("href")).toBe(
      `/w/${W}/evidence/${id(60)}`,
    );
  });

  it("finds a node, follows its neighbourhood and shows paths with their direction", async () => {
    const worldsim = node();
    const bair = node({
      id: id(71),
      node_type: "entity",
      canonical_id: BAIR,
      label: "BAIR Robot Pushing",
      paper_id: null,
    });
    const pushsim = node({
      id: id(72),
      canonical_id: PUSHSIM,
      label: "PushSim: Video Prediction for Robot Pushing",
      paper_id: PUSHSIM,
    });
    const uses = edge();
    const pushUses = edge({
      id: id(81),
      source_node_id: id(72),
      target_node_id: id(71),
      paper_id: PUSHSIM,
      relationship_id: id(42),
    });
    const api = fakeApi({
      ...base,
      "GET /api/v1/workspaces/:w/graph": {
        body: {
          projection_version: 3,
          projection_status: "current",
          built_at: "2026-11-02T10:00:00Z",
          details: {},
          node_counts: { paper: 2, entity: 1 },
          edge_counts: { USES_DATASET: 2 },
        },
      },
      "GET /api/v1/workspaces/:w/graph/nodes": {
        body: { projection_version: 3, items: [worldsim] },
      },
      "GET /api/v1/workspaces/:w/graph/nodes/:n/neighborhood": {
        body: { projection_version: 3, nodes: [worldsim, bair], edges: [uses], truncated: false },
      },
      "GET /api/v1/workspaces/:w/graph/paths": {
        body: {
          projection_version: 3,
          truncated: false,
          paths: [{ length: 2, nodes: [worldsim, bair, pushsim], edges: [uses, pushUses] }],
        },
      },
    });
    renderApp(`/w/${W}/explore`, api);

    expect(await screen.findByText(/Graph build 3 · 3 nodes/)).toBeTruthy();
    const start = screen.getByRole("search", { name: "Start from" });
    fireEvent.change(within(start).getByRole("searchbox"), { target: { value: "WorldSim" } });
    fireEvent.click(within(start).getByRole("button", { name: "Find" }));
    fireEvent.click(await screen.findByRole("button", { name: /WorldSim/ }));

    const records = await screen.findByRole("region", { name: "Connected records" });
    expect(await within(records).findByRole("link", { name: "BAIR Robot Pushing" })).toBeTruthy();

    // Paths: chosen through the URL here, as a shared link would.
    cleanup();
    renderApp(`/w/${W}/explore?node=${worldsim.id}&target=${pushsim.id}`, api);
    const steps = await screen.findByText("2 steps");
    const path = steps.parentElement!.querySelector(".path")!;
    expect(path.textContent).toMatch(
      /WorldSim.*→ uses dataset →.*BAIR Robot Pushing.*← uses dataset ←.*PushSim/,
    );
  });
});
