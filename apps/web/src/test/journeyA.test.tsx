import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fakeApi, json } from "./fakeApi";
import { claim, job, me, paper, version, W, workspace } from "./fixtures";
import { currentLocation, renderApp } from "./render";

afterEach(cleanup);

// Journey A: build a library. A researcher creates a workspace, uploads papers, follows
// ingestion, and reads what was extracted, with unverified items kept apart.

describe("journey A: building a library", () => {
  it("sends a visitor who is not signed in to sign in, and back afterwards", async () => {
    const api = fakeApi({
      "GET /api/v1/me": { body: me() },
      "GET /api/v1/workspaces": { body: { items: [] } },
    });
    renderApp(`/w/${W}/library`, api, { subject: null });

    expect(await screen.findByRole("heading", { name: /sign in/i })).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/subject/i), { target: { value: "alice" } });
    fireEvent.click(screen.getByRole("button", { name: /sign in/i }));

    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/library`));
    const asked = api.calls.filter((call) => call.url.pathname === "/api/v1/me");
    // Nothing is asked of the API before someone signs in.
    expect(asked.map((call) => call.request.headers.get("X-Dev-Subject"))).toEqual(["alice"]);
  });

  it("creates a workspace and opens its library", async () => {
    let workspaces: unknown[] = [];
    const api = fakeApi({
      "GET /api/v1/me": { body: me() },
      "GET /api/v1/workspaces": () => ({ body: { items: workspaces } }),
      "POST /api/v1/workspaces": async ({ request }) => {
        const body = (await request.json()) as { name: string; organization_id: string };
        const created = workspace({ name: body.name, organization_id: body.organization_id });
        workspaces = [created];
        return { status: 201, body: created };
      },
      "GET /api/v1/workspaces/:w": { body: workspace() },
      "GET /api/v1/workspaces/:w/papers": { body: { items: [] } },
    });
    renderApp("/", api);

    expect(await screen.findByText("No workspaces yet")).toBeTruthy();
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "World models" } });
    fireEvent.click(screen.getByRole("button", { name: "Create workspace" }));

    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/library`));
    expect(await screen.findByText("No papers yet")).toBeTruthy();
    const [created] = api.callsTo("POST /api/v1/workspaces");
    expect(created).toBeTruthy();
  });

  it("uploads a PDF and shows its ingestion state", async () => {
    const api = fakeApi({
      "GET /api/v1/me": { body: me() },
      "GET /api/v1/workspaces/:w": { body: workspace() },
      "GET /api/v1/workspaces/:w/papers": { body: { items: [] } },
      "POST /api/v1/workspaces/:w/uploads": {
        status: 201,
        body: {
          paper_id: paper().id,
          version: version(),
          job: job({ state: "PARSING" }),
          created: true,
        },
      },
      "GET /api/v1/workspaces/:w/ingestion-jobs/:job": { body: job({ state: "PARSING" }) },
    });
    renderApp(`/w/${W}/library`, api);

    const input = await screen.findByLabelText("Choose files");
    const file = new File(["%PDF-1.7"], "worldsim.pdf", { type: "application/pdf" });
    fireEvent.change(input, { target: { files: [file] } });

    const uploads = await screen.findByRole("list", { name: "Uploads in this session" });
    expect(await within(uploads).findByText("Reading the PDF")).toBeTruthy();
    expect(within(uploads).getByText("worldsim.pdf")).toBeTruthy();
    expect(within(uploads).getByRole("link", { name: "Open paper" }).getAttribute("href")).toBe(
      `/w/${W}/papers/${paper().id}`,
    );
    const [sent] = api.callsTo("POST /api/v1/workspaces/:w/uploads");
    // jsdom's FormData reaches Node's fetch without the file's name and bytes, so only the
    // shape of the request is checked here; the API tests cover the upload itself.
    expect(sent!.request.headers.get("content-type")).toMatch(/^multipart\/form-data; boundary=/);
    expect(await sent!.request.text()).toContain('Content-Disposition: form-data; name="file"');
  });

  it("lists ingestion history with failures and the actions the role allows", async () => {
    const api = fakeApi({
      "GET /api/v1/me": { body: me() },
      "GET /api/v1/workspaces/:w": { body: workspace() },
      "GET /api/v1/workspaces/:w/ingestion-jobs": {
        body: {
          items: [
            job({
              id: "00000000-0000-4000-8000-000000000021",
              state: "COMPLETED",
              finished_at: "2026-11-02T10:05:00Z",
            }),
            job({
              id: "00000000-0000-4000-8000-000000000022",
              state: "FAILED",
              failed_stage: "PARSING",
              failure_class: "parser_error",
              error: { detail: "the file is not a PDF" },
            }),
          ],
        },
      },
      "GET /api/v1/workspaces/:w/paper-versions": {
        body: {
          items: [
            {
              id: version().id,
              paper_id: paper().id,
              paper_title: paper().title,
              version_label: "v1",
              version_kind: "preprint",
              retraction_status: "none",
              created_at: version().created_at,
            },
          ],
        },
      },
    });
    renderApp(`/w/${W}/ingestion`, api);

    const table = await screen.findByRole("table");
    expect(await within(table).findByText("Completed")).toBeTruthy();
    expect(within(table).getByText("Failed")).toBeTruthy();
    expect(within(table).getByText(/the file is not a PDF/)).toBeTruthy();
    expect(within(table).getByRole("button", { name: /retry/i })).toBeTruthy();
    expect((await within(table).findAllByRole("link", { name: paper().title })).length).toBe(2);
  });

  it("keeps unverified claims apart from accepted ones", async () => {
    const api = fakeApi({
      "GET /api/v1/me": { body: me() },
      "GET /api/v1/workspaces/:w": { body: workspace() },
      "GET /api/v1/workspaces/:w/papers/:p": { body: paper() },
      "GET /api/v1/workspaces/:w/papers/:p/versions": { body: { items: [version()] } },
      "GET /api/v1/workspaces/:w/claims": {
        body: {
          items: [
            claim(),
            claim({
              id: "00000000-0000-4000-8000-000000000031",
              proposition: "WorldSim generalizes to unseen robots.",
              review_status: "proposed",
              accepted: false,
            }),
            claim({
              id: "00000000-0000-4000-8000-000000000032",
              proposition: "WorldSim needs no training data.",
              review_status: "rejected",
              accepted: false,
            }),
          ],
        },
      },
    });
    renderApp(`/w/${W}/papers/${paper().id}?tab=claims`, api);

    const accepted = await screen.findByText("WorldSim keeps scenes consistent for 500 frames.");
    expect(accepted.closest(".tray")).toBeNull();
    const tray = screen.getByRole("region", { name: "Unverified claims" });
    expect(within(tray).getByText("WorldSim generalizes to unseen robots.")).toBeTruthy();
    expect(within(tray).getByText(/waiting for review \(1\)/)).toBeTruthy();
    expect(screen.getByText("Rejected claims (1)")).toBeTruthy();
    const open = within(tray).getByRole("link", { name: "Open in PDF" });
    expect(open.getAttribute("href")).toBe(
      `/w/${W}/read/${version().id}?claim=00000000-0000-4000-8000-000000000031`,
    );
  });

  it("signs out when the API says the session has ended", async () => {
    const api = fakeApi({
      "GET /api/v1/me": () =>
        json(
          {
            type: "about:blank",
            title: "Unauthorized",
            status: 401,
            detail: "not signed in",
            code: "unauthenticated",
          },
          401,
        ),
      "GET /api/v1/workspaces": { body: { items: [] } },
    });
    const { store } = renderApp("/", api);

    expect(await screen.findByRole("heading", { name: /sign in/i })).toBeTruthy();
    expect(store.get("ri.devSubject")).toBeNull();
  });
});
