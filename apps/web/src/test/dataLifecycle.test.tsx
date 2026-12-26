import type { DataExport, Deletion, DeletionPreview, Me } from "@research/api-client";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { devSubjectKey, memoryStore } from "../session";
import { fakeApi, type FakeApi } from "./fakeApi";
import { DESKTOP_ORIGIN, fakeBridge } from "./fakeBridge";
import { CREATED, id, me, ORG, P, project, W, workspace } from "./fixtures";
import { currentLocation, renderApp } from "./render";
import { renderRoot, serverMeta } from "./renderRoot";

// Export and deletion of projects and workspaces (docs/architecture/data-lifecycle.md).

const EXPORT = "00000000-0000-4000-8000-0000abcd1234";
const DAY = 86_400_000;

let saved: { name: string; blob: Blob }[] = [];

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  Element.prototype.scrollIntoView ??= () => {};
});

beforeEach(() => {
  saved = [];
  let last: Blob | undefined;
  URL.createObjectURL = vi.fn((blob: Blob) => {
    last = blob;
    return "blob:test";
  });
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    if (this.download && last) saved.push({ name: this.download, blob: last });
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window, "showSaveFilePicker");
});

type Permissions = Me["roles"][number]["permissions"];

function person(role: "org_admin" | "workspace_owner" | "viewer"): Me {
  const own: Permissions = ["read", "manage_projects", "export_and_delete_projects"];
  const permissions: Record<typeof role, Permissions> = {
    org_admin: [...own, "manage_workspaces", "export_and_delete_workspaces"],
    workspace_owner: own,
    viewer: ["read"],
  };
  return me({
    roles: [
      {
        organization_id: ORG,
        organization_name: "Vision Lab",
        role,
        permissions: permissions[role],
      },
    ],
  });
}

function deletion(overrides: Partial<Deletion> = {}): Deletion {
  return {
    id: id(70),
    kind: "project",
    workspace_id: W,
    project_id: P,
    name: project().name,
    state: "pending",
    step: "stop",
    requested_at: CREATED,
    execute_after: new Date(Date.now() + 7 * DAY - 60_000).toISOString(),
    cancelled_at: null,
    started_at: null,
    finished_at: null,
    records_removed: 0,
    files_removed: 0,
    index_points_removed: 0,
    retrying: false,
    can_cancel: true,
    ...overrides,
  };
}

function preview(overrides: Partial<DeletionPreview> = {}): DeletionPreview {
  return {
    kind: "project",
    workspace_id: W,
    project_id: P,
    name: project().name,
    removed: { projects: 1, answers: 3, hypotheses: 2, exports: 1, supporting: 14 },
    kept: { papers: 4 },
    total_records: 21,
    grace_seconds: 7 * 86_400,
    ...overrides,
  };
}

function exported(overrides: Partial<DataExport> = {}): DataExport {
  return {
    id: EXPORT,
    workspace_id: W,
    project_id: P,
    state: "ready",
    created_at: "2026-12-24T09:30:00Z",
    finished_at: "2026-12-24T09:31:00Z",
    expires_at: new Date(Date.now() + 3 * DAY).toISOString(),
    counts: { papers: 4, claims: 20, files: 4, people: 2 },
    missing_files: 0,
    size_bytes: 12_400_000,
    sha256: "ab".repeat(32),
    error: null,
    ...overrides,
  };
}

function api(as: Me, routes: Parameters<typeof fakeApi>[0] = {}): FakeApi {
  return fakeApi({
    "GET /api/v1/meta": { body: serverMeta() },
    "GET /api/v1/me": { body: as },
    "GET /api/v1/workspaces": { body: { items: [workspace()] } },
    "GET /api/v1/workspaces/:w": { body: workspace() },
    "GET /api/v1/workspaces/:w/projects": { body: { items: [project()] } },
    "GET /api/v1/workspaces/:w/projects/:p/papers": { body: { items: [] } },
    "GET /api/v1/workspaces/:w/deletions": { body: { items: [] } },
    "GET /api/v1/deletions": { body: { items: [] } },
    "GET /api/v1/workspaces/:w/exports": { body: { items: [] } },
    "GET /api/v1/workspaces/:w/projects/:p/deletion-preview": { body: preview() },
    ...routes,
  });
}

const PROJECT_PAGE = `/w/${W}/projects/${P}/data`;
const WORKSPACE_PAGE = `/w/${W}/data`;
const PROJECT_DELETION = "POST /api/v1/workspaces/:w/projects/:p/deletion";

