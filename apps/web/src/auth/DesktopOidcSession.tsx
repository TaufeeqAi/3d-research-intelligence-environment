import type { OidcSignIn } from "@research/api-client";
import { toast } from "@research/ui";
import { useQueryClient } from "@tanstack/react-query";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { DesktopError, desktopErrorCode, type DesktopBridge } from "../desktop/bridge";
import {
  mustProveAgain,
  SessionContext,
  type Session,
  type SessionEnd,
  type SessionStatus,
} from "../session";
import { accountLabel, readClaims, type TokenClaims } from "./claims";
import {
  bearerClient,
  NotRegisteredError,
  primeMe,
  probeMe,
  RequestAuth,
  SessionEndedError,
} from "./common";

interface State {
  status: SessionStatus;
  claims: TokenClaims | null;
  ended: SessionEnd | null;
}

interface HeldToken {
  token: string;
  /** Milliseconds since the epoch. */
  expiresAt: number;
}

/** Ask Rust for a fresh token when the held one has less than this left. */
const REFRESH_MARGIN_MS = 30_000;

function hold(token: string | null): HeldToken | null {
  if (!token) return null;
  const exp = readClaims(token).exp;
  return { token, expiresAt: exp ? exp * 1000 : Date.now() + 60_000 };
}

/** The subject that identifies the signed-in person, even when the token omits it. */
function subjectOf(claims: TokenClaims): string {
  return claims.sub ?? "desktop-session";
}

// Refusals after which Rust keeps the session: the provider or the OS credential store cannot
// be used right now (docs/architecture/desktop.md §2).
type TransientReason = "provider_unreachable" | "credential_store_unavailable";

function transientReason(error: unknown): TransientReason | null {
  const code = desktopErrorCode(error);
  return code === "provider_unreachable" || code === "credential_store_unavailable" ? code : null;
}

/**
 * OIDC sign-in in the desktop app (ADR-029): Rust runs the provider's sign-in in the system
 * browser and keeps the refresh token in the OS credential store. The webview only ever holds
 * a short-lived access token, asked for per request.
 */
