import { createApiClient } from "@research/api-client";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useState, type ReactNode } from "react";

import {
  browserStore,
  SessionContext,
  SUBJECT_KEY,
  type KeyValueStore,
  type Session,
} from "./session";

interface SessionProviderProps {
  children: ReactNode;
  /** API origin; empty means same origin. */
  baseUrl: string;
  fetch?: typeof globalThis.fetch;
  store?: KeyValueStore;
}

/**
 * Development sign-in: the caller names the subject of a registered user, sent as the
 * X-Dev-Subject header. The API accepts it only in local, test and CI environments; a
 * deployment signs in through its identity provider instead.
 */
export function SessionProvider({
  children,
  baseUrl,
  fetch,
  store = browserStore,
}: SessionProviderProps) {
  const queryClient = useQueryClient();
  const [subject, setSubject] = useState(() => store.get(SUBJECT_KEY));
  const api = useMemo(
    () => createApiClient({ baseUrl, fetch, devSubject: subject ?? undefined }),
    [baseUrl, fetch, subject],
  );

  const change = useCallback(
    (next: string | null) => {
      store.set(SUBJECT_KEY, next);
      // Nothing read as one user may be shown to the next.
      queryClient.clear();
      setSubject(next);
    },
    [queryClient, store],
  );

  const value = useMemo<Session>(
    () => ({
      subject,
      api,
      signIn: (next) => change(next.trim() || null),
      signOut: () => change(null),
    }),
    [api, change, subject],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
