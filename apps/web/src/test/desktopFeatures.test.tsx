import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { lastRouteKey } from "../desktop/services";
import { devSubjectKey, memoryStore } from "../session";
import { fakeApi, type FakeApi } from "./fakeApi";
import { DESKTOP_ORIGIN, fakeBridge, picked, refused, type FakeBridge } from "./fakeBridge";
import { id, job, me, paper, version, W, workspace } from "./fixtures";
import { currentLocation } from "./render";
import { renderRoot, serverMeta } from "./renderRoot";

// The desktop app's native features as the web app uses them (desktop.md §2–3), with the
// development sign-in so the session is simple.

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

beforeAll(() => {
  // The command palette (cmdk) and dialogs measure elements; jsdom does not.
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  Element.prototype.scrollIntoView ??= () => {};
});

function libraryApi(routes: Parameters<typeof fakeApi>[0] = {}): FakeApi {
  return fakeApi({
    "GET /api/v1/meta": { body: serverMeta() },
    "GET /api/v1/me": { body: me() },
    "GET /api/v1/workspaces": { body: { items: [workspace()] } },
    "GET /api/v1/workspaces/:w": { body: workspace() },
    "GET /api/v1/workspaces/:w/papers": { body: { items: [] } },
    "GET /api/v1/workspaces/:w/overview": {
      body: {
        papers: 0,
        paper_versions: 0,
        projects: 0,
        entities: 0,
        ingestion: {},
        claims: {},
        results: {},
        relationships: {},
        conflicts: {},
        hypotheses: {},
      },
    },
    "GET /api/v1/workspaces/:w/projects": { body: { items: [] } },
    "GET /api/v1/workspaces/:w/ingestion-jobs": { body: { items: [] } },
    "POST /api/v1/workspaces/:w/uploads": {
      status: 201,
      body: { paper_id: paper().id, version: version(), job: job(), created: true },
    },
    "GET /api/v1/workspaces/:w/ingestion-jobs/:job": { body: job({ state: "PARSING" }) },
    ...routes,
  });
}

const SUBJECT = devSubjectKey(DESKTOP_ORIGIN);

function signedIn() {
  return memoryStore({ [SUBJECT]: "alice" });
}

/** The files handed to FormData for upload, by name, with their text. */
function captureUploads() {
  const sent: { name: string; type: string; file: File }[] = [];
  const append = FormData.prototype.append;
  vi.spyOn(FormData.prototype, "append").mockImplementation(function (
    this: FormData,
    ...args: Parameters<FormData["append"]>
  ) {
    const [, value] = args;
    if (value instanceof File) sent.push({ name: value.name, type: value.type, file: value });
    return (append as (...values: unknown[]) => void).apply(this, args);
  });
  return sent;
}

async function waitForListeners(bridge: FakeBridge) {
  await waitFor(() => expect(bridge.listening("menu://action")).toBeGreaterThan(1));
}

