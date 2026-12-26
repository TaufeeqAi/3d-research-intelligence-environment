import type { ApiToken, OrganizationMember } from "@research/api-client";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fakeApi, type FakeApi } from "./fakeApi";
import { CREATED, id, me, ORG, W, workspace } from "./fixtures";
import { currentLocation, renderApp } from "./render";

const clipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");

afterEach(() => {
  cleanup();
  if (clipboard) Object.defineProperty(navigator, "clipboard", clipboard);
  else Reflect.deleteProperty(navigator, "clipboard");
});

const SECRET = ["riat", "0123456789ABCDEF", "F".repeat(49)].join("_");
const OTHER_WORKSPACE = id(70);

function inDays(days: number): string {
  return new Date(Date.now() + days * 24 * 3600 * 1000).toISOString();
}

function token(overrides: Partial<ApiToken> = {}): ApiToken {
  return {
    id: id(60),
    name: "Reading list sync",
    shown_as: "riat_0123456789ABCDEF",
    user_id: id(3),
    owner_name: "Alice Researcher",
    organization_id: ORG,
    workspace_id: W,
    scopes: ["read", "write_library"],
    state: "active",
    created_at: CREATED,
    secret_created_at: CREATED,
    expires_at: inDays(20),
    previous_valid_until: null,
    last_used_at: null,
    revoked_at: null,
    ...overrides,
  };
}

const ADMIN = me({
  roles: [
    {
      organization_id: ORG,
      organization_name: "Vision Lab",
      role: "org_admin",
      permissions: [
        "manage_access",
        "manage_projects",
        "manage_workspaces",
        "read",
        "review",
        "write_claims",
        "write_library",
      ],
    },
  ],
});

const VIEWER = me({
  roles: [
    {
      organization_id: ORG,
      organization_name: "Vision Lab",
      role: "viewer",
      permissions: ["read"],
    },
  ],
});

const MEMBERS: OrganizationMember[] = [
  {
    user_id: id(3),
    display_name: "Alice Researcher",
    role: "org_admin",
    status: "active",
    sessions_valid_from: null,
  },
  {
    user_id: id(61),
    display_name: "Bob Reader",
    role: "viewer",
    status: "active",
    sessions_valid_from: null,
  },
];

function api({
  tokens = [],
  who = me(),
}: { tokens?: ApiToken[]; who?: typeof ADMIN } = {}): FakeApi {
  return fakeApi({
    "GET /api/v1/me": { body: who },
    "GET /api/v1/workspaces": {
      body: { items: [workspace(), workspace({ id: OTHER_WORKSPACE, name: "Robotics" })] },
    },
    "GET /api/v1/workspaces/:w": { body: workspace() },
    "GET /api/v1/workspaces/:w/projects": { body: { items: [] } },
    "GET /api/v1/api-tokens": { body: { items: tokens, max_days: 90 } },
    "GET /api/v1/organizations/:o/api-tokens": { body: { enabled: true, items: tokens } },
    "GET /api/v1/organizations/:o/members": { body: { items: MEMBERS } },
  });
}

async function openMenu(name: string) {
  fireEvent.pointerDown(await screen.findByRole("button", { name }), {
    button: 0,
    pointerType: "mouse",
  });
}

