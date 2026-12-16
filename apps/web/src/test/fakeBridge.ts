/**
 * A stand-in for the desktop app's native bridge (desktop.md §2–3): each command answers with a
 * default that tests can replace, every call is recorded, and events are sent with emit(). Like
 * the real bridge (tauri.ts), it hands the last crash notice and update offer to listeners that
 * start after they were sent.
 */
import type {
  AppInfo,
  DesktopBridge,
  DesktopEventName,
  DesktopEvents,
  PickedFile,
  ServerAddress,
  SignInResult,
  UpdateInfo,
} from "../desktop/bridge";
import { DesktopError, STICKY_EVENTS } from "../desktop/bridge";

export const DESKTOP_ORIGIN = "http://api.test";

type Commands = Omit<DesktopBridge, "on">;

export interface FakeBridge extends DesktopBridge {
  /** Commands called, oldest first, with their arguments. */
  calls: { command: keyof Commands; args: unknown[] }[];
  callsTo(command: keyof Commands): unknown[][];
  /** Replaces a command's answer. */
  answer<C extends keyof Commands>(command: C, handler: Commands[C]): void;
  /** Sends an event to every listener. */
  emit<E extends DesktopEventName>(event: E, payload: DesktopEvents[E]): void;
  listening(event: DesktopEventName): number;
}

/** A rejection as Rust sends it. */
export function refused(code: string, message = code): DesktopError {
  return new DesktopError(code, message);
}

/** Bytes that start like a PDF, as import_read returns them. */
export function pdfBytes(text = "%PDF-1.7 test"): ArrayBuffer {
  return new TextEncoder().encode(text).buffer as ArrayBuffer;
}

export function picked(name: string, token = `handle-${name}`, size = 1024): PickedFile {
  return { token, name, size };
}

/** A never-settling promise, for commands that restart the app. */
function restarts(): Promise<void> {
  return new Promise(() => undefined);
}

export function fakeBridge(
  options: {
    server?: string | null;
    version?: string;
    recovered?: AppInfo["recovered"];
  } = {},
): FakeBridge {
  const server = options.server === undefined ? DESKTOP_ORIGIN : options.server;
  const listeners = new Map<DesktopEventName, Set<(payload: never) => void>>();
  const last = new Map<DesktopEventName, unknown>();
  const calls: FakeBridge["calls"] = [];

  const handlers: Commands = {
    appInfo: async () => ({
      version: options.version ?? "0.2.0",
      platform: "windows",
      arch: "x86_64",
      server,
      recovered: options.recovered ?? null,
    }),
    serverGet: async (): Promise<ServerAddress | null> => (server ? { origin: server } : null),
    serverSet: restarts,
    serverClear: restarts,
    authSignIn: async (): Promise<SignInResult> => ({
      expires_at: "2026-12-15T12:00:00Z",
      persisted: true,
    }),
    authAccessToken: async () => null,
    authSignOut: async () => undefined,
    importPickPdfs: async () => [],
    importRead: async () => pdfBytes(),
    importDiscard: async () => undefined,
    notify: async () => true,
    updateCheck: async (): Promise<UpdateInfo | null> => null,
    updateInstall: restarts,
    diagnostics: async () => "Research Intelligence 0.2.0\nserver: http://api.test",
    logEvent: async () => undefined,
  };

  const record =
    <C extends keyof Commands>(command: C) =>
    (...args: unknown[]) => {
      calls.push({ command, args });
      return (handlers[command] as (...values: unknown[]) => unknown)(...args);
    };

  const bridge = {
    calls,
    callsTo: (command: keyof Commands) =>
      calls.filter((call) => call.command === command).map((call) => call.args),
    answer<C extends keyof Commands>(command: C, handler: Commands[C]) {
      handlers[command] = handler;
    },
    emit<E extends DesktopEventName>(event: E, payload: DesktopEvents[E]) {
      if (STICKY_EVENTS.includes(event)) last.set(event, payload);
      for (const listener of listeners.get(event) ?? []) {
        (listener as (value: DesktopEvents[E]) => void)(payload);
      }
    },
    listening: (event: DesktopEventName) => listeners.get(event)?.size ?? 0,
    async on<E extends DesktopEventName>(
      event: E,
      handler: (payload: DesktopEvents[E]) => void,
    ): Promise<() => void> {
      const set = listeners.get(event) ?? new Set();
      set.add(handler as (payload: never) => void);
      listeners.set(event, set);
      if (last.has(event)) {
        const payload = last.get(event) as DesktopEvents[E];
        queueMicrotask(() => handler(payload));
      }
      return () => set.delete(handler as (payload: never) => void);
    },
  } as FakeBridge;

  for (const command of Object.keys(handlers) as (keyof Commands)[]) {
    (bridge as unknown as Record<string, unknown>)[command] = record(command);
  }
  return bridge;
}
