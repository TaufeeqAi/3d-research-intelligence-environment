import type { SignInMethod } from "@research/api-client";
import type { ReactNode } from "react";

import { BrowserOidcSessionProvider } from "./auth/BrowserOidcSession";
import { DesktopOidcSessionProvider } from "./auth/DesktopOidcSession";
import { DevSessionProvider } from "./auth/DevSession";
import type { DesktopBridge } from "./desktop/bridge";
import { browserStore, DEVELOPMENT_SIGN_IN, devSubjectKey, type KeyValueStore } from "./session";

interface SessionProviderProps {
  children: ReactNode;
  /** API origin; empty means same origin. */
  baseUrl: string;
  /** The server's origin, which keys what the desktop app remembers per server. */
  origin?: string;
  /** How the server signs people in (GET /api/v1/meta); development sign-in by default. */
  method?: SignInMethod;
  /** The desktop app's native bridge; null in the browser. */
  bridge?: DesktopBridge | null;
  fetch?: typeof globalThis.fetch;
  store?: KeyValueStore;
}

/**
 * The signed-in person, by the server's sign-in method: development sign-in, OIDC in the
 * browser, or OIDC through the desktop app (ADR-029). Every page uses the same Session.
 */
export function SessionProvider({
  children,
  baseUrl,
  origin,
  method = DEVELOPMENT_SIGN_IN,
  bridge = null,
  fetch,
  store = browserStore,
}: SessionProviderProps) {
  const client = bridge ? "desktop" : "browser";
  if (method.mode === "dev") {
    const storeKey = devSubjectKey(bridge ? (origin ?? baseUrl) : null);
    return (
      <DevSessionProvider
        key={storeKey}
        baseUrl={baseUrl}
        fetch={fetch}
        store={store}
        storeKey={storeKey}
        client={client}
      >
        {children}
      </DevSessionProvider>
    );
  }
  if (bridge) {
    return (
      <DesktopOidcSessionProvider baseUrl={baseUrl} method={method} bridge={bridge} fetch={fetch}>
        {children}
      </DesktopOidcSessionProvider>
    );
  }
  return (
    <BrowserOidcSessionProvider baseUrl={baseUrl} method={method} fetch={fetch}>
      {children}
    </BrowserOidcSessionProvider>
  );
}
