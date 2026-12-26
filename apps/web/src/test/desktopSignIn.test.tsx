import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { fakeApi, json, type FakeApi } from "./fakeApi";
import { fakeBridge, refused } from "./fakeBridge";
import { me, workspace } from "./fixtures";
import { currentLocation } from "./render";
import { fakeJwt, OIDC, renderRoot, serverMeta } from "./renderRoot";

afterEach(cleanup);

// OIDC sign-in in the desktop app: Rust signs in through the system browser and keeps the
// refresh token; the webview asks for an access token per request (ADR-029).

const UNAUTHORIZED = {
  type: "about:blank",
  title: "Not authenticated",
  status: 401,
  detail: "this identity is not registered or is not active",
  code: "unauthenticated",
};

// What the API answers when the session was ended on the server.
const SESSION_ENDED = {
  type: "about:blank",
  title: "Session ended",
  status: 401,
  detail: "this session was ended; sign in again",
  code: "session_ended",
};

// What the API answers while it cannot load the provider's signing keys.
const KEYS_UNAVAILABLE = {
  type: "about:blank",
  title: "Dependency unavailable",
  status: 503,
  detail: "the identity provider's signing keys could not be loaded",
  code: "unavailable",
};

function oidcApi(routes: Parameters<typeof fakeApi>[0] = {}): FakeApi {
  return fakeApi({
    "GET /api/v1/meta": { body: serverMeta({ sign_in: OIDC }) },
    "GET /api/v1/me": { body: me() },
    "GET /api/v1/workspaces": { body: { items: [workspace()] } },
    ...routes,
  });
}

