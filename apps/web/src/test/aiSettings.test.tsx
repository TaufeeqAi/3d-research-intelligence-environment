import type { TaskSetting, WorkspaceAiSettings } from "@research/api-client";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it } from "vitest";

import { fakeApi, type FakeApi } from "./fakeApi";
import { CREATED, id, me, ORG, W, workspace } from "./fixtures";
import { renderApp } from "./render";

afterEach(cleanup);

// The model picker (cmdk) measures its list and scrolls the active item into view; jsdom has
// neither.
beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  Element.prototype.scrollIntoView ??= () => {};
});

const KEY = "gsk_live_0123456789abcdefSECRET"; // gitleaks:allow (a fake key)
const CREDENTIAL = id(50);

const ADMIN = me({
  roles: [
    {
      organization_id: ORG,
      organization_name: "Vision Lab",
      role: "org_admin",
      permissions: [
        "manage_ai_providers",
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

function task(overrides: Partial<TaskSetting> & Pick<TaskSetting, "task" | "name">): TaskSetting {
  const builtin = { kind: "builtin" as const, credential_id: null, provider: null, model: null };
  return {
    description: `What ${overrides.name} does.`,
    kinds: ["builtin", "model"],
    builtin_name: "Built-in rules",
    organization: null,
    workspace: null,
    server: { ...builtin, max_output_tokens: null },
    effective: { ...builtin, max_output_tokens: null },
    source: "server",
    ...overrides,
  };
}

function settings(overrides: Partial<WorkspaceAiSettings> = {}): WorkspaceAiSettings {
  const groq = {
    kind: "model" as const,
    credential_id: CREDENTIAL,
    provider: "groq" as const,
    model: "llama-3.3-70b-versatile",
    max_output_tokens: null,
  };
  return {
    organization_id: ORG,
    organization_name: "Vision Lab",
    workspace_id: W,
    can_manage_organization: true,
    can_manage_workspace: true,
    key_storage_ready: true,
    credentials: [
      {
        id: CREDENTIAL,
        organization_id: ORG,
        provider: "groq",
        label: "Groq",
        base_url: "https://api.groq.com/openai/v1",
        key_hint: "…Ab12",
        status: "active",
        version: 1,
        checked_at: CREATED,
        check_error: null,
        created_at: CREATED,
        updated_at: CREATED,
      },
    ],
    tasks: [
      task({ task: "extraction", name: "Extraction" }),
      task({
        task: "support_check",
        name: "Support check",
        kinds: ["none", "model"],
        builtin_name: "Not checked: items wait for a person",
      }),
      task({
        task: "answer_drafting",
        name: "Answer drafting",
        organization: groq,
        effective: groq,
        source: "organization",
      }),
      task({ task: "counter_evidence", name: "Counter-evidence" }),
      task({ task: "theme_reports", name: "Theme reports" }),
    ],
    ...overrides,
  };
}

const PROVIDERS = {
  items: [
    {
      id: "anthropic",
      name: "Anthropic",
      description: "Claude models.",
      style: "anthropic",
      base_url: null,
      base_url_editable: false,
      needs_key: true,
      free_tier: false,
      key_url: "https://console.anthropic.com/settings/keys",
    },
    {
      id: "groq",
      name: "Groq",
      description: "Fast open models, with a free tier.",
      style: "openai_chat",
      base_url: "https://api.groq.com/openai/v1",
      base_url_editable: false,
      needs_key: true,
      free_tier: true,
      key_url: "https://console.groq.com/keys",
    },
  ],
};

const MODELS = [
  { id: "llama-3.3-70b-versatile", name: null, free: true, context_window: null },
  { id: "qwen/qwen3-32b", name: null, free: true, context_window: null },
  { id: "openai/gpt-oss-120b", name: null, free: true, context_window: null },
];

function api(body: WorkspaceAiSettings, who = ADMIN): FakeApi {
  return fakeApi({
    "GET /api/v1/me": { body: who },
    "GET /api/v1/workspaces": { body: { items: [workspace()] } },
    "GET /api/v1/workspaces/:w": { body: workspace() },
    "GET /api/v1/workspaces/:w/projects": { body: { items: [] } },
    "GET /api/v1/workspaces/:w/ai": { body },
    "GET /api/v1/ai/providers": { body: PROVIDERS },
    "GET /api/v1/organizations/:o/ai/credentials/:c/models": { body: { items: MODELS } },
  });
}

function row(name: string): Promise<HTMLElement> {
  return screen.findByRole("listitem", { name });
}

describe("the AI models settings", () => {
  it("shows what each task uses and where the choice comes from", async () => {
    renderApp(`/w/${W}/settings/ai`, api(settings()));

    expect(await screen.findByRole("heading", { name: "AI models" })).toBeTruthy();
    expect(within(await row("Extraction")).getByText("Server default")).toBeTruthy();
    const drafting = await row("Answer drafting");
    expect(within(drafting).getByText("Organization", { selector: "span" })).toBeTruthy();
    expect(within(drafting).getAllByText("Groq · llama-3.3-70b-versatile").length).toBeGreaterThan(
      0,
    );
    expect(screen.getByText("…Ab12")).toBeTruthy();
    // The sidebar marks the page, under its own group.
    const link = screen.getByRole("link", { name: "AI models" });
    expect(link.getAttribute("aria-current")).toBe("page");
  });

  it("checks and saves a key, then forgets it", async () => {
    const fake = api(settings({ credentials: [] }));
    fake.on("POST /api/v1/organizations/:o/ai/credentials", {
      status: 201,
      body: {
        credential: { ...settings().credentials[0], id: id(51), key_hint: "…CRET" },
        models: MODELS,
      },
    });
    renderApp(`/w/${W}/settings/ai`, fake);

    fireEvent.click(await screen.findByRole("button", { name: "Add key" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a provider key" });
    fireEvent.click(await within(dialog).findByRole("radio", { name: /^Groq/ }));
    fireEvent.input(within(dialog).getByLabelText("API key"), { target: { value: KEY } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Check and save" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const [call] = fake.callsTo("POST /api/v1/organizations/:o/ai/credentials");
    expect(call!.params.o).toBe(ORG);
    expect(await call!.request.json()).toEqual({
      provider: "groq",
      label: "Groq",
      api_key: KEY,
      base_url: null,
    });
    expect(await screen.findByText("Groq saved · 3 models available")).toBeTruthy();
    expect(document.body.innerHTML).not.toContain(KEY);
  });

  it("shows why the provider refused a key, and keeps the dialog open", async () => {
    const fake = api(settings({ credentials: [] }));
    fake.on("POST /api/v1/organizations/:o/ai/credentials", {
      status: 422,
      body: {
        type: "about:blank",
        title: "Invalid input",
        status: 422,
        detail: "Groq rejected the key (401)",
        code: "provider_check_failed",
      },
    });
    renderApp(`/w/${W}/settings/ai`, fake);

    fireEvent.click(await screen.findByRole("button", { name: "Add key" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a provider key" });
    fireEvent.click(await within(dialog).findByRole("radio", { name: /^Groq/ }));
    fireEvent.input(within(dialog).getByLabelText("API key"), { target: { value: "bad-key" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Check and save" }));

    expect(await within(dialog).findByText("Groq rejected the key (401)")).toBeTruthy();
    expect(screen.getByRole("dialog", { name: "Add a provider key" })).toBeTruthy();
  });

  it("chooses a model of a stored key for a task across the organization", async () => {
    const fake = api(settings());
    fake.on("PUT /api/v1/organizations/:o/ai/tasks/:task", { status: 204 });
    renderApp(`/w/${W}/settings/ai`, fake);

    fireEvent.click(
      await screen.findByRole("button", { name: "Choose Extraction for the organization" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Extraction for Vision Lab" });
    fireEvent.click(within(dialog).getByRole("radio", { name: /A model/ }));
    fireEvent.click(await within(dialog).findByRole("option", { name: /qwen\/qwen3-32b/ }));
    expect(within(dialog).getByText("qwen/qwen3-32b", { selector: "span.font-mono" })).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(fake.callsTo("PUT /api/v1/organizations/:o/ai/tasks/:task")).toHaveLength(1),
    );
    const [call] = fake.callsTo("PUT /api/v1/organizations/:o/ai/tasks/:task");
    expect(call!.params).toEqual({ o: ORG, task: "extraction" });
    expect(await call!.request.json()).toEqual({
      kind: "model",
      credential_id: CREDENTIAL,
      model: "qwen/qwen3-32b",
      max_output_tokens: null,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("returns a workspace's task to the organization's choice", async () => {
    const fake = api(settings());
    fake.on("PUT /api/v1/workspaces/:w/ai/tasks/:task", { body: settings() });
    renderApp(`/w/${W}/settings/ai`, fake);

    fireEvent.click(
      await screen.findByRole("button", { name: "Choose Answer drafting for this workspace" }),
    );
    const dialog = await screen.findByRole("dialog", {
      name: "Answer drafting for this workspace",
    });
    expect(
      within(dialog).getByText(/Uses Vision Lab: Groq · llama-3.3-70b-versatile/),
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("radio", { name: /Inherit/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(fake.callsTo("PUT /api/v1/workspaces/:w/ai/tasks/:task")).toHaveLength(1),
    );
    const [call] = fake.callsTo("PUT /api/v1/workspaces/:w/ai/tasks/:task");
    expect(call!.params).toEqual({ w: W, task: "answer_drafting" });
    expect(await call!.request.json()).toEqual({ kind: "inherit" });
  });

  it("offers no changes to someone who may only read", async () => {
    renderApp(
      `/w/${W}/settings/ai`,
      api(settings({ can_manage_organization: false, can_manage_workspace: false }), VIEWER),
    );

    expect(await screen.findByText("Provider keys")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add key" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Actions for/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Choose / })).toBeNull();
    expect(
      screen.getByText(/Only organization administrators and workspace managers/),
    ).toBeTruthy();
  });

  it("says when the server cannot store keys", async () => {
    renderApp(`/w/${W}/settings/ai`, api(settings({ key_storage_ready: false })));

    expect(await screen.findByText("Keys cannot be stored on this server yet")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Add key" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
  });
});
