import { createApiClient } from "@research/api-client";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useState, type ReactNode } from "react";

import { unwrap } from "../lib/api";
import { DEVELOPMENT_SIGN_IN, SessionContext, type KeyValueStore, type Session } from "../session";

/**
 * Development sign-in: the caller names the subject of a registered user, sent as the
 * X-Dev-Subject header. The API accepts it only in local, test and CI environments; a
 * deployment signs in through its identity provider instead.
 */
export function DevSessionProvider({
  children,
  baseUrl,
  fetch,
  store,
  storeKey,
  client,
}: {
  children: ReactNode;
  baseUrl: string;
  fetch?: typeof globalThis.fetch;
  store: KeyValueStore;
  /** Where the subject is remembered (one per server in the desktop app). */
  storeKey: string;
  client: Session["client"];
}) {
  const queryClient = useQueryClient();
  const [subject, setSubject] = useState(() => store.get(storeKey));
  const api = useMemo(
    () => createApiClient({ baseUrl, fetch, devSubject: subject ?? undefined }),
    [baseUrl, fetch, subject],
  );

  const change = useCallback(
    (next: string | null) => {
      store.set(storeKey, next);
      // Nothing read as one user may be shown to the next.
      queryClient.clear();
      setSubject(next);
    },
    [queryClient, store, storeKey],
  );

  const signIn = useCallback(
    async ({ subject: next = "" }: { subject?: string } = {}) => {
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

  const signOut = useCallback(() => change(null), [change]);

  const value = useMemo<Session>(
    () => ({
      method: DEVELOPMENT_SIGN_IN,
      client,
      status: subject ? "signed-in" : "signed-out",
      subject,
      account: subject,
      api,
      signIn,
      signOut,
      expire: signOut,
      ended: null,
    }),
    [api, client, signIn, signOut, subject],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
