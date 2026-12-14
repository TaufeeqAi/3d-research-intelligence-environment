import { createApiClient } from "@research/api-client";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useState, type ReactNode } from "react";

import { unwrap } from "./lib/api";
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

  const signIn = useCallback(
    async (next: string) => {
      const candidate = next.trim();
      if (!candidate) return;
      // Asked before the session changes, so an unknown subject is reported on the sign-in
      // page instead of signing in and being sent straight back.
      const probe = createApiClient({ baseUrl, fetch, devSubject: candidate });
      const me = await unwrap(probe.GET("/api/v1/me"));
      change(candidate);
      queryClient.setQueryData(["me", candidate], me);
    },
    [baseUrl, change, fetch, queryClient],
  );

  const value = useMemo<Session>(
    () => ({ subject, api, signIn, signOut: () => change(null) }),
    [api, change, signIn, subject],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