describe("deleting a project", () => {
  it("shows what goes and what stays, and asks for the typed name", async () => {
    const server = api(person("workspace_owner"));
    server.on(PROJECT_DELETION, () => {
      server.on("GET /api/v1/workspaces/:w/deletions", { body: { items: [deletion()] } });
      return { status: 202, body: deletion() };
    });
    renderApp(PROJECT_PAGE, server);

    fireEvent.click(await screen.findByRole("button", { name: /Delete this project/ }));
    const dialog = await screen.findByRole("dialog", { name: /Delete the project/ });
    const goes = await within(dialog).findByRole("list", { name: "What will be deleted" });
    expect(
      within(goes)
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual([
      "1 project",
      "2 hypotheses and experiment proposals",
      "3 saved answers",
      "1 export",
      "14 supporting records",
    ]);
    expect(dialog.textContent).toContain("the 4 papers of this project");
    expect(dialog.textContent).toContain("You have 7 days to change your mind");

    const confirm = within(dialog).getByRole("button", { name: "Delete this project" });
    const name = within(dialog).getByRole("textbox", { name: /Type the name of the project/ });
    expect(confirm).toHaveProperty("disabled", true);
    fireEvent.change(name, { target: { value: project().name.slice(0, -1) } });
    expect(confirm).toHaveProperty("disabled", true);
    fireEvent.submit(name.closest("form")!);
    expect(server.callsTo(PROJECT_DELETION)).toHaveLength(0);

    fireEvent.change(name, { target: { value: project().name } });
    fireEvent.click(confirm);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const [call] = server.callsTo(PROJECT_DELETION);
    expect(await call!.request.json()).toEqual({ confirm_name: project().name });

    // The page now says when it happens and offers to stop it, and not to delete it again.
    expect(await screen.findByText(/This project will be deleted/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel the deletion" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Delete this project/ })).toBeNull();
  });

  it("says why the server refused and keeps what was typed", async () => {
    const server = api(person("workspace_owner"), {
      [PROJECT_DELETION]: {
        status: 422,
        body: {
          type: "about:blank",
          title: "Invalid input",
          status: 422,
          detail: "type the name exactly as it is shown to confirm the deletion",
          code: "invalid_input",
        },
      },
    });
    renderApp(PROJECT_PAGE, server);
    fireEvent.click(await screen.findByRole("button", { name: /Delete this project/ }));
    const name = await screen.findByRole("textbox", { name: /Type the name of the project/ });
    fireEvent.change(name, { target: { value: project().name } });
    fireEvent.click(screen.getByRole("button", { name: "Delete this project" }));

    const refusal = await screen.findByRole("alert");
    expect(refusal.textContent).toContain("type the name exactly as it is shown");
    expect(name).toHaveProperty("value", project().name);
  });

  it("can be called off from every page of the project while it waits", async () => {
    const server = api(person("workspace_owner"), {
      "GET /api/v1/workspaces/:w/deletions": { body: { items: [deletion()] } },
    });
    const cancel = "POST /api/v1/workspaces/:w/deletions/:d/cancel";
    server.on(cancel, () => {
      const cancelled = deletion({ state: "cancelled", cancelled_at: CREATED, can_cancel: false });
      server.on("GET /api/v1/workspaces/:w/deletions", { body: { items: [cancelled] } });
      return { body: cancelled };
    });
    renderApp(`/w/${W}/projects/${P}`, server);

    const notice = (await screen.findByText(/This project will be deleted/)).closest(
      '[role="status"]',
    ) as HTMLElement;
    expect(notice.textContent).toContain(
      "you can read and export it, but nothing new can be added",
    );
    fireEvent.click(within(notice).getByRole("button", { name: "Cancel the deletion" }));
    await waitFor(() => expect(screen.queryByText(/This project will be deleted/)).toBeNull());
    expect(server.callsTo(cancel)[0]!.params).toEqual({ w: W, d: id(70) });
  });

  it("is announced to people who cannot stop it, without a button", async () => {
    const server = api(person("viewer"), {
      "GET /api/v1/workspaces/:w/deletions": {
        body: { items: [deletion({ can_cancel: false })] },
      },
    });
    renderApp(`/w/${W}/projects/${P}`, server);
    expect(await screen.findByText(/An administrator can still cancel this/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel the deletion" })).toBeNull();
  });

  it("says that it goes on by itself when a store does not answer", async () => {
    const running = deletion({ state: "running", step: "files", can_cancel: false });
    const server = api(person("workspace_owner"), {
      "GET /api/v1/workspaces/:w/deletions": { body: { items: [running] } },
    });
    const { queryClient } = renderApp(PROJECT_PAGE, server);
    expect(await screen.findByText(/Deleting the stored files/)).toBeTruthy();

    server.on("GET /api/v1/workspaces/:w/deletions", {
      body: { items: [{ ...running, retrying: true }] },
    });
    await queryClient.invalidateQueries({ queryKey: ["w", W, "deletions"] });
    expect(await screen.findByText(/tried again automatically/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel the deletion" })).toBeNull();
  });
});

describe("who sees export and deletion", () => {
  it("offers a workspace owner their projects, not the workspace", async () => {
    const server = api(person("workspace_owner"));
    renderApp(WORKSPACE_PAGE, server);
    expect(await screen.findByText("You cannot export or delete this")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Delete this/ })).toBeNull();
    cleanup();

    renderApp(`/w/${W}/projects/${P}`, api(person("workspace_owner")));
    const sections = await screen.findByRole("navigation", { name: "Project" });
    expect(await within(sections).findByRole("link", { name: "Data" })).toBeTruthy();
  });

  it("offers a viewer neither, also at the address of the page", async () => {
    renderApp(PROJECT_PAGE, api(person("viewer")));
    expect(await screen.findByText("You cannot export or delete this")).toBeTruthy();
    const sections = screen.getByRole("navigation", { name: "Project" });
    expect(within(sections).queryByRole("link", { name: "Data" })).toBeNull();
  });
});

describe("deleting a workspace", () => {
  it("lets an administrator delete it with everything in it, at once when there is no grace", async () => {
    const server = api(person("org_admin"), {
      "GET /api/v1/workspaces/:w/deletion-preview": {
        body: preview({
          kind: "workspace",
          project_id: null,
          name: workspace().name,
          removed: { projects: 2, papers: 28, files: 28 },
          kept: {},
          grace_seconds: 0,
        }),
      },
      "POST /api/v1/workspaces/:w/deletion": {
        status: 202,
        body: deletion({ kind: "workspace", project_id: null }),
      },
    });
    renderApp(WORKSPACE_PAGE, server);
    fireEvent.click(await screen.findByRole("button", { name: /Delete this workspace/ }));
    const dialog = await screen.findByRole("dialog", { name: /Delete the workspace/ });
    expect(await within(dialog).findByText("28 original files")).toBeTruthy();
    expect(dialog.textContent).toContain("The deletion starts within minutes");
    fireEvent.change(within(dialog).getByRole("textbox"), { target: { value: workspace().name } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete this workspace" }));
    await waitFor(() =>
      expect(server.callsTo("POST /api/v1/workspaces/:w/deletion")).toHaveLength(1),
    );
  });

  it("is announced in the workspace, and its projects cannot be deleted separately", async () => {
    const going = deletion({ kind: "workspace", project_id: null, name: workspace().name });
    renderApp(
      PROJECT_PAGE,
      api(person("org_admin"), {
        "GET /api/v1/workspaces/:w/deletions": { body: { items: [going] } },
      }),
    );
    expect(await screen.findByText(/This workspace will be deleted/)).toBeTruthy();
    expect(await screen.findByText(/The whole workspace is about to be deleted/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Delete this project/ })).toBeNull();
  });

  it("is reported on the start page when the workspace is gone", async () => {
    const gone = deletion({
      kind: "workspace",
      project_id: null,
      name: null,
      state: "completed",
      finished_at: CREATED,
      records_removed: 1234,
      files_removed: 28,
      can_cancel: false,
    });
    renderApp(
      "/",
      api(person("org_admin"), { "GET /api/v1/deletions": { body: { items: [gone] } } }),
    );
    const section = await screen.findByRole("region", { name: "Deleted workspaces" });
    expect(section.textContent).toMatch(/1.?234 records and 28 files removed/);
  });
});

describe("exports", () => {
  it("prepares one in the background and offers it when it is ready", async () => {
    const waiting = exported({ state: "requested", counts: {}, size_bytes: null, sha256: null });
    const server = api(person("workspace_owner"));
    server.on("POST /api/v1/workspaces/:w/projects/:p/exports", () => {
      server.on("GET /api/v1/workspaces/:w/exports", { body: { items: [waiting] } });
      return { status: 202, body: waiting };
    });
    const { queryClient } = renderApp(PROJECT_PAGE, server);
    expect(await screen.findByText("No exports yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Export this project" }));

    expect(await screen.findByText("Waiting to start")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Export in progress" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.queryByRole("button", { name: /Download/ })).toBeNull();

    server.on("GET /api/v1/workspaces/:w/exports", { body: { items: [exported()] } });
    await queryClient.invalidateQueries({ queryKey: ["w", W, "exports"] });
    const list = await screen.findByRole("list", { name: "Exports" });
    expect(await within(list).findByText("24 records · 4 original files")).toBeTruthy();
    expect(within(list).getByRole("button", { name: /Download/ }).textContent).toContain("12.4 MB");
  });

  it("says so when originals were missing, when it failed and when it expired", async () => {
    const items = [
      exported({ id: id(80), missing_files: 2 }),
      exported({ id: id(81), state: "failed", error: "UnavailableError", expires_at: null }),
      exported({ id: id(82), state: "expired" }),
    ];
    renderApp(
      PROJECT_PAGE,
      api(person("workspace_owner"), {
        "GET /api/v1/workspaces/:w/exports": { body: { items } },
      }),
    );
    expect(await screen.findByText(/2 files missing or damaged/)).toBeTruthy();
    expect(screen.getByText(/It could not be prepared/)).toBeTruthy();
    expect(screen.getByText(/Its file was deleted/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /Download/ })).toHaveLength(1);
  });

  const CONTENT = "GET /api/v1/workspaces/:w/exports/:e/content";
  const archive = () =>
    new Response("PK archive", { headers: { "content-type": "application/zip" } });

  it("downloads with the session of the person, under a name that tells exports apart", async () => {
    const server = api(person("workspace_owner"), {
      "GET /api/v1/workspaces/:w/exports": { body: { items: [exported()] } },
      [CONTENT]: archive,
    });
    renderApp(PROJECT_PAGE, server);
    fireEvent.click(await screen.findByRole("button", { name: /Download the export/ }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]!.name).toBe("research-export-2026-12-24-abcd1234.zip");
    expect(saved[0]!.blob.size).toBe("PK archive".length);
    expect(server.callsTo(CONTENT)[0]!.request.headers.get("x-dev-subject")).toBe("alice");
  });

  it("writes straight to the chosen file where the browser can", async () => {
    const written: Uint8Array[] = [];
    const pick = vi.fn(() =>
      Promise.resolve({
        createWritable: () =>
          Promise.resolve(
            new WritableStream<Uint8Array>({ write: (chunk) => void written.push(chunk) }),
          ),
      }),
    );
    Object.assign(window, { showSaveFilePicker: pick });
    const server = api(person("workspace_owner"), {
      "GET /api/v1/workspaces/:w/exports": { body: { items: [exported()] } },
      [CONTENT]: archive,
    });
    renderApp(PROJECT_PAGE, server);
    fireEvent.click(await screen.findByRole("button", { name: /Download the export/ }));
    expect(await screen.findByText("Export downloaded")).toBeTruthy();
    expect(written.map((part) => new TextDecoder().decode(part)).join("")).toBe("PK archive");
    expect(saved).toHaveLength(0);
  });

  it("downloads nothing when the person closes the save dialog", async () => {
    const closed = () => Promise.reject(new DOMException("closed", "AbortError"));
    Object.assign(window, { showSaveFilePicker: closed });
    const server = api(person("workspace_owner"), {
      "GET /api/v1/workspaces/:w/exports": { body: { items: [exported()] } },
      [CONTENT]: archive,
    });
    renderApp(PROJECT_PAGE, server);
    const button = await screen.findByRole("button", { name: /Download the export/ });
    fireEvent.click(button);
    await waitFor(() => expect(button).toHaveProperty("disabled", false));
    expect(server.callsTo(CONTENT)).toHaveLength(0);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says why when the file is gone by now", async () => {
    const server = api(person("workspace_owner"), {
      "GET /api/v1/workspaces/:w/exports": { body: { items: [exported()] } },
      [CONTENT]: {
        status: 404,
        body: {
          type: "about:blank",
          title: "Not found",
          status: 404,
          detail: "the file of export was not found",
          code: "not_found",
        },
      },
    });
    renderApp(PROJECT_PAGE, server);
    fireEvent.click(await screen.findByRole("button", { name: /Download the export/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("was not found");
    expect(saved).toHaveLength(0);
  });

  it("downloads in the desktop app like other exports, without a save dialog of the browser", async () => {
    const pick = vi.fn();
    Object.assign(window, { showSaveFilePicker: pick });
    const server = api(person("workspace_owner"), {
      "GET /api/v1/workspaces/:w/exports": { body: { items: [exported()] } },
      [CONTENT]: archive,
    });
    const bridge = fakeBridge();
    renderRoot({
      api: server,
      bridge,
      url: PROJECT_PAGE,
      store: memoryStore({ [devSubjectKey(DESKTOP_ORIGIN)]: "alice" }),
    });
    fireEvent.click(await screen.findByRole("button", { name: /Download the export/ }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(pick).not.toHaveBeenCalled();
    expect(currentLocation()).toBe(PROJECT_PAGE);
  });
});