describe("desktop sign-in", () => {
  it("signs in through the system browser and sends the token as a bearer token", async () => {
    const token = fakeJwt();
    const api = oidcApi();
    const bridge = fakeBridge();
    let signedIn = false;
    bridge.answer("authSignIn", async () => {
      signedIn = true;
      return { expires_at: "2026-12-15T12:00:00Z", persisted: true };
    });
    bridge.answer("authAccessToken", async () => (signedIn ? token : null));
    renderRoot({ api, bridge });

    expect(await screen.findByText(/Your web browser opens for this/)).toBeTruthy();
    expect(screen.getByText(/account at login.test/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Sign in with your organization" }));

    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(currentLocation()).toBe("/");
    const sent = api.calls.filter((call) => call.url.pathname !== "/api/v1/meta");
    expect(sent.length).toBeGreaterThan(0);
    for (const call of sent) {
      expect(call.request.headers.get("authorization")).toBe(`Bearer ${token}`);
      expect(call.request.headers.get("x-dev-subject")).toBeNull();
    }
  });

  it("restores a kept session at start without asking again", async () => {
    const bridge = fakeBridge();
    bridge.answer("authAccessToken", async () => fakeJwt());
    renderRoot({ api: oidcApi(), bridge });

    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(bridge.callsTo("authSignIn")).toHaveLength(0);
  });

  it.each([
    ["timed_out", /Nothing came back from the browser within 5 minutes/],
    ["cancelled", /Sign-in was cancelled in the browser/],
    ["server_unreachable", /The server could not be reached to start signing in/],
  ])("says why signing in did not work (%s)", async (code, message) => {
    const bridge = fakeBridge();
    bridge.answer("authSignIn", async () => {
      throw refused(code);
    });
    renderRoot({ api: oidcApi(), bridge });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your organization" }));

    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in with your organization" })).toBeTruthy();
  });

  it("shows the sentence the app wrote when signing in is refused", async () => {
    const bridge = fakeBridge();
    bridge.answer("authSignIn", async () => {
      throw refused("provider_error", "The provider does not know the client research-desktop.");
    });
    renderRoot({ api: oidcApi(), bridge });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your organization" }));

    expect(
      await screen.findByText("The provider does not know the client research-desktop."),
    ).toBeTruthy();
  });

  it("waits for the browser and can cancel the sign-in", async () => {
    const bridge = fakeBridge();
    bridge.answer("authSignIn", () => new Promise(() => undefined));
    renderRoot({ api: oidcApi(), bridge });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your organization" }));
    expect(await screen.findByText(/Waiting for you to finish signing in/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(
      await screen.findByRole("button", { name: "Sign in with your organization" }),
    ).toBeTruthy();
    // A sign-out cancels the sign-in still waiting in Rust.
    expect(bridge.callsTo("authSignOut")).toHaveLength(1);
  });

  it("ends the session in the window when the API refuses a renewed token too", async () => {
    const bridge = fakeBridge();
    let asked = 0;
    bridge.answer("authAccessToken", async () => fakeJwt({ jti: `token-${++asked}` }));
    const api = oidcApi({ "GET /api/v1/me": () => json(UNAUTHORIZED, 401) });
    renderRoot({ api, bridge, url: `/w/${workspace().id}/library` });

    expect(await screen.findByText("Your session has ended")).toBeTruthy();
    expect(currentLocation()).toMatch(/^\/sign-in\?next=/);
    // Asked once at start and once more after the refusal; never signed out of the app, which
    // would revoke the refresh token.
    expect(asked).toBe(2);
    expect(bridge.callsTo("authSignOut")).toHaveLength(0);
    const tried = api
      .callsTo("GET /api/v1/me")
      .map((call) => call.request.headers.get("authorization"));
    expect(new Set(tried).size).toBe(2);
  });

  it("asks for a new token once when the API refuses one, and goes on", async () => {
    const stale = fakeJwt({ jti: "stale" });
    const fresh = fakeJwt({ jti: "fresh" });
    const bridge = fakeBridge();
    const answers = [stale, fresh];
    bridge.answer("authAccessToken", async () => answers.shift() ?? fresh);
    const refusesStale =
      (body: unknown) =>
      ({ request }: { request: Request }) =>
        request.headers.get("authorization") === `Bearer ${stale}`
          ? json(UNAUTHORIZED, 401)
          : json(body);
    const api = oidcApi({
      "GET /api/v1/me": refusesStale(me()),
      "GET /api/v1/workspaces": refusesStale({ items: [workspace()] }),
    });
    renderRoot({ api, bridge });

    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(screen.queryByText("Your session has ended")).toBeNull();
    expect(bridge.callsTo("authAccessToken")).toHaveLength(2);
    expect(bridge.callsTo("authSignOut")).toHaveLength(0);
    const last = api.calls.at(-1)!;
    expect(last.request.headers.get("authorization")).toBe(`Bearer ${fresh}`);
  });

  it("reuses the token it holds while it is valid", async () => {
    const bridge = fakeBridge();
    bridge.answer("authAccessToken", async () => fakeJwt());
    const api = oidcApi({
      "GET /api/v1/workspaces/:w": { body: workspace() },
      "GET /api/v1/workspaces/:w/papers": { body: { items: [] } },
    });
    renderRoot({ api, bridge, url: `/w/${workspace().id}/library` });

    expect(await screen.findByRole("heading", { name: "Library" })).toBeTruthy();
    expect(api.calls.filter((call) => call.url.pathname !== "/api/v1/meta").length).toBeGreaterThan(
      2,
    );
    expect(bridge.callsTo("authAccessToken")).toHaveLength(1);
  });

  it("keeps the session when the provider goes away mid-session", async () => {
    const bridge = fakeBridge();
    let first = true;
    bridge.answer("authAccessToken", async () => {
      if (!first) throw refused("provider_unreachable");
      first = false;
      // Valid for 20 more seconds: close enough to expiry that the app asks again.
      return fakeJwt({ exp: Math.floor(Date.now() / 1000) + 20 });
    });
    const api = oidcApi();
    renderRoot({ api, bridge });

    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(bridge.callsTo("authAccessToken").length).toBeGreaterThan(1);
    expect(screen.queryByText("The sign-in provider cannot be reached")).toBeNull();
    expect(bridge.callsTo("authSignOut")).toHaveLength(0);
  });

  it("keeps the session at start when the keychain is locked, and says so", async () => {
    const bridge = fakeBridge();
    let locked = true;
    bridge.answer("authAccessToken", async () => {
      if (locked) throw refused("credential_store_unavailable");
      return fakeJwt();
    });
    const api = oidcApi();
    renderRoot({ api, bridge });

    expect(await screen.findByText("Your saved sign-in could not be opened")).toBeTruthy();
    expect(bridge.callsTo("authSignOut")).toHaveLength(0);

    locked = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
  });

  it("says when the account is not registered on this server", async () => {
    const bridge = fakeBridge();
    let signedIn = false;
    bridge.answer("authSignIn", async () => {
      signedIn = true;
      return { expires_at: "2026-12-15T12:00:00Z" };
    });
    bridge.answer("authAccessToken", async () =>
      signedIn ? fakeJwt({ email: "bob@lab.example" }) : null,
    );
    const api = oidcApi({ "GET /api/v1/me": () => json(UNAUTHORIZED, 401) });
    renderRoot({ api, bridge });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your organization" }));

    expect(await screen.findByText("This account is not registered here")).toBeTruthy();
    expect(screen.getByText(/You signed in as bob@lab.example/)).toBeTruthy();
    expect(bridge.callsTo("authSignOut")).toHaveLength(1);
  });

  it("keeps the session while the provider is away, and resumes it", async () => {
    const bridge = fakeBridge();
    let away = true;
    bridge.answer("authAccessToken", async () => {
      if (away) throw refused("provider_unreachable");
      return fakeJwt();
    });
    renderRoot({ api: oidcApi(), bridge });

    expect(await screen.findByText("The sign-in provider cannot be reached")).toBeTruthy();
    expect(bridge.callsTo("authSignOut")).toHaveLength(0);

    away = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
  });

  it("keeps the session when the API cannot check tokens for a while", async () => {
    const bridge = fakeBridge();
    let signedIn = false;
    bridge.answer("authSignIn", async () => {
      signedIn = true;
      return { expires_at: "2026-12-15T12:00:00Z", persisted: true };
    });
    bridge.answer("authAccessToken", async () => (signedIn ? fakeJwt() : null));
    let down = true;
    const api = oidcApi({
      "GET /api/v1/me": () => (down ? json(KEYS_UNAVAILABLE, 503) : json(me())),
      "GET /api/v1/workspaces": () =>
        down ? json(KEYS_UNAVAILABLE, 503) : json({ items: [workspace()] }),
    });
    renderRoot({ api, bridge });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your organization" }));

    // Only a 401 ends a session: a 503 is shown where it happened and the session stays.
    expect(await screen.findByText(KEYS_UNAVAILABLE.detail)).toBeTruthy();
    expect(currentLocation()).toBe("/");
    expect(screen.queryByText("Your session has ended")).toBeNull();
    expect(bridge.callsTo("authSignOut")).toHaveLength(0);

    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: /World models/ })).toBeTruthy();
  });

  it("tells the person when the session cannot be kept on this computer", async () => {
    const bridge = fakeBridge();
    let signedIn = false;
    bridge.answer("authSignIn", async () => {
      signedIn = true;
      return { expires_at: "2026-12-15T12:00:00Z", persisted: false };
    });
    bridge.answer("authAccessToken", async () => (signedIn ? fakeJwt() : null));
    renderRoot({ api: oidcApi(), bridge });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your organization" }));

    expect(await screen.findByText("You will need to sign in again next time")).toBeTruthy();
  });

  it("shows the account from the token in the user menu", async () => {
    const bridge = fakeBridge();
    bridge.answer("authAccessToken", async () => fakeJwt({ email: "alice@lab.example" }));
    renderRoot({ api: oidcApi(), bridge });

    fireEvent.pointerDown(
      await screen.findByRole("button", { name: "Account: Alice Researcher" }),
      { button: 0, pointerType: "mouse" },
    );
    expect(await screen.findByText("alice@lab.example")).toBeTruthy();
  });

  it("forgets a session the server has ended, and asks the provider to check again", async () => {
    const bridge = fakeBridge();
    let ended = true;
    let forgotten = false;
    bridge.answer("authAccessToken", async () => (forgotten && ended ? null : fakeJwt()));
    bridge.answer("authSignOut", async () => {
      forgotten = true;
    });
    bridge.answer("authSignIn", async () => {
      ended = false;
      return { expires_at: "2026-12-15T12:00:00Z", persisted: true };
    });
    const refuse = (body: unknown) => () => (ended ? json(SESSION_ENDED, 401) : json(body));
    const api = oidcApi({
      "GET /api/v1/me": refuse(me()),
      "GET /api/v1/workspaces": refuse({ items: [workspace()] }),
    });
    renderRoot({ api, bridge });

    expect(await screen.findByText("You were signed out")).toBeTruthy();
    // Another token of the same session would be refused too, so none was asked for; and the
    // refresh token in the credential store is of no more use.
    expect(bridge.callsTo("authAccessToken")).toHaveLength(1);
    expect(bridge.callsTo("authSignOut")).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Sign in with your organization" }));
    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(bridge.callsTo("authSignIn")).toEqual([[true]]);
  });

  it("does not make an ordinary sign-in ask for the password again", async () => {
    const bridge = fakeBridge();
    let signedIn = false;
    bridge.answer("authSignIn", async () => {
      signedIn = true;
      return { expires_at: "2026-12-15T12:00:00Z", persisted: true };
    });
    bridge.answer("authAccessToken", async () => (signedIn ? fakeJwt() : null));
    renderRoot({ api: oidcApi(), bridge });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your organization" }));
    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(bridge.callsTo("authSignIn")).toEqual([[false]]);
  });
});
