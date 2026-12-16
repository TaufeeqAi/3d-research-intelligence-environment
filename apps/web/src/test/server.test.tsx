import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fakeApi, json } from "./fakeApi";
import { fakeBridge, refused } from "./fakeBridge";
import { me } from "./fixtures";
import { renderRoot, serverMeta } from "./renderRoot";

afterEach(cleanup);

// The server check before anything else (docs/architecture/desktop.md §1, ADR-029).

describe("connecting the desktop app to a server", () => {
  it("asks for an address when none is set, and hands it to the app to store", async () => {
    const bridge = fakeBridge({ server: null });
    renderRoot({ api: fakeApi(), bridge });

    expect(await screen.findByRole("heading", { name: "Connect to a server" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Server address"), {
      target: { value: "  research.example.org  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));

    // Rust adds the scheme and restarts the app; the page waits for that.
    expect(await screen.findByRole("button", { name: "Connecting…" })).toBeTruthy();
    expect(bridge.callsTo("serverSet")).toEqual([["research.example.org"]]);
  });

  it.each([
    ["invalid_address", /That is not a server address/],
    ["insecure_address", /Plain http:\/\/ is allowed only for a server on this computer/],
  ])("explains a refused address (%s)", async (code, message) => {
    const bridge = fakeBridge({ server: null });
    bridge.answer("serverSet", async () => {
      throw refused(code);
    });
    renderRoot({ api: fakeApi(), bridge });

    fireEvent.change(await screen.findByLabelText("Server address"), {
      target: { value: "http://lab.example" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));

    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.getByLabelText("Server address").getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByRole("button", { name: "Connect" })).toBeTruthy();
  });

  it("says when the server cannot be reached, retries, and can change the server", async () => {
    let up = false;
    const api = fakeApi({
      "GET /api/v1/meta": () =>
        up ? json(serverMeta()) : Promise.reject(new TypeError("offline")),
      "GET /api/v1/me": { body: me() },
    });
    const bridge = fakeBridge();
    renderRoot({ api, bridge, url: "/sign-in" });

    expect(await screen.findByRole("heading", { name: "Can't reach the server" })).toBeTruthy();
    expect(screen.getByText(/No answer from http:\/\/api.test/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Change server" }));
    expect((screen.getByLabelText("Server address") as HTMLInputElement).value).toBe(
      "http://api.test",
    );
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    up = true;
    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  });

  it("refuses a server whose API version this app does not speak", async () => {
    const api = fakeApi({ "GET /api/v1/meta": { body: serverMeta({ api_version: "2" }) } });
    renderRoot({ api, bridge: fakeBridge() });

    expect(
      await screen.findByRole("heading", {
        name: "This server needs a different version of the app",
      }),
    ).toBeTruthy();
    expect(screen.getByText(/uses API version 2; this app works with version 1/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check for updates" })).toBeTruthy();
  });

  it("asks for an update when the server needs a newer app, and installs it", async () => {
    const api = fakeApi({
      "GET /api/v1/meta": { body: serverMeta({ min_desktop_version: "0.3.0" }) },
    });
    const bridge = fakeBridge({ version: "0.2.0" });
    bridge.answer("updateCheck", async () => ({ version: "0.3.1", notes: null, date: null }));
    renderRoot({ api, bridge });

    expect(await screen.findByRole("heading", { name: "Update the app to connect" })).toBeTruthy();
    expect(screen.getByText(/needs version 0.3.0 or newer of the desktop app/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    fireEvent.click(await screen.findByRole("button", { name: "Install version 0.3.1" }));

    await waitFor(() => expect(bridge.callsTo("updateInstall")).toHaveLength(1));
    bridge.emit("update://progress", { downloaded: 25, total: 100 });
    expect((await screen.findAllByText(/Downloading… 25%/)).length).toBeGreaterThan(0);
  });

  it("says when no newer app version exists yet", async () => {
    const api = fakeApi({
      "GET /api/v1/meta": { body: serverMeta({ min_desktop_version: "1.0.0" }) },
    });
    renderRoot({ api, bridge: fakeBridge({ version: "0.2.0" }) });

    fireEvent.click(await screen.findByRole("button", { name: "Check for updates" }));

    expect(await screen.findByText("No newer version yet")).toBeTruthy();
  });

  it("treats an address that is not a research server as unreachable", async () => {
    const api = fakeApi({ "GET /api/v1/meta": { body: { hello: "world" } } });
    renderRoot({ api, bridge: fakeBridge() });

    expect(
      await screen.findByText(/answered, but not as a Research Intelligence server/),
    ).toBeTruthy();
  });
});

describe("the server check in the browser", () => {
  it("reads the sign-in method from the page's own API", async () => {
    const api = fakeApi({ "GET /api/v1/meta": { body: serverMeta() } });
    renderRoot({ api, url: "/sign-in" });

    expect(await screen.findByLabelText("User subject")).toBeTruthy();
    // StrictMode starts the check twice in development; both ask the page's own API.
    const asked = api.callsTo("GET /api/v1/meta");
    expect(asked.length).toBeGreaterThan(0);
    for (const call of asked) expect(call.url.origin).toBe("http://api.test");
  });

  it("offers a reload when the server speaks another API version", async () => {
    const api = fakeApi({ "GET /api/v1/meta": { body: serverMeta({ api_version: "3" }) } });
    renderRoot({ api });

    expect(await screen.findByRole("button", { name: "Reload" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Change server" })).toBeNull();
  });
});
