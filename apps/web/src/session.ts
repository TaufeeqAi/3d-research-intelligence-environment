import type { ApiClient, SignInMethod } from "@research/api-client";
import { createContext, useContext } from "react";

/** Where small settings (the development subject, the last page) are remembered. */
export interface KeyValueStore {
  get(key: string): string | null;
  set(key: string, value: string | null): void;
}

export const browserStore: KeyValueStore = {
  get(key) {
    try {
      return window.localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  set(key, value) {
    try {
      if (value === null) window.localStorage.removeItem(key);
      else window.localStorage.setItem(key, value);
    } catch {
      // Storage is unavailable (private window, blocked site data): the session lasts
      // until the page is reloaded.
    }
  },
};

export function memoryStore(initial: Record<string, string> = {}): KeyValueStore {
  const values = new Map(Object.entries(initial));
  return {
    get: (key) => values.get(key) ?? null,
    set: (key, value) => {
      if (value === null) values.delete(key);
      else values.set(key, value);
    },
  };
}

export const SUBJECT_KEY = "ri.devSubject";

/**
 * Where the development subject is remembered. The desktop app keeps one per server, so
 * switching servers never signs in as a subject of the previous one; the browser keeps one
 * per site, as storage already is.
 */
export function devSubjectKey(origin: string | null): string {
  return origin ? `${SUBJECT_KEY}:${origin}` : SUBJECT_KEY;
}

export const DEVELOPMENT_SIGN_IN: SignInMethod = { mode: "dev" };

/** "pending" while a stored session is being restored (OIDC only). */
export type SessionStatus = "pending" | "signed-in" | "signed-out";

/** Why the last session ended, shown on the sign-in page. */
export type SessionEnd =
  | { reason: "expired" }
  /** The server ended it: signed out everywhere, by the person or an administrator (ADR-035). */
  | { reason: "ended_by_server" }
  /** The person signed out everywhere from here. */
  | { reason: "signed_out_everywhere" }
  /** Signed in at the provider, but the API knows no active user with that identity. */
  | { reason: "not_registered"; account: string | null }
  /** Desktop: the provider cannot be reached to renew the session, which is kept for later. */
  | { reason: "provider_unreachable" }
  /** Desktop: the OS credential store (keychain) is locked or refused; the session is kept. */
  | { reason: "credential_store_unavailable" };

/**
 * Whether the provider has to check the person again. It may still be signed in in this browser
 * and would answer with the session the server has ended.
 */
export function mustProveAgain(ended: SessionEnd | null): boolean {
  return ended?.reason === "ended_by_server" || ended?.reason === "signed_out_everywhere";
}

export interface SignInOptions {
  /** Development sign-in: the subject of a registered user. */
  subject?: string;
  /** OIDC in the browser: the in-app path to open once the provider sends the person back. */
  next?: string;
}

export interface Session {
  /** How this server signs people in (from GET /api/v1/meta). */
  method: SignInMethod;
  /** "desktop" when sign-in runs in the system browser through the desktop app. */
  client: "browser" | "desktop";
  status: SessionStatus;
  /** A stable key for the signed-in identity (dev subject or OIDC subject), or null. */
  subject: string | null;
  /** The account to show under the person's name (subject, email or user name). */
  account: string | null;
  api: ApiClient;
  /**
   * dev: checks that the subject names an active registered user, then signs in as them;
   * rejects with an ApiError (401 for an unknown subject) or a TypeError when the API is
   * unreachable. OIDC: starts the provider's sign-in (a redirect in the browser, the system
   * browser in the desktop app; rejects with a DesktopError there).
   */
  signIn(options?: SignInOptions): Promise<void>;
  /** `everywhere`: the server has just ended every session, and the sign-in page says so. */
  signOut(everywhere?: boolean): void;
  /** The API refused the session: sign out and say so on the sign-in page (OIDC). */
  expire(): void;
  ended: SessionEnd | null;
  /** OIDC in the browser: finishes sign-in on the callback page; resolves to the path to open. */
  completeSignIn?: () => Promise<string>;
  /** Desktop: tries a kept session again once the provider can be reached. */
  resume?: () => Promise<void>;
  /** Desktop: stops waiting for a sign-in in the browser. */
  cancelSignIn?: () => void;
}

export const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession needs a SessionProvider");
  return session;
}

export function useApi(): ApiClient {
  return useSession().api;
}

/**
 * Only a page of this app may be returned to after signing in. The address is read the way
 * the browser will read it (tabs and newlines dropped, backslashes as slashes), so tricks such
 * as "/\t/evil.example" cannot leave the site.
 */
export function safeNext(next: string | null | undefined, fallback = "/"): string {
  if (!next || !next.startsWith("/")) return fallback;
  // A fixed base: the desktop app's own origin may be one URL cannot compare (tauri://).
  const base = "https://app.invalid";
  let url: URL;
  try {
    url = new URL(next, base);
  } catch {
    return fallback;
  }
  if (url.origin !== base) return fallback;
  return url.pathname + url.search + url.hash;
}
