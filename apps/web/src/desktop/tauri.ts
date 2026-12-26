/**
 * The desktop bridge over Tauri's IPC. Imported only by the desktop build (main.tsx loads it
 * dynamically), so @tauri-apps/api never reaches the browser bundle's start-up path.
 */
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

import {
  STICKY_EVENTS,
  toDesktopError,
  type DesktopBridge,
  type DesktopEventName,
  type DesktopEvents,
} from "./bridge";

async function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  try {
    return await invoke<T>(command, args);
  } catch (error) {
    throw toDesktopError(error);
  }
}

function asArrayBuffer(value: unknown): ArrayBuffer {
  if (value instanceof ArrayBuffer) return value;
  if (ArrayBuffer.isView(value)) {
    const copy = new Uint8Array(value.byteLength);
    copy.set(new Uint8Array(value.buffer, value.byteOffset, value.byteLength));
    return copy.buffer;
  }
  if (Array.isArray(value)) return Uint8Array.from(value as number[]).buffer;
  throw toDesktopError({ code: "unreadable", message: "The file could not be read." });
}

export async function createTauriBridge(): Promise<DesktopBridge> {
  const last = new Map<DesktopEventName, unknown>();
  await Promise.all(
    STICKY_EVENTS.map((event) =>
      listen(event, (message) => {
        last.set(event, message.payload);
      }),
    ),
  );

  return {
    appInfo: () => call("app_info"),
    serverGet: () => call("server_get"),
    serverSet: (origin) => call("server_set", { origin }),
    serverClear: () => call("server_clear"),
    authSignIn: (again) => call("auth_sign_in", { again }),
    authAccessToken: () => call("auth_access_token"),
    authSignOut: () => call("auth_sign_out"),
    importPickPdfs: () => call("import_pick_pdfs"),
    importRead: async (token) => asArrayBuffer(await call<unknown>("import_read", { token })),
    importDiscard: (tokens) => call("import_discard", { tokens }),
    notify: (title, body) => call("notify", { title, body }),
    updateCheck: () => call("update_check"),
    updateInstall: () => call("update_install"),
    diagnostics: () => call("diagnostics"),
    logEvent: (level, message) => call("log_event", { level, message }),
    async on<E extends DesktopEventName>(
      event: E,
      handler: (payload: DesktopEvents[E]) => void,
    ): Promise<() => void> {
      const stop = await listen<DesktopEvents[E]>(event, (message) => handler(message.payload));
      if (last.has(event)) {
        const payload = last.get(event) as DesktopEvents[E];
        queueMicrotask(() => handler(payload));
      }
      return stop;
    },
  };
}
