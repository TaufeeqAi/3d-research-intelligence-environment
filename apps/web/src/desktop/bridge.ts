/**
 * The desktop app's native commands and events, as docs/architecture/desktop.md §2–3 define
 * them (ADR-029). The web app reaches native code only through this interface: the Tauri
 * implementation lives in ./tauri and is loaded only in the desktop build; tests use a fake.
 */

export type Platform = "windows" | "macos" | "linux";

export interface AppInfo {
  version: string;
  platform: Platform;
  arch: string;
  server: string | null;
  /** The previous run did not exit cleanly (repeats app://recovered for late listeners). */
  recovered?: { crashed: boolean } | null;
}

export interface SignInResult {
  expires_at: string;
  /** False when no OS credential store was available: the session ends with the app. */
  persisted?: boolean;
}

export interface ServerAddress {
  origin: string;
}

/** A file the person chose or dropped, known to the webview only by a one-time handle. */
export interface PickedFile {
  token: string;
  name: string;
  size: number;
}

export interface UpdateInfo {
  version: string;
  notes: string | null;
  date: string | null;
}

export interface UpdateProgress {
  downloaded: number;
  total: number | null;
}

export type RejectedReason = "not_a_pdf" | "too_large" | "not_a_file";

export interface DroppedFiles {
  accepted: PickedFile[];
  rejected: { name: string; reason: RejectedReason }[];
}

export type MenuAction =
  "import" | "switch_server" | "sign_out" | "check_updates" | "copy_diagnostics" | "about";

export type LogLevel = "error" | "warn" | "info";

/** Events Rust sends to the webview, with their payloads. */
export interface DesktopEvents {
  "import://hover": { active: boolean };
  "import://dropped": DroppedFiles;
  "menu://action": MenuAction;
  "update://available": UpdateInfo;
  "update://progress": UpdateProgress;
  "app://recovered": { crashed: boolean };
}

export type DesktopEventName = keyof DesktopEvents;

export interface DesktopBridge {
  appInfo(): Promise<AppInfo>;
  serverGet(): Promise<ServerAddress | null>;
  /** Stores the server and restarts the app; resolves only if the restart does not happen. */
  serverSet(origin: string): Promise<void>;
  serverClear(): Promise<void>;
  /**
   * A second call, or authSignOut, cancels a sign-in still waiting for the browser. `again`: the
   * provider must ask who the person is, also when the browser is still signed in there.
   */
  authSignIn(again: boolean): Promise<SignInResult>;
  authAccessToken(): Promise<string | null>;
  authSignOut(): Promise<void>;
  importPickPdfs(): Promise<PickedFile[]>;
  importRead(token: string): Promise<ArrayBuffer>;
  importDiscard(tokens: string[]): Promise<void>;
  notify(title: string, body: string): Promise<boolean>;
  updateCheck(): Promise<UpdateInfo | null>;
  updateInstall(): Promise<void>;
  diagnostics(): Promise<string>;
  logEvent(level: LogLevel, message: string): Promise<void>;
  /** Listens to an event; resolves to the function that stops listening. */
  on<E extends DesktopEventName>(
    event: E,
    handler: (payload: DesktopEvents[E]) => void,
  ): Promise<() => void>;
}

/** A refused command, with the code desktop.md lists for it and a sentence for the person. */
export class DesktopError extends Error {
  readonly code: string;

  constructor(code: string, message: string) {
    super(message);
    this.name = "DesktopError";
    this.code = code;
  }
}

/** Turns whatever a command rejected with into a DesktopError. */
export function toDesktopError(error: unknown): DesktopError {
  if (error instanceof DesktopError) return error;
  if (typeof error === "object" && error !== null) {
    const { code, message } = error as { code?: unknown; message?: unknown };
    if (typeof code === "string") {
      return new DesktopError(code, typeof message === "string" ? message : code);
    }
    if (typeof message === "string") return new DesktopError("unknown", message);
  }
  if (typeof error === "string") return new DesktopError("unknown", error);
  return new DesktopError("unknown", "The desktop app could not do that.");
}

export function desktopErrorCode(error: unknown): string | null {
  return error instanceof DesktopError ? error.code : null;
}

/** Whether this page runs inside the desktop app's webview. */
export function isDesktopRuntime(): boolean {
  return (
    import.meta.env.MODE === "desktop" &&
    typeof window !== "undefined" &&
    "__TAURI_INTERNALS__" in window
  );
}

/**
 * Events Rust may send before React has mounted its listeners (a crash notice at start, an
 * update found early). The bridge keeps the last payload of each and hands it to listeners
 * that start later.
 */
export const STICKY_EVENTS: readonly DesktopEventName[] = ["app://recovered", "update://available"];

/** Names the user can recognize for the reasons a dropped file was refused. */
export const REJECTED_REASON: Record<RejectedReason, string> = {
  not_a_pdf: "not a PDF",
  too_large: "larger than the import limit",
  not_a_file: "not a file",
};

/**
 * The sentence to show for a refused command. Rust's `message` is written for the person
 * (desktop.md §2), so it is shown as it is; the sentence for its code is used only when Rust
 * sent none.
 */
export function desktopMessage(
  error: unknown,
  byCode: Record<string, string>,
  fallback: string,
): string {
  if (error instanceof DesktopError) {
    const text = error.message.trim();
    if (text && text !== error.code) return text;
    return byCode[error.code] ?? fallback;
  }
  return error instanceof Error && error.message ? error.message : fallback;
}

const UPDATE_MESSAGES: Record<string, string> = {
  update_unavailable: "The update server could not be reached. Try again later.",
  invalid_signature: "The download did not match its signature, so it was not installed.",
  no_update: "There is no update to install.",
  update_failed: "The update could not be installed.",
};

/** What to say when update_check or update_install is refused. */
export function updateProblem(error: unknown): string {
  return desktopMessage(error, UPDATE_MESSAGES, "The update did not work.");
}

const IMPORT_MESSAGES: Record<string, string> = {
  not_a_pdf: "This file is not a PDF.",
  too_large: "This file is larger than the import limit.",
  unknown_file: "The file is no longer available. Choose it again.",
  unreadable: "The file could not be read.",
};

/** What to say when import_read is refused. */
export function importProblem(error: unknown): string {
  return desktopMessage(error, IMPORT_MESSAGES, "The file could not be read.");
}
