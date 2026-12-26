import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fakeApi, json, type FakeApi } from "./fakeApi";
import { me, W, workspace } from "./fixtures";
import { currentLocation } from "./render";
import { fakeJwt, OIDC, renderRoot, serverMeta } from "./renderRoot";

// OIDC sign-in in the browser (ADR-029). oidc-client-ts is replaced at its module boundary:
// these tests check what the app asks of it and what the app does with its answers.

interface FakeUser {
  profile: { sub: string; email?: string };
  access_token: string;
  refresh_token?: string;
  id_token?: string;
  expired: boolean;
  state?: unknown;
}

const oidc = vi.hoisted(() => {
  const state = {
    stored: null as FakeUser | null,
    callbackUser: null as FakeUser | null,
    /** Calls to every UserManager, oldest first (StrictMode may create two). */
    calls: [] as [string, unknown][],
    settings: [] as Record<string, unknown>[],
    /** Answers to signinSilent, one per call; the last one answers every later call. */
    silent: [] as (() => Promise<FakeUser>)[],
    loaded: new Set<(user: FakeUser) => void>(),
    expiring: new Set<() => void>(),
    metadata: {
      end_session_endpoint: "https://login.test/logout",
      revocation_endpoint: "https://login.test/revoke",
    } as Record<string, string>,
  };

  class WebStorageStateStore {
    constructor(readonly options: { store: Storage }) {}
  }

  class FakeManager {
    readonly events = {
      addUserLoaded: (callback: (user: FakeUser) => void) => {
        state.loaded.add(callback);
        return () => state.loaded.delete(callback);
      },
      addAccessTokenExpiring: (callback: () => void) => {
        state.expiring.add(callback);
        return () => state.expiring.delete(callback);
      },
    };
    readonly metadataService = { getMetadata: async () => state.metadata };

    constructor(readonly settings: Record<string, unknown>) {
      state.settings.push(settings);
    }

    async getUser() {
      return state.stored;
    }
    async removeUser() {
      state.calls.push(["removeUser", null]);
      state.stored = null;
    }
    async signinRedirect(args: unknown) {
      state.calls.push(["signinRedirect", args]);
    }
    async signinRedirectCallback(url: string) {
      state.calls.push(["signinRedirectCallback", url]);
      if (!state.callbackUser) throw new Error("No matching state found in storage");
      state.stored = state.callbackUser;
      for (const callback of state.loaded) callback(state.callbackUser);
      return state.callbackUser;
    }
    async signinSilent() {
      state.calls.push(["signinSilent", null]);
      const answer = state.silent.length > 1 ? state.silent.shift() : state.silent[0];
      if (!answer) throw Object.assign(new Error("login_required"), { error: "login_required" });
      const renewed = await answer();
      state.stored = renewed;
      for (const callback of state.loaded) callback(renewed);
      return renewed;
    }
    async revokeTokens(types: unknown) {
      state.calls.push(["revokeTokens", types]);
    }
    async signoutRedirect(args: unknown) {
      state.calls.push(["signoutRedirect", args]);
    }
  }

  return { state, FakeManager, WebStorageStateStore };
});

vi.mock("oidc-client-ts", () => ({
  UserManager: oidc.FakeManager,
  WebStorageStateStore: oidc.WebStorageStateStore,
}));

afterEach(() => {
  cleanup();
  oidc.state.stored = null;
  oidc.state.callbackUser = null;
  oidc.state.calls.length = 0;
  oidc.state.settings.length = 0;
  oidc.state.silent.length = 0;
  oidc.state.loaded.clear();
  oidc.state.expiring.clear();
});

function user(overrides: Partial<FakeUser> = {}): FakeUser {
  return {
    profile: { sub: "alice-sub", email: "alice@lab.example" },
    access_token: fakeJwt(),
    refresh_token: "refresh",
    id_token: "id-token",
    expired: false,
    ...overrides,
  };
}

function calls() {
  return oidc.state.calls;
}

function silentCalls() {
  return oidc.state.calls.filter(([name]) => name === "signinSilent").length;
}

/** An OAuth error response, as oidc-client-ts rejects with. */
function oauthError(code: string) {
  return Object.assign(new Error(code), { name: "ErrorResponse", error: code });
}

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

const OVERVIEW = {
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
};

const PROVIDER_AWAY =
  "The sign-in provider cannot be reached to renew your session. Check your connection and try again.";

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
    "GET /api/v1/workspaces/:w": { body: workspace() },
    "GET /api/v1/workspaces/:w/papers": { body: { items: [] } },
    ...routes,
  });
}