describe("one's own API tokens", () => {
  it("creates a narrow token for this workspace, shows it once, and keeps no copy", async () => {
    const fake = api();
    fake.on("POST /api/v1/api-tokens", { status: 201, body: { token: token(), secret: SECRET } });
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { queryClient } = renderApp(`/w/${W}/access`, fake);

    fireEvent.click(await screen.findByRole("button", { name: "New token" }));
    const dialog = await screen.findByRole("dialog", { name: "New API token" });
    const create = within(dialog).getByRole("button", { name: "Create token" });
    expect((create as HTMLButtonElement).disabled).toBe(true); // it has no name yet
    fireEvent.change(within(dialog).getByLabelText("Name"), {
      target: { value: " Reading list sync " },
    });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Add papers" }));
    fireEvent.change(within(dialog).getByLabelText("Expires after"), { target: { value: "7" } });
    fireEvent.click(create);

    const ready = await screen.findByRole("dialog", { name: "“Reading list sync” is ready" });
    const [call] = fake.callsTo("POST /api/v1/api-tokens");
    expect(await call!.request.json()).toEqual({
      organization_id: ORG,
      workspace_id: W,
      name: "Reading list sync",
      scopes: ["read", "write_library"],
      expires_in_days: 7,
    });
    const shown = within(ready).getByLabelText("API token") as HTMLInputElement;
    expect(shown.value).toBe(SECRET);
    expect(shown.readOnly).toBe(true);
    expect(document.activeElement).toBe(within(ready).getByRole("button", { name: "Copy" }));
    fireEvent.click(within(ready).getByRole("button", { name: "Copy" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(SECRET));
    expect(await within(ready).findByText("Copied.")).toBeTruthy();

    fireEvent.click(within(ready).getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.body.innerHTML).not.toContain(SECRET);
    // Neither the answer of the request nor a list holds it any more.
    await waitFor(() => {
      const kept = [
        ...queryClient.getMutationCache().getAll(),
        ...queryClient.getQueryCache().getAll(),
      ].map((entry) => entry.state);
      expect(JSON.stringify(kept)).not.toContain(SECRET);
    });
    expect(fake.callsTo("GET /api/v1/api-tokens").length).toBeGreaterThan(1);
  });

  it("offers a longer life only as far as the server allows, and always an end", async () => {
    renderApp(`/w/${W}/access`, api());

    fireEvent.click(await screen.findByRole("button", { name: "New token" }));
    const dialog = await screen.findByRole("dialog", { name: "New API token" });
    const choices = within(within(dialog).getByLabelText("Expires after")).getAllByRole("option");
    expect(choices.map((choice) => choice.textContent)).toEqual([
      "7 days",
      "30 days",
      "60 days",
      "90 days",
    ]);
    const where = within(within(dialog).getByLabelText("Where")).getAllByRole("option");
    expect(where.map((choice) => choice.textContent)).toEqual([
      "World models",
      "Robotics",
      "Every workspace of Vision Lab",
    ]);
  });

  it("offers a viewer nothing their role does not allow", async () => {
    renderApp(`/w/${W}/access`, api({ who: VIEWER }));

    fireEvent.click(await screen.findByRole("button", { name: "New token" }));
    const dialog = await screen.findByRole("dialog", { name: "New API token" });
    expect(within(dialog).getAllByRole("checkbox")).toHaveLength(1);
    expect(within(dialog).getByRole("checkbox", { name: "Read" })).toBeTruthy();
    // And nothing about the organization.
    expect(screen.queryByText("API tokens of Vision Lab")).toBeNull();
    expect(screen.queryByText("People in Vision Lab")).toBeNull();
  });

  it("selects the token when the clipboard cannot be used", async () => {
    const fake = api();
    fake.on("POST /api/v1/api-tokens", { status: 201, body: { token: token(), secret: SECRET } });
    Reflect.deleteProperty(navigator, "clipboard");
    renderApp(`/w/${W}/access`, fake);

    fireEvent.click(await screen.findByRole("button", { name: "New token" }));
    const dialog = await screen.findByRole("dialog", { name: "New API token" });
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Sync" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create token" }));
    fireEvent.click(await screen.findByRole("button", { name: "Copy" }));

    expect(await screen.findByText(/The clipboard is not available here/)).toBeTruthy();
    const field = screen.getByLabelText("API token") as HTMLInputElement;
    expect(document.activeElement).toBe(field);
    expect(field.selectionEnd).toBe(SECRET.length);
  });

  it("shows why the server refused, and keeps what was entered", async () => {
    const fake = api();
    fake.on("POST /api/v1/api-tokens", {
      status: 409,
      body: {
        type: "about:blank",
        title: "Conflict",
        status: 409,
        detail: "this organization does not allow API tokens",
        code: "conflict",
      },
    });
    renderApp(`/w/${W}/access`, fake);

    fireEvent.click(await screen.findByRole("button", { name: "New token" }));
    const dialog = await screen.findByRole("dialog", { name: "New API token" });
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Sync" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create token" }));

    expect(
      await within(dialog).findByText("this organization does not allow API tokens"),
    ).toBeTruthy();
    expect((within(dialog).getByLabelText("Name") as HTMLInputElement).value).toBe("Sync");
  });

  it("rotates a token, at once if somebody else may have it", async () => {
    const fake = api({ tokens: [token()] });
    fake.on("POST /api/v1/api-tokens/:t/rotate", { body: { token: token(), secret: SECRET } });
    renderApp(`/w/${W}/access`, fake);

    await openMenu("Actions for Reading list sync");
    fireEvent.click(await screen.findByRole("menuitem", { name: "Rotate…" }));
    const dialog = await screen.findByRole("dialog", { name: "Rotate “Reading list sync”" });
    const overlap = within(dialog).getByLabelText("The old token") as HTMLSelectElement;
    expect(overlap.value).toBe("24");
    fireEvent.change(overlap, { target: { value: "0" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Rotate token" }));

    const ready = await screen.findByRole("dialog", {
      name: "“Reading list sync” has a new secret",
    });
    expect((within(ready).getByLabelText("API token") as HTMLInputElement).value).toBe(SECRET);
    const [call] = fake.callsTo("POST /api/v1/api-tokens/:t/rotate");
    expect(call!.params.t).toBe(id(60));
    expect(await call!.request.json()).toEqual({ overlap_hours: 0, expires_in_days: 30 });
  });

  it("revokes a token after asking", async () => {
    const fake = api({ tokens: [token()] });
    fake.on("DELETE /api/v1/api-tokens/:t", { status: 204 });
    renderApp(`/w/${W}/access`, fake);

    await openMenu("Actions for Reading list sync");
    fireEvent.click(await screen.findByRole("menuitem", { name: "Revoke…" }));
    const dialog = await screen.findByRole("dialog", { name: "Revoke “Reading list sync”?" });
    expect(fake.callsTo("DELETE /api/v1/api-tokens/:t")).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Revoke token" }));

    await waitFor(() => expect(fake.callsTo("DELETE /api/v1/api-tokens/:t")).toHaveLength(1));
    expect(await screen.findByText("“Reading list sync” revoked")).toBeTruthy();
  });

  it("says what a token may do, where, and whether it still works", async () => {
    renderApp(
      `/w/${W}/access`,
      api({
        tokens: [
          token({ previous_valid_until: inDays(1) }),
          token({
            id: id(62),
            name: "Old export",
            state: "revoked",
            revoked_at: CREATED,
            workspace_id: null,
            scopes: ["read"],
            last_used_at: CREATED,
          }),
        ],
      }),
    );

    const table = await screen.findByRole("table", { name: "Your API tokens" });
    const [, first, second] = within(table).getAllByRole("row");
    expect(within(first!).getByText("Active")).toBeTruthy();
    expect(within(first!).getByText("Read")).toBeTruthy();
    expect(within(first!).getByText("Add papers")).toBeTruthy();
    expect(within(first!).getByText("World models")).toBeTruthy();
    expect(within(first!).getByText("Never")).toBeTruthy();
    expect(within(first!).getByText(/The old token works until/)).toBeTruthy();
    expect(within(second!).getByText("Revoked")).toBeTruthy();
    expect(within(second!).getByText("Every workspace")).toBeTruthy();
    // What has ended cannot be changed any more.
    expect(within(second!).queryByRole("button")).toBeNull();
    // The sidebar marks the page.
    const link = screen.getByRole("link", { name: "Access and API tokens" });
    expect(link.getAttribute("aria-current")).toBe("page");
  });
});

describe("the organization's access, for an administrator", () => {
  it("revokes a token of somebody else", async () => {
    const theirs = token({ user_id: id(61), owner_name: "Bob Reader" });
    const fake = api({ who: ADMIN, tokens: [theirs] });
    fake.on("GET /api/v1/api-tokens", { body: { items: [], max_days: 90 } });
    fake.on("DELETE /api/v1/organizations/:o/api-tokens/:t", { status: 204 });
    renderApp(`/w/${W}/access`, fake);

    fireEvent.click(
      await screen.findByRole("button", { name: "Revoke Reading list sync of Bob Reader" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Revoke “Reading list sync”?" });
    expect(within(dialog).getByText(/The token acts for Bob Reader/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Revoke token" }));

    await waitFor(() =>
      expect(fake.callsTo("DELETE /api/v1/organizations/:o/api-tokens/:t")).toHaveLength(1),
    );
    const [call] = fake.callsTo("DELETE /api/v1/organizations/:o/api-tokens/:t");
    expect(call!.params).toEqual({ o: ORG, t: id(60) });
  });

  it("turns tokens off after asking, and on again", async () => {
    let enabled = true;
    const fake = api({ who: ADMIN, tokens: [token()] });
    fake.on("GET /api/v1/organizations/:o/api-tokens", () => ({
      body: { enabled, items: [token()] },
    }));
    fake.on("PUT /api/v1/organizations/:o/api-token-settings", async ({ request }) => {
      enabled = ((await request.clone().json()) as { enabled: boolean }).enabled;
      return { status: 204 };
    });
    renderApp(`/w/${W}/access`, fake);

    fireEvent.click(await screen.findByRole("button", { name: "Turn off API tokens…" }));
    const dialog = await screen.findByRole("dialog", {
      name: "Turn off API tokens of Vision Lab?",
    });
    expect(enabled).toBe(true);
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn off API tokens" }));

    expect(await screen.findByText("API tokens are turned off")).toBeTruthy();
    expect(enabled).toBe(false);
    fireEvent.click(await screen.findByRole("button", { name: "Allow API tokens" }));
    expect(await screen.findByRole("button", { name: "Turn off API tokens…" })).toBeTruthy();
    expect(enabled).toBe(true);
  });

  it("signs a member out everywhere, with their tokens if asked", async () => {
    const fake = api({ who: ADMIN });
    fake.on("POST /api/v1/organizations/:o/members/:u/sessions/end", {
      body: { revoked_tokens: 1 },
    });
    renderApp(`/w/${W}/access`, fake);

    fireEvent.click(await screen.findByRole("button", { name: "Sign out Bob Reader everywhere" }));
    const dialog = await screen.findByRole("dialog", { name: "Sign out Bob Reader everywhere?" });
    fireEvent.click(
      within(dialog).getByRole("checkbox", { name: "Also revoke their API tokens for Vision Lab" }),
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Sign out everywhere" }));

    expect(await screen.findByText("Bob Reader is signed out · 1 token revoked")).toBeTruthy();
    const [call] = fake.callsTo("POST /api/v1/organizations/:o/members/:u/sessions/end");
    expect(call!.params).toEqual({ o: ORG, u: id(61) });
    expect(await call!.request.json()).toEqual({ revoke_api_tokens: true });
    // One's own sessions have a card of their own.
    expect(
      screen.queryByRole("button", { name: "Sign out Alice Researcher everywhere" }),
    ).toBeNull();
  });
});

describe("signing out everywhere", () => {
  it("ends the sessions on the server, then this one", async () => {
    const fake = api();
    fake.on("POST /api/v1/me/sessions/end", { body: { revoked_tokens: 0 } });
    renderApp(`/w/${W}/access`, fake);

    fireEvent.click(await screen.findByRole("button", { name: "Sign out everywhere…" }));
    const dialog = await screen.findByRole("dialog", { name: "Sign out everywhere?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Sign out everywhere" }));

    await waitFor(() => expect(currentLocation()).toMatch(/^\/sign-in/));
    const [call] = fake.callsTo("POST /api/v1/me/sessions/end");
    expect(await call!.request.json()).toEqual({ revoke_api_tokens: false });
  });
});
