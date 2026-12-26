import type { OidcSignIn } from "@research/api-client";
import { useQueryClient } from "@tanstack/react-query";
import type { User } from "oidc-client-ts";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  mustProveAgain,
  safeNext,
  SessionContext,
  type Session,
  type SessionEnd,
  type SessionStatus,
  type SignInOptions,
} from "../session";
import {
  bearerClient,
  NotRegisteredError,
  primeMe,
  probeMe,
  RequestAuth,
  SessionEndedError,
} from "./common";
import { createUserManager } from "./oidcBrowser";

interface State {
  status: SessionStatus;
  user: User | null;
  ended: SessionEnd | null;
}

function subjectOf(user: User): string {
  return user.profile.sub;
}

function accountOf(user: User): string | null {
  return user.profile.email ?? user.profile.preferred_username ?? null;
}

function nextOf(state: unknown): string | undefined {
  if (typeof state === "object" && state !== null && "next" in state) {
    const { next } = state as { next: unknown };
    return typeof next === "string" ? next : undefined;
  }
  return undefined;
}

/** OAuth errors meaning the provider no longer accepts the session: sign in again. */
const GRANT_GONE = new Set([
  "invalid_grant",
  "login_required",
  "interaction_required",
  "consent_required",
  "invalid_client",
  "unauthorized_client",
]);

/**
 * True when the provider refused the session itself (an OAuth error response such as
 * invalid_grant), not when it could not be reached or did not answer in time.
 */
function grantGone(error: unknown): boolean {
  if (typeof error !== "object" || error === null || !("error" in error)) return false;
  const code = (error as { error: unknown }).error;
  return typeof code === "string" && GRANT_GONE.has(code);
}

/** The access token has expired and the provider cannot be reached to renew it. */
class ProviderUnreachableError extends Error {
  constructor() {
    super(
      "The sign-in provider cannot be reached to renew your session. Check your connection and try again.",
    );
    this.name = "ProviderUnreachableError";
  }
}

/**
 * OIDC sign-in in the browser (ADR-029): the authorization code flow with PKCE through the
 * provider's own page, tokens in session storage, bearer tokens on every API call.
 */