describe("browser sign-in", () => {
  it("starts the provider's sign-in with the server's settings and the page to return to", async () => {
    renderRoot({ api: oidcApi(), url: `/w/${W}/library` });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in with your organization" }));

    await waitFor(() =>
      expect(calls()).toContainEqual(["signinRedirect", { state: { next: `/w/${W}/library` } }]),
    );
    // Back from the provider's page, the button works again.
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Sign in with your organization" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    const settings = oidc.state.settings.at(-1)!;
    expect(settings).toMatchObject({
      authority: OIDC.issuer,
      client_id: "research-web",
      redirect_uri: `${window.location.origin}/auth/callback`,
      post_logout_redirect_uri: `${window.location.origin}/sign-in`,
      response_type: "code",
      scope: "openid profile email offline_access",
      extraQueryParams: { audience: "https://api.example" },
      monitorSession: false,
    });
    expect(
      (settings.userStore as InstanceType<typeof oidc.WebStorageStateStore>).options.store,
    ).toBe(window.sessionStorage);
  });

  it("finishes the sign-in on the callback page and sends bearer tokens", async () => {
    const token = fakeJwt();
    oidc.state.callbackUser = user({ access_token: token, state: { next: `/w/${W}/library` } });
    const api = oidcApi();
    renderRoot({ api, url: "/auth/callback?code=abc&state=xyz" });

    await waitFor(() => expect(currentLocation()).toBe(`/w/${W}/library`));
    expect(await screen.findByRole("heading", { name: "Library" })).toBeTruthy();
    const sent = api.calls.filter((call) => call.url.pathname !== "/api/v1/meta");
    expect(sent.length).toBeGreaterThan(1);
    for (const call of sent) {
      expect(call.request.headers.get("authorization")).toBe(`Bearer ${token}`);
    }
  });

  it("does not follow a return address that leaves the app", async () => {
    oidc.state.callbackUser = user({ state: { next: "//evil.example/steal" } });
    renderRoot({ api: oidcApi(), url: "/auth/callback?code=abc&state=xyz" });

    await waitFor(() => expect(currentLocation()).toBe("/"));
  });

  it("says when the signed-in account is not registered on this server", async () => {
    oidc.state.callbackUser = user({ profile: { sub: "bob", email: "bob@lab.example" } });
    const api = oidcApi({ "GET /api/v1/me": () => json(UNAUTHORIZED, 401) });
    renderRoot({ api, url: "/auth/callback?code=abc&state=xyz" });

    expect(await screen.findByText("This account is not registered here")).toBeTruthy();
    expect(screen.getByText(/You signed in as bob@lab.example/)).toBeTruthy();
    expect(calls()).toContainEqual(["removeUser", null]);
  });

  it("reports a callback that cannot be finished", async () => {
    renderRoot({ api: oidcApi(), url: "/auth/callback?code=abc&state=stale" });

    expect(await screen.findByText("No matching state found in storage")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Try again" })).toBeTruthy();
  });

  it("ends the session when the API refuses the token, and says so", async () => {
    oidc.state.stored = user();
    const api = oidcApi({ "GET /api/v1/me": () => json(UNAUTHORIZED, 401) });
    renderRoot({ api, url: "/" });

    expect(await screen.findByText("Your session has ended")).toBeTruthy();
    expect(calls()).toContainEqual(["removeUser", null]);
  });

  it("keeps the session when the API cannot check tokens for a while", async () => {
    oidc.state.callbackUser = user({ state: { next: "/" } });
    let down = true;
    const api = oidcApi({
      "GET /api/v1/me": () => (down ? json(KEYS_UNAVAILABLE, 503) : json(me())),
      "GET /api/v1/workspaces": () =>
        down ? json(KEYS_UNAVAILABLE, 503) : json({ items: [workspace()] }),
    });
    renderRoot({ api, url: "/auth/callback?code=abc&state=xyz" });

    // Only a 401 ends a session: a 503 is shown where it happened and the session stays.
    expect(await screen.findByText(KEYS_UNAVAILABLE.detail)).toBeTruthy();
    expect(currentLocation()).toBe("/");
    expect(screen.queryByText("Your session has ended")).toBeNull();
    expect(calls()).not.toContainEqual(["removeUser", null]);

    down = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: /World models/ })).toBeTruthy();
  });

  it("keeps a restored session when the API answers 503", async () => {
    oidc.state.stored = user();
    const api = oidcApi({
      "GET /api/v1/me": () => json(KEYS_UNAVAILABLE, 503),
      "GET /api/v1/workspaces": () => json(KEYS_UNAVAILABLE, 503),
    });
    renderRoot({ api, url: "/" });

    expect(await screen.findByText(KEYS_UNAVAILABLE.detail)).toBeTruthy();
    expect(currentLocation()).toBe("/");
    expect(screen.queryByText("Your session has ended")).toBeNull();
    expect(calls()).not.toContainEqual(["removeUser", null]);
  });

  it("renews an expired stored session once, though React starts it twice", async () => {
    const renewed = fakeJwt({ jti: "renewed" });
    oidc.state.stored = user({ expired: true });
    oidc.state.silent.push(async () => user({ access_token: renewed }));
    const api = oidcApi();
    renderRoot({ api, url: "/" });

    expect(await screen.findByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(silentCalls()).toBe(1);
    for (const call of api.calls.filter((c) => c.url.pathname !== "/api/v1/meta")) {
      expect(call.request.headers.get("authorization")).toBe(`Bearer ${renewed}`);
    }
  });

  it("shares one renewal between requests that need it at the same time", async () => {
    const stored = user();
    oidc.state.stored = stored;
    const renewal = deferred<FakeUser>();
    oidc.state.silent.push(() => renewal.promise);
    const renewed = fakeJwt({ jti: "renewed" });
    const api = oidcApi({
      "GET /api/v1/workspaces/:w/overview": { body: OVERVIEW },
      "GET /api/v1/workspaces/:w/projects": { body: { items: [] } },
      "GET /api/v1/workspaces/:w/ingestion-jobs": { body: { items: [] } },
    });
    renderRoot({ api, url: "/" });
    const link = await screen.findByRole("link", { name: /World models/ });

    // The access token expires; the next page asks for several things at once.
    stored.expired = true;
    const before = api.calls.length;
    fireEvent.click(link);
    await waitFor(() => expect(silentCalls()).toBe(1));
    renewal.resolve(user({ access_token: renewed }));

    expect(await screen.findByRole("heading", { name: "World models" })).toBeTruthy();
    const after = api.calls.slice(before);
    expect(after.length).toBeGreaterThan(2);
    for (const call of after) {
      expect(call.request.headers.get("authorization")).toBe(`Bearer ${renewed}`);
    }
    expect(silentCalls()).toBe(1);
  });

  it("keeps the session when the provider cannot be reached to renew it", async () => {
    oidc.state.stored = user({ expired: true });
    oidc.state.silent.push(async () => {
      throw new TypeError("Failed to fetch");
    });
    renderRoot({ api: oidcApi(), url: "/" });

    expect(await screen.findByText(PROVIDER_AWAY)).toBeTruthy();
    expect(currentLocation()).toBe("/");
    expect(screen.queryByText("Your session has ended")).toBeNull();
    expect(calls()).not.toContainEqual(["removeUser", null]);
  });

  it("signs out when the provider refuses the stored refresh token", async () => {
    oidc.state.stored = user({ expired: true });
    oidc.state.silent.push(async () => {
      throw oauthError("invalid_grant");
    });
    renderRoot({ api: oidcApi(), url: "/" });

    expect(
      await screen.findByRole("button", { name: "Sign in with your organization" }),
    ).toBeTruthy();
    expect(calls()).toContainEqual(["removeUser", null]);
  });

  it("renews before the token expires, and ends the session if the provider refuses", async () => {
    oidc.state.stored = user();
    oidc.state.silent.push(async () => {
      throw oauthError("invalid_grant");
    });
    renderRoot({ api: oidcApi(), url: "/" });
    await screen.findByRole("heading", { name: "Workspaces" });

    act(() => {
      for (const callback of oidc.state.expiring) callback();
    });

    expect(await screen.findByText("Your session has ended")).toBeTruthy();
    expect(silentCalls()).toBe(1);
    expect(calls()).toContainEqual(["removeUser", null]);
  });

  it("keeps the session when an early renewal cannot reach the provider", async () => {
    oidc.state.stored = user();
    oidc.state.silent.push(async () => {
      throw new TypeError("Failed to fetch");
    });
    renderRoot({ api: oidcApi(), url: "/" });
    await screen.findByRole("heading", { name: "Workspaces" });

    act(() => {
      for (const callback of oidc.state.expiring) callback();
    });

    await waitFor(() => expect(silentCalls()).toBe(1));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.getByRole("heading", { name: "Workspaces" })).toBeTruthy();
    expect(screen.queryByText("Your session has ended")).toBeNull();
    expect(calls()).not.toContainEqual(["removeUser", null]);
  });

  it("signs out at the provider too", async () => {
    oidc.state.stored = user();
    renderRoot({ api: oidcApi(), url: "/" });

    fireEvent.pointerDown(
      await screen.findByRole("button", { name: "Account: Alice Researcher" }),
      { button: 0, pointerType: "mouse" },
    );
    fireEvent.click(await screen.findByRole("menuitem", { name: "Sign out" }));

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
    await waitFor(() =>
      expect(calls()).toContainEqual(["signoutRedirect", { id_token_hint: "id-token" }]),
    );
    expect(calls()).toContainEqual(["revokeTokens", ["refresh_token"]]);
  });

  it("says when the session was ended elsewhere, and has the person prove who they are", async () => {
    oidc.state.stored = user();
    const api = oidcApi({ "GET /api/v1/me": () => json(SESSION_ENDED, 401) });
    renderRoot({ api, url: "/" });

    expect(await screen.findByText("You were signed out")).toBeTruthy();
    expect(calls()).toContainEqual(["removeUser", null]);
    // Another token of the same session would be refused too.
    expect(silentCalls()).toBe(0);

    // The provider may still know the browser: it is told to ask for the password again.
    fireEvent.click(screen.getByRole("button", { name: "Sign in with your organization" }));
    await waitFor(() =>
      expect(calls()).toContainEqual(["signinRedirect", { state: { next: "/" }, prompt: "login" }]),
    );
  });

  it("does not accept a provider session from before the sessions were ended", async () => {
    oidc.state.callbackUser = user();
    const api = oidcApi({ "GET /api/v1/me": () => json(SESSION_ENDED, 401) });
    renderRoot({ api, url: "/auth/callback?code=abc&state=xyz" });

    expect(await screen.findByText("You were signed out")).toBeTruthy();
    expect(currentLocation()).toBe("/sign-in");
    expect(calls()).toContainEqual(["removeUser", null]);
    fireEvent.click(screen.getByRole("button", { name: "Sign in with your organization" }));
    await waitFor(() =>
      expect(calls()).toContainEqual(["signinRedirect", { state: { next: "/" }, prompt: "login" }]),
    );
  });

  it("signs out everywhere from the user menu", async () => {
    oidc.state.stored = user();
    const api = oidcApi({ "POST /api/v1/me/sessions/end": { body: { revoked_tokens: 2 } } });
    renderRoot({ api, url: "/" });

    fireEvent.pointerDown(
      await screen.findByRole("button", { name: "Account: Alice Researcher" }),
      { button: 0, pointerType: "mouse" },
    );
    fireEvent.click(await screen.findByRole("menuitem", { name: "Sign out everywhere…" }));
    const dialog = await screen.findByRole("dialog", { name: "Sign out everywhere?" });
    expect(api.callsTo("POST /api/v1/me/sessions/end")).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Also revoke my API tokens" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Sign out everywhere" }));

    expect(await screen.findByText("You are signed out everywhere")).toBeTruthy();
    const [call] = api.callsTo("POST /api/v1/me/sessions/end");
    expect(await call!.request.json()).toEqual({ revoke_api_tokens: true });
    // The provider's own session in this browser ends as well.
    await waitFor(() =>
      expect(calls()).toContainEqual(["signoutRedirect", { id_token_hint: "id-token" }]),
    );
  });

  it("stays signed in when signing out everywhere did not work", async () => {
    oidc.state.stored = user();
    const api = oidcApi({
      "POST /api/v1/me/sessions/end": () => json(KEYS_UNAVAILABLE, 503),
    });
    renderRoot({ api, url: "/" });

    fireEvent.pointerDown(
      await screen.findByRole("button", { name: "Account: Alice Researcher" }),
      { button: 0, pointerType: "mouse" },
    );
    fireEvent.click(await screen.findByRole("menuitem", { name: "Sign out everywhere…" }));
    const dialog = await screen.findByRole("dialog", { name: "Sign out everywhere?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Sign out everywhere" }));

    // Saying "signed out" here would be wrong: the other devices still are signed in.
    expect(await within(dialog).findByText(KEYS_UNAVAILABLE.detail)).toBeTruthy();
    expect(currentLocation()).toBe("/");
    expect(calls()).not.toContainEqual(["removeUser", null]);
  });
});