describe("importing papers in the desktop app", () => {
  it("uses the native file chooser and the same upload as the browser", async () => {
    const sent = captureUploads();
    const bridge = fakeBridge();
    bridge.answer("importPickPdfs", async () => [picked("worldsim.pdf", "t-1", 13)]);
    const api = libraryApi();
    renderRoot({ api, bridge, url: `/w/${W}/library`, store: signedIn() });

    // No HTML file input: the native chooser opens instead.
    expect(await screen.findByRole("button", { name: "Choose files" })).toBeTruthy();
    expect(screen.queryByLabelText("Choose files")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Choose files" }));

    const uploads = await screen.findByRole("list", { name: "Uploads in this session" });
    expect(await within(uploads).findByText("worldsim.pdf")).toBeTruthy();
    expect(bridge.callsTo("importRead")).toEqual([["t-1"]]);
    await waitFor(() => expect(api.callsTo("POST /api/v1/workspaces/:w/uploads")).toHaveLength(1));
    expect(sent.map(({ name, type }) => ({ name, type }))).toEqual([
      { name: "worldsim.pdf", type: "application/pdf" },
    ]);
    expect(await sent[0]!.file.text()).toBe("%PDF-1.7 test");
  });

  it("shows why a chosen file could not be read", async () => {
    const bridge = fakeBridge();
    bridge.answer("importPickPdfs", async () => [picked("notes.pdf")]);
    bridge.answer("importRead", async () => {
      throw refused("not_a_pdf", "notes.pdf is not a PDF: it starts with plain text.");
    });
    renderRoot({ api: libraryApi(), bridge, url: `/w/${W}/library`, store: signedIn() });

    fireEvent.click(await screen.findByRole("button", { name: "Choose files" }));

    expect(
      await screen.findByText("notes.pdf is not a PDF: it starts with plain text."),
    ).toBeTruthy();
  });

  it("gives back the handle of an empty file instead of sending it", async () => {
    const bridge = fakeBridge();
    bridge.answer("importPickPdfs", async () => [
      picked("empty.pdf", "t-0", 0),
      picked("paper.pdf", "t-1", 13),
    ]);
    const api = libraryApi();
    renderRoot({ api, bridge, url: `/w/${W}/library`, store: signedIn() });

    fireEvent.click(await screen.findByRole("button", { name: "Choose files" }));

    await waitFor(() => expect(api.callsTo("POST /api/v1/workspaces/:w/uploads")).toHaveLength(1));
    expect(bridge.callsTo("importDiscard")).toEqual([[["t-0"]]]);
    expect(bridge.callsTo("importRead")).toEqual([["t-1"]]);
  });

  it("imports from the File menu into the open workspace", async () => {
    const bridge = fakeBridge();
    bridge.answer("importPickPdfs", async () => [picked("a.pdf")]);
    const api = libraryApi();
    renderRoot({ api, bridge, url: `/w/${W}/overview`, store: signedIn() });
    await screen.findByRole("heading", { name: "Overview" });
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "import"));

    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/library`));
    await waitFor(() => expect(api.callsTo("POST /api/v1/workspaces/:w/uploads")).toHaveLength(1));
  });

  it("asks which workspace to import into when none is open", async () => {
    const bridge = fakeBridge();
    bridge.answer("importPickPdfs", async () => [picked("a.pdf")]);
    const api = libraryApi();
    renderRoot({ api, bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "import"));
    const dialog = await screen.findByRole("dialog", { name: "Import into which workspace?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "World models" }));

    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/library`));
    await waitFor(() => expect(api.callsTo("POST /api/v1/workspaces/:w/uploads")).toHaveLength(1));
  });

  it("adds a second drop to the files waiting for a workspace", async () => {
    const bridge = fakeBridge();
    const api = libraryApi();
    renderRoot({ api, bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() =>
      bridge.emit("import://dropped", { accepted: [picked("a.pdf", "t-1")], rejected: [] }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Import into which workspace?" });
    act(() =>
      bridge.emit("import://dropped", { accepted: [picked("b.pdf", "t-2")], rejected: [] }),
    );
    act(() => bridge.emit("menu://action", "import"));
    fireEvent.click(await within(dialog).findByRole("button", { name: "World models" }));

    await waitFor(() => expect(api.callsTo("POST /api/v1/workspaces/:w/uploads")).toHaveLength(2));
    expect(bridge.callsTo("importRead")).toEqual([["t-1"], ["t-2"]]);
    expect(bridge.callsTo("importDiscard")).toEqual([]);
    expect(bridge.callsTo("importPickPdfs")).toEqual([]);
  });

  it("gives back dropped files when the person signs out while choosing a workspace", async () => {
    const bridge = fakeBridge();
    renderRoot({ api: libraryApi(), bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() =>
      bridge.emit("import://dropped", { accepted: [picked("a.pdf", "t-1")], rejected: [] }),
    );
    await screen.findByRole("dialog", { name: "Import into which workspace?" });
    act(() => bridge.emit("menu://action", "sign_out"));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Import into which workspace?" })).toBeNull();
    await waitFor(() => expect(bridge.callsTo("importDiscard")).toEqual([[["t-1"]]]));
  });

  it("gives back files picked after the person signed out", async () => {
    const bridge = fakeBridge();
    let choose: (files: ReturnType<typeof picked>[]) => void = () => undefined;
    bridge.answer(
      "importPickPdfs",
      () =>
        new Promise((resolve) => {
          choose = resolve;
        }),
    );
    const api = libraryApi();
    renderRoot({ api, bridge, url: `/w/${W}/overview`, store: signedIn() });
    await screen.findByRole("heading", { name: "Overview" });
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "import"));
    await waitFor(() => expect(bridge.callsTo("importPickPdfs")).toHaveLength(1));
    act(() => bridge.emit("menu://action", "sign_out"));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    act(() => choose([picked("late.pdf", "t-late")]));

    await waitFor(() => expect(bridge.callsTo("importDiscard")).toEqual([[["t-late"]]]));
    expect(bridge.callsTo("importRead")).toEqual([]);
    expect(api.callsTo("POST /api/v1/workspaces/:w/uploads")).toHaveLength(0);
  });

  it("gives back files dropped before the app is connected", async () => {
    const bridge = fakeBridge({ server: null });
    renderRoot({ api: libraryApi(), bridge });
    await screen.findByRole("heading", { name: "Connect to a server" });
    await waitFor(() => expect(bridge.listening("import://dropped")).toBeGreaterThan(0));

    act(() =>
      bridge.emit("import://dropped", { accepted: [picked("a.pdf", "t-1")], rejected: [] }),
    );

    expect(
      await screen.findByText(
        "Papers can be imported once the app is connected and you are signed in",
      ),
    ).toBeTruthy();
    expect(bridge.callsTo("importDiscard")).toEqual([[["t-1"]]]);
  });

  it("imports files dropped on the window and lists the ones it refused", async () => {
    const bridge = fakeBridge();
    const api = libraryApi();
    renderRoot({ api, bridge, url: `/w/${W}/library`, store: signedIn() });
    await screen.findByRole("heading", { name: "Library" });
    await waitForListeners(bridge);

    act(() => bridge.emit("import://hover", { active: true }));
    expect(await screen.findByText("Drop PDFs to add them to World models")).toBeTruthy();
    act(() =>
      bridge.emit("import://dropped", {
        accepted: [picked("dropped.pdf", "t-9")],
        rejected: [{ name: "notes.docx", reason: "not_a_pdf" }],
      }),
    );

    expect(await screen.findByText("1 file was not imported")).toBeTruthy();
    expect(screen.getByText("notes.docx: not a PDF")).toBeTruthy();
    expect(screen.queryByText("Drop PDFs to add them to World models")).toBeNull();
    await waitFor(() => expect(bridge.callsTo("importRead")).toEqual([["t-9"]]));
    await waitFor(() => expect(api.callsTo("POST /api/v1/workspaces/:w/uploads")).toHaveLength(1));
  });

  it("refuses dropped files for a workspace the person cannot add papers to", async () => {
    const bridge = fakeBridge();
    const reader = me({
      roles: [{ ...me().roles[0]!, role: "viewer", permissions: ["read"] }],
    });
    const api = libraryApi({ "GET /api/v1/me": { body: reader } });
    renderRoot({ api, bridge, url: `/w/${W}/library`, store: signedIn() });
    await screen.findByRole("heading", { name: "Library" });
    await waitForListeners(bridge);

    act(() =>
      bridge.emit("import://dropped", { accepted: [picked("a.pdf", "t-1")], rejected: [] }),
    );

    expect(await screen.findByText("You can't add papers to World models")).toBeTruthy();
    await waitFor(() => expect(bridge.callsTo("importDiscard")).toEqual([[["t-1"]]]));
    expect(api.callsTo("POST /api/v1/workspaces/:w/uploads")).toHaveLength(0);
  });
});

