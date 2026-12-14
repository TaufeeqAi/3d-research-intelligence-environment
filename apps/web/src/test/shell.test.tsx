import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import { fakeApi } from "./fakeApi";
import { me, paper, W, workspace } from "./fixtures";
import { currentLocation, renderApp } from "./render";

afterEach(cleanup);

// The command palette (cmdk) measures its list and scrolls the active item
// into view; jsdom has neither.
beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  Element.prototype.scrollIntoView ??= () => {};
});

/** The KPI tile whose label is `label`. */
function statCard(label: string): HTMLElement {
  return screen.getByText(label).closest("div")!.parentElement!;
}

const OVERVIEW = {
  papers: 28,
  paper_versions: 28,
  projects: 1,
  entities: 57,
  ingestion: { COMPLETED: 24, PARSING: 1, UPLOADED: 2, FAILED: 1 },
  claims: { proposed: 450, machine_verified: 30 },
  results: { proposed: 127 },
  relationships: { proposed: 190 },
  conflicts: { candidate: 2, assessed: 1 },
  hypotheses: { draft: 1, under_review: 1 },
};

describe("signing in", () => {
  it("says when the subject is not a registered user, and stays signed out", async () => {
    const api = fakeApi({
      "GET /api/v1/me": {
        status: 401,
        body: {
          type: "about:blank",
          title: "Not authenticated",
          status: 401,
          detail: "this identity is not registered or is not active",
          code: "unauthenticated",
        },
      },
    });
    const { store } = renderApp("/sign-in", api, { subject: null });

    fireEvent.change(await screen.findByLabelText("User subject"), {
      target: { value: "alice" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      await screen.findByText(/No active user is registered with the subject “alice”/),
    ).toBeTruthy();
    expect(screen.getByLabelText("User subject").getAttribute("aria-invalid")).toBe("true");
    expect(store.get("ri.devSubject")).toBeNull();
    expect(currentLocation()).toBe("/sign-in");
  });
});

describe("the workspace overview", () => {
  it("opens for the bare workspace path and shows the workspace's counts", async () => {
    const api = fakeApi({
      "GET /api/v1/me": { body: me() },
      "GET /api/v1/workspaces": { body: { items: [workspace()] } },
      "GET /api/v1/workspaces/:w": { body: workspace() },
      "GET /api/v1/workspaces/:w/overview": { body: OVERVIEW },
      "GET /api/v1/workspaces/:w/projects": { body: { items: [] } },
      "GET /api/v1/workspaces/:w/papers": { body: { items: [paper()] } },
      "GET /api/v1/workspaces/:w/ingestion-jobs": { body: { items: [] } },
    });
    renderApp(`/w/${W}`, api);

    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/overview`));
    await screen.findByText("Claims to review");
    expect(within(statCard("Claims to review")).getByText("450")).toBeTruthy();
    expect(within(statCard("Papers")).getByText("28")).toBeTruthy();
    // 24 of 28 processed; the bar's name lists every group with its count.
    expect(within(statCard("Processed")).getByText("86%")).toBeTruthy();
    const bar = screen.getByRole("img", { name: /Ingestion of 28 papers/ });
    expect(bar.getAttribute("aria-label")).toBe(
      "Ingestion of 28 papers. Completed: 24, In progress: 1, Queued: 2, Failed: 1.",
    );
    const attention = screen.getByRole("heading", { name: "Needs attention" }).closest("div")!
      .parentElement!.parentElement!;
    expect(
      within(attention).getByRole("link", { name: /450 claims waiting for review/ }),
    ).toBeTruthy();
    expect(within(attention).getByRole("link", { name: /1 uploads failed/ })).toBeTruthy();
    expect(within(attention).getByRole("link", { name: /2 conflicts to assess/ })).toBeTruthy();
    expect(within(attention).getByRole("link", { name: /1 hypotheses to review/ })).toBeTruthy();
    // The sidebar marks the overview as the current section.
    const main = screen.getByRole("navigation", { name: "Main" });
    expect(within(main).getByRole("link", { name: "Overview" }).getAttribute("aria-current")).toBe(
      "page",
    );
  });

  it("finds a paper by title from the command palette", async () => {
    const api = fakeApi({
      "GET /api/v1/me": { body: me() },
      "GET /api/v1/workspaces": { body: { items: [workspace()] } },
      "GET /api/v1/workspaces/:w": { body: workspace() },
      "GET /api/v1/workspaces/:w/overview": { body: OVERVIEW },
      "GET /api/v1/workspaces/:w/projects": { body: { items: [] } },
      "GET /api/v1/workspaces/:w/papers": { body: { items: [paper()] } },
      "GET /api/v1/workspaces/:w/ingestion-jobs": { body: { items: [] } },
    });
    renderApp(`/w/${W}/overview`, api);
    await screen.findByText("Claims to review");

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const dialog = await screen.findByRole("dialog", { name: "Search or jump to" });
    const option = await within(dialog).findByRole("option", { name: new RegExp(paper().title) });
    fireEvent.click(option);

    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/papers/${paper().id}`));
  });
});
