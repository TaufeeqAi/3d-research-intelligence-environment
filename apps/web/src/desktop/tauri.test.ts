import { beforeEach, describe, expect, it, vi } from "vitest";

import { createTauriBridge } from "./tauri";

// The real bridge over Tauri's IPC, with @tauri-apps/api replaced at its module boundary.

type Handler = (message: { payload: unknown }) => void;

const tauri = vi.hoisted(() => {
  const handlers = new Map<string, Set<Handler>>();
  return {
    handlers,
    invoke: vi.fn(),
    send(event: string, payload: unknown) {
      for (const handler of handlers.get(event) ?? []) handler({ payload });
    },
  };
});

vi.mock("@tauri-apps/api/core", () => ({ invoke: tauri.invoke }));
vi.mock("@tauri-apps/api/event", () => ({
  listen: async (event: string, handler: Handler) => {
    const set = tauri.handlers.get(event) ?? new Set<Handler>();
    set.add(handler);
    tauri.handlers.set(event, set);
    return () => set.delete(handler);
  },
}));

function nextTask() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(() => {
  tauri.handlers.clear();
  tauri.invoke.mockReset();
});

describe("the Tauri bridge", () => {
  it("hands a crash notice sent before React listened to the listener that starts later", async () => {
    const bridge = await createTauriBridge();
    tauri.send("app://recovered", { crashed: true });
    tauri.send("update://available", { version: "0.3.0", notes: null, date: null });

    const recovered: unknown[] = [];
    const updates: unknown[] = [];
    await bridge.on("app://recovered", (payload) => recovered.push(payload));
    await bridge.on("update://available", (payload) => updates.push(payload));
    await nextTask();

    expect(recovered).toEqual([{ crashed: true }]);
    expect(updates).toEqual([{ version: "0.3.0", notes: null, date: null }]);
  });

  it("does not replay other events, and stops when asked", async () => {
    const bridge = await createTauriBridge();
    tauri.send("menu://action", "about");

    const actions: unknown[] = [];
    const stop = await bridge.on("menu://action", (action) => actions.push(action));
    await nextTask();
    expect(actions).toEqual([]);

    tauri.send("menu://action", "import");
    stop();
    tauri.send("menu://action", "sign_out");
    expect(actions).toEqual(["import"]);
  });

  it("turns refusals into DesktopErrors and file contents into bytes", async () => {
    const bridge = await createTauriBridge();
    tauri.invoke.mockRejectedValueOnce({ code: "too_large", message: "big.pdf is too large." });
    await expect(bridge.importRead("t-1")).rejects.toMatchObject({
      name: "DesktopError",
      code: "too_large",
      message: "big.pdf is too large.",
    });

    tauri.invoke.mockResolvedValueOnce([37, 80, 68, 70]);
    const bytes = await bridge.importRead("t-2");
    expect(Array.from(new Uint8Array(bytes))).toEqual([37, 80, 68, 70]);
    expect(tauri.invoke).toHaveBeenLastCalledWith("import_read", { token: "t-2" });
  });
});
