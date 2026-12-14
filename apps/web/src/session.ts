import type { ApiClient } from "@research/api-client";
import { createContext, useContext } from "react";

/** Where the signed-in subject is remembered between visits. */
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

export interface Session {
  /** The development sign-in subject, or null when nobody is signed in. */
  subject: string | null;
  api: ApiClient;
  /**
   * Checks that the subject names an active registered user, then signs in as them. Rejects
   * with an ApiError (401 for an unknown subject) or a TypeError when the API is unreachable.
   */
  signIn(subject: string): Promise<void>;
  signOut(): void;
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