export function BrowserOidcSessionProvider({
  children,
  baseUrl,
  method,
  fetch,
}: {
  children: ReactNode;
  baseUrl: string;
  method: OidcSignIn;
  fetch?: typeof globalThis.fetch;
}) {
  const queryClient = useQueryClient();
  const manager = useMemo(() => createUserManager(method, window.location.origin), [method]);
  const [state, setState] = useState<State>({ status: "pending", user: null, ended: null });
  const userRef = useRef<User | null>(null);
  const subjectRef = useRef<string | null>(null);
  // Set once anything decided the session, so a slower restore cannot undo it.
  const settled = useRef(false);
  // A sign-in callback in progress: the provider's "user loaded" event waits for its check.
  const completing = useRef(false);
  const completion = useRef<Promise<string> | null>(null);
  const refreshing = useRef<Promise<User | null> | null>(null);

  const apply = useCallback(
    (user: User | null, ended: SessionEnd | null = null) => {
      const subject = user ? subjectOf(user) : null;
      // Nothing read as one person may be shown to the next.
      if (subject !== subjectRef.current) queryClient.clear();
      subjectRef.current = subject;
      userRef.current = user;
      setState({ status: user ? "signed-in" : "signed-out", user, ended });
    },
    [queryClient],
  );

  /**
   * Renews the tokens with the refresh token. Every caller (requests, start-up, the expiry
   * timer) shares one refresh at a time: the provider rotates refresh tokens, so a second
   * refresh with the same token would be refused and end the session.
   */
  const refresh = useCallback((): Promise<User | null> => {
    refreshing.current ??= manager.signinSilent().finally(() => {
      refreshing.current = null;
    });
    return refreshing.current;
  }, [manager]);

  const end = useCallback(
    (endedByServer: boolean) => {
      if (!userRef.current) return;
      settled.current = true;
      void manager.removeUser();
      apply(null, { reason: endedByServer ? "ended_by_server" : "expired" });
    },
    [apply, manager],
  );
  const expire = useCallback(() => end(false), [end]);
  const expireRef = useRef(expire);
  useLayoutEffect(() => {
    expireRef.current = expire;
  }, [expire]);

  /** A stored session, renewed with its refresh token when the access token has expired. */
  const restore = useCallback(async (): Promise<User | null> => {
    const user = await manager.getUser();
    if (!user) return null;
    if (!user.expired) return user;
    if (!user.refresh_token) {
      await manager.removeUser();
      return null;
    }
    try {
      return (await refresh()) ?? user;
    } catch (error) {
      if (grantGone(error)) {
        await manager.removeUser();
        return null;
      }
      // The provider did not answer: keep the session and renew it when a request needs it.
      return user;
    }
  }, [manager, refresh]);

  useEffect(() => {
    let active = true;
    restore().then(
      (user) => {
        if (active && !settled.current && !completing.current) apply(user);
      },
      () => {
        if (active && !settled.current && !completing.current) apply(null);
      },
    );
    const stops = [
      manager.events.addUserLoaded((user) => {
        // Renewed tokens for the same person; a new sign-in is applied once it is checked.
        if (!completing.current && userRef.current) apply(user);
      }),
      // Renew shortly before the access token expires. A refusal ends the session; when the
      // provider does not answer, the next request that needs a token tries again.
      manager.events.addAccessTokenExpiring(() => {
        if (!userRef.current?.refresh_token) return;
        refresh().catch((error: unknown) => {
          if (grantGone(error)) expireRef.current();
        });
      }),
    ];
    return () => {
      active = false;
      for (const stop of stops) stop();
    };
  }, [apply, manager, refresh, restore]);

  const accessToken = useCallback(async () => {
    const user = userRef.current;
    if (!user) return null;
    if (!user.expired) return user.access_token;
    if (!user.refresh_token) return null;
    let renewed: User | null;
    try {
      renewed = await refresh();
    } catch (error) {
      if (grantGone(error)) {
        expireRef.current();
        return null;
      }
      // Not sent with a token the API would refuse: the session stays, the page says why.
      throw new ProviderUnreachableError();
    }
    if (renewed && userRef.current && subjectOf(renewed) === subjectOf(userRef.current)) {
      userRef.current = renewed;
    }
    return renewed && !renewed.expired ? renewed.access_token : null;
  }, [refresh]);

  const [auth] = useState(() => new RequestAuth());
  useLayoutEffect(() => auth.use(accessToken, end), [accessToken, auth, end]);
  const api = useMemo(() => bearerClient(baseUrl, fetch, auth), [auth, baseUrl, fetch]);

  const again = mustProveAgain(state.ended);
  const signIn = useCallback(
    async ({ next }: SignInOptions = {}) => {
      await manager.signinRedirect({
        state: { next: safeNext(next) },
        ...(again ? { prompt: "login" } : {}),
      });
    },
    [again, manager],
  );

  const signOut = useCallback(
    (everywhere = false) => {
      const user = userRef.current;
      settled.current = true;
      apply(null, everywhere ? { reason: "signed_out_everywhere" } : null);
      void (async () => {
        try {
          const metadata = await manager.metadataService.getMetadata();
          if (user?.refresh_token && metadata.revocation_endpoint) {
            await manager.revokeTokens(["refresh_token"]);
          }
          await manager.removeUser();
          if (metadata.end_session_endpoint) {
            await manager.signoutRedirect({ id_token_hint: user?.id_token });
          }
        } catch {
          // The local session is over either way.
          await manager.removeUser().catch(() => undefined);
        }
      })();
    },
    [apply, manager],
  );

  const completeSignIn = useCallback(() => {
    // Once per page: React may run the callback page's effect twice.
    completion.current ??= (async () => {
      completing.current = true;
      try {
        let user: User;
        try {
          user = await manager.signinRedirectCallback(window.location.href);
        } catch (error) {
          await manager.removeUser().catch(() => undefined);
          settled.current = true;
          apply(null);
          throw error;
        }
        settled.current = true;
        try {
          const me = await probeMe(baseUrl, fetch, user.access_token, accountOf(user));
          apply(user);
          primeMe(queryClient, subjectOf(user), me);
        } catch (error) {
          if (error instanceof NotRegisteredError) {
            await manager.removeUser().catch(() => undefined);
            apply(null, { reason: "not_registered", account: error.account });
            throw error;
          }
          if (error instanceof SessionEndedError) {
            await manager.removeUser().catch(() => undefined);
            apply(null, { reason: "ended_by_server" });
            throw error;
          }
          // Only a 401 ends a session. The API could not check the token just now (it
          // answered 503, or did not answer): keep the session and let the pages show why.
          apply(user);
        }
        return safeNext(nextOf(user.state));
      } finally {
        completing.current = false;
      }
    })();
    return completion.current;
  }, [apply, baseUrl, fetch, manager, queryClient]);

  const { status, user, ended } = state;
  const value = useMemo<Session>(
    () => ({
      method,
      client: "browser",
      status,
      subject: user ? subjectOf(user) : null,
      account: user ? accountOf(user) : null,
      api,
      signIn,
      signOut,
      expire,
      ended,
      completeSignIn,
    }),
    [api, completeSignIn, ended, expire, method, signIn, signOut, status, user],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