describe("desktop notifications", () => {
  it("tells the person when a job they follow finishes, once, and never for a finished one", async () => {
    const bridge = fakeBridge();
    const { queryClient } = renderRoot({
      api: libraryApi(),
      bridge,
      url: `/w/${W}/overview`,
      store: signedIn(),
    });
    await screen.findByRole("heading", { name: "Overview" });

    act(() => {
      queryClient.setQueryData(["w", W, "job", id(20)], job({ state: "PARSING" }));
      queryClient.setQueryData(["w", W, "jobs", "recent"], {
        items: [job({ id: id(21), state: "COMPLETED" })],
      });
    });
    expect(bridge.callsTo("notify")).toHaveLength(0);

    act(() => {
      queryClient.setQueryData(["w", W, "job", id(20)], job({ state: "COMPLETED" }));
      queryClient.setQueryData(["w", W, "jobs", "recent"], {
        items: [job({ id: id(20), state: "COMPLETED" }), job({ id: id(21), state: "COMPLETED" })],
      });
    });

    await waitFor(() =>
      expect(bridge.callsTo("notify")).toEqual([
        ["Paper ready", "A paper was processed and is in the library."],
      ]),
    );
  });
});

describe("desktop updates", () => {
  it("offers an update the app found, and installs it with progress", async () => {
    const bridge = fakeBridge();
    renderRoot({ api: libraryApi(), bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() =>
      bridge.emit("update://available", { version: "0.3.0", notes: "Faster maps", date: null }),
    );
    const notice = await screen.findByRole("region", { name: "Update" });
    expect(within(notice).getByText("Version 0.3.0 is ready")).toBeTruthy();
    expect(within(notice).getByText("Faster maps")).toBeTruthy();
    fireEvent.click(within(notice).getByRole("button", { name: "Restart to update" }));

    await waitFor(() => expect(bridge.callsTo("updateInstall")).toHaveLength(1));
    act(() => bridge.emit("update://progress", { downloaded: 50, total: 100 }));
    expect(await within(notice).findByText(/Downloading… 50%/)).toBeTruthy();
  });

  it("says when the app is up to date", async () => {
    const bridge = fakeBridge();
    renderRoot({ api: libraryApi(), bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "check_updates"));

    expect(await screen.findByText("You're up to date")).toBeTruthy();
    expect(screen.getByText("Version 0.2.0 is the latest.")).toBeTruthy();
  });
});

describe("desktop menus", () => {
  it("shows the version, system and server under About", async () => {
    const bridge = fakeBridge();
    renderRoot({ api: libraryApi(), bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "about"));

    const dialog = await screen.findByRole("dialog", { name: "About Research Intelligence" });
    expect(within(dialog).getByText("0.2.0")).toBeTruthy();
    expect(within(dialog).getByText("Windows (x86_64)")).toBeTruthy();
    expect(within(dialog).getByText(DESKTOP_ORIGIN)).toBeTruthy();
  });

  it("copies the diagnostics to the clipboard", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const bridge = fakeBridge();
    renderRoot({ api: libraryApi(), bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "copy_diagnostics"));

    expect(await screen.findByText("Diagnostics copied")).toBeTruthy();
    expect(writeText).toHaveBeenCalledWith("Research Intelligence 0.2.0\nserver: http://api.test");
  });

  it("asks before switching servers", async () => {
    const bridge = fakeBridge();
    renderRoot({ api: libraryApi(), bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "switch_server"));
    const dialog = await screen.findByRole("dialog", { name: "Connect to another server?" });
    expect(bridge.callsTo("serverClear")).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Switch server" }));

    await waitFor(() => expect(bridge.callsTo("serverClear")).toHaveLength(1));
  });

  it("signs out from the menu", async () => {
    const bridge = fakeBridge();
    const store = signedIn();
    renderRoot({ api: libraryApi(), bridge, url: "/", store });
    await screen.findByRole("heading", { name: "Workspaces" });
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "sign_out"));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(store.get(SUBJECT)).toBeNull();
  });

  it("does not sign in as a development subject kept for another server", async () => {
    const store = memoryStore({
      "ri.devSubject": "alice",
      [devSubjectKey("http://old.test")]: "bob",
    });
    renderRoot({ api: libraryApi(), bridge: fakeBridge(), url: "/", store });

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("User subject"), { target: { value: "carol" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(store.get(SUBJECT)).toBe("carol");
    expect(store.get(devSubjectKey("http://old.test"))).toBe("bob");
  });
});