export function DesktopOidcSessionProvider({
  children,
  baseUrl,
  method,
  bridge,
  fetch,
}: {
  children: ReactNode;
  baseUrl: string;
  method: OidcSignIn;
  bridge: DesktopBridge;
  fetch?: typeof globalThis.fetch;
}) {
  const queryClient = useQueryClient();
  const [state, setState] = useState<State>({ status: "pending", claims: null, ended: null });
  const held = useRef<HeldToken | null>(null);
  const subjectRef = useRef<string | null>(null);
  const settled = useRef(false);
  // Why the last token could not be had while the session is kept in Rust, if it could not.
  const providerDown = useRef<TransientReason | null>(null);
  // One question to Rust at a time, shared by every request that needs a token.
  const asking = useRef<Promise<string | null> | null>(null);

  const apply = useCallback(
    (token: string | null, ended: SessionEnd | null = null) => {
      held.current = hold(token);
      const claims = token ? readClaims(token) : null;
      const subject = claims ? subjectOf(claims) : null;
      if (subject !== subjectRef.current) queryClient.clear();
      subjectRef.current = subject;
      setState({ status: claims ? "signed-in" : "signed-out", claims, ended });
    },
    [queryClient],
  );

  /** Asks Rust for the current token; marks a provider that cannot be reached. */
  const askToken = useCallback((): Promise<string | null> => {
    asking.current ??= (async () => {
      try {
        const token = await bridge.authAccessToken();
        providerDown.current = null;
        return token;
      } catch (error) {
        providerDown.current = transientReason(error);
        return null;
      } finally {
        asking.current = null;
      }
    })();
    return asking.current;
  }, [bridge]);

  // The API refused the session. It ends in this window only: the refresh token stays in Rust
  // until the person signs out or switches servers. A session the server has ended is of no more
  // use, so Rust forgets and revokes it too.
  const end = useCallback(
    (endedByServer: boolean) => {
      if (!held.current && subjectRef.current === null) return;
      settled.current = true;
      if (endedByServer) {
        apply(null, { reason: "ended_by_server" });
        void bridge.authSignOut().catch(() => undefined);
      } else {
        apply(null, { reason: providerDown.current ?? "expired" });
      }
    },
    [apply, bridge],
  );
  const expire = useCallback(() => end(false), [end]);

  useEffect(() => {
    let active = true;
    void askToken().then((token) => {
      if (!active || settled.current) return;
      const down = providerDown.current;
      apply(token, !token && down ? { reason: down } : null);
    });
    return () => {
      active = false;
    };
  }, [apply, askToken]);

  const accessToken = useCallback(async () => {
    const current = held.current;
    if (current && current.expiresAt - Date.now() > REFRESH_MARGIN_MS) return current.token;
    if (subjectRef.current === null) return null;
    const token = await askToken();
    if (token) {
      held.current = hold(token);
      return token;
    }
    // While the provider is away, a token that has not expired yet still works.
    if (providerDown.current && current && current.expiresAt > Date.now()) return current.token;
    held.current = null;
    return null;
  }, [askToken]);

  /** After a 401: asks Rust once more (it refreshes a token it holds for too long). */
  const renew = useCallback(async () => {
    if (subjectRef.current === null) return null;
    const token = await askToken();
    held.current = hold(token);
    return token;
  }, [askToken]);

  const [auth] = useState(() => new RequestAuth());
  useLayoutEffect(() => auth.use(accessToken, end, renew), [accessToken, auth, end, renew]);
  const api = useMemo(() => bearerClient(baseUrl, fetch, auth), [auth, baseUrl, fetch]);

  const again = mustProveAgain(state.ended);
  const signIn = useCallback(async () => {
    const result = await bridge.authSignIn(again);
    const token = await bridge.authAccessToken();
    if (!token) {
      throw new DesktopError("provider_error", "Signing in did not produce a session. Try again.");
    }
    const claims = readClaims(token);
    const account = accountLabel(claims);
    settled.current = true;
    providerDown.current = null;
    try {
      const me = await probeMe(baseUrl, fetch, token, account);
      apply(token);
      primeMe(queryClient, subjectOf(claims), me);
    } catch (error) {
      if (error instanceof NotRegisteredError) {
        await bridge.authSignOut().catch(() => undefined);
        apply(null, { reason: "not_registered", account });
        throw error;
      }
      if (error instanceof SessionEndedError) {
        await bridge.authSignOut().catch(() => undefined);
        apply(null, { reason: "ended_by_server" });
        throw error;
      }
      // Only a 401 ends a session. The API could not check the token just now (it
      // answered 503, or did not answer): keep the session and let the pages show why.
      apply(token);
    }
    if (result.persisted === false) {
      toast.info("You will need to sign in again next time", {
        description:
          "This computer has no credential store the app can use, so the session ends when the app closes.",
      });
    }
  }, [again, apply, baseUrl, bridge, fetch, queryClient]);

  const resume = useCallback(async () => {
    const token = await askToken();
    if (token) {
      settled.current = true;
      apply(token);
    } else if (providerDown.current) {
      throw new DesktopError(
        providerDown.current,
        providerDown.current === "credential_store_unavailable"
          ? "The system keychain still cannot be opened."
          : "The sign-in provider still cannot be reached.",
      );
    } else {
      // The kept session is no longer accepted by the provider: sign in again.
      settled.current = true;
      apply(null);
    }
  }, [apply, askToken]);

  // A second sign-in call or a sign-out cancels a sign-in still waiting for the browser.
  const cancelSignIn = useCallback(() => {
    void bridge.authSignOut().catch(() => undefined);
  }, [bridge]);

  const signOut = useCallback(
    (everywhere = false) => {
      settled.current = true;
      apply(null, everywhere ? { reason: "signed_out_everywhere" } : null);
      void bridge.authSignOut().catch(() => undefined);
    },
    [apply, bridge],
  );

  const { status, claims, ended } = state;
  const value = useMemo<Session>(
    () => ({
      method,
      client: "desktop",
      status,
      subject: claims ? subjectOf(claims) : null,
      account: claims ? accountLabel(claims) : null,
      api,
      signIn,
      signOut,
      expire,
      ended,
      resume,
      cancelSignIn,
    }),
    [api, cancelSignIn, claims, ended, expire, method, resume, signIn, signOut, status],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