describe("desktop recovery", () => {
  it("says once that the app closed unexpectedly, from either signal", async () => {
    const bridge = fakeBridge({ recovered: { crashed: true } });
    renderRoot({ api: libraryApi(), bridge, url: "/", store: signedIn() });

    const notice = await screen.findByRole("region", { name: "Unexpected exit" });
    expect(within(notice).getByText("The app closed unexpectedly last time")).toBeTruthy();
    fireEvent.click(within(notice).getByRole("button", { name: "Dismiss" }));
    act(() => bridge.emit("app://recovered", { crashed: true }));

    expect(screen.queryByRole("region", { name: "Unexpected exit" })).toBeNull();
  });

  it("reopens the page last shown for this server, not another server's", async () => {
    const store = signedIn();
    store.set(lastRouteKey("http://other.test"), `/w/${W}/review`);
    store.set(lastRouteKey(DESKTOP_ORIGIN), `/w/${W}/library`);
    renderRoot({ api: libraryApi(), bridge: fakeBridge(), url: "/", store });

    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/library`));
    expect(await screen.findByRole("heading", { name: "Library" })).toBeTruthy();
    expect(store.get(lastRouteKey("http://other.test"))).toBe(`/w/${W}/review`);
  });

  it("does not reopen a page that cannot be restored", async () => {
    const store = signedIn();
    store.set(lastRouteKey(DESKTOP_ORIGIN), "/sign-in?next=%2Fw%2F1");
    renderRoot({ api: libraryApi(), bridge: fakeBridge(), url: "/", store });

    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(currentLocation()).toBe("/");
  });

  it("remembers the pages visited, but not the sign-in page", async () => {
    const store = signedIn();
    const bridge = fakeBridge();
    renderRoot({ api: libraryApi(), bridge, url: `/w/${W}/overview`, store });
    await waitFor(() => expect(store.get(lastRouteKey(DESKTOP_ORIGIN))).toBe(`/w/${W}/overview`));
    await waitForListeners(bridge);

    act(() => bridge.emit("menu://action", "sign_out"));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(currentLocation()).toMatch(/^\/sign-in/);
    expect(store.get(lastRouteKey(DESKTOP_ORIGIN))).toBe(`/w/${W}/overview`);
  });

  it("writes uncaught errors to the app log without tokens", async () => {
    const bridge = fakeBridge();
    renderRoot({ api: libraryApi(), bridge, url: "/", store: signedIn() });
    await screen.findByRole("heading", { name: "Workspaces" });

    act(() => {
      window.dispatchEvent(
        new ErrorEvent("error", {
          error: new Error("request failed with Bearer abc.def.ghi for alice@lab.example"),
        }),
      );
    });

    await waitFor(() =>
      expect(bridge.callsTo("logEvent")).toEqual([
        ["error", "Error: request failed with Bearer [redacted] for [email]"],
      ]),
    );
  });
});
