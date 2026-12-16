import type { OidcSignIn, ServerMeta } from "@research/api-client";
import { QueryClient } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { StrictMode } from "react";
import { useLocation } from "react-router";

import { Root } from "../Root";
import { memoryStore, type KeyValueStore } from "../session";
import type { FakeApi } from "./fakeApi";
import type { FakeBridge } from "./fakeBridge";
import { BASE_URL } from "./render";

export function serverMeta(overrides: Partial<ServerMeta> = {}): ServerMeta {
  return {
    service: "research-api",
    version: "0.1.0",
    api_version: "1",
    min_desktop_version: "0.1.0",
    environment: "test",
    sign_in: { mode: "dev" },
    ...overrides,
  };
}

export const OIDC: OidcSignIn = {
  mode: "oidc",
  issuer: "https://login.test/realms/research",
  web_client_id: "research-web",
  desktop_client_id: "research-desktop",
  scopes: ["openid", "profile", "email", "offline_access"],
  audience: "https://api.example",
};

function base64url(value: unknown): string {
  return btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** An unsigned JWT with the given claims; the web app only reads them. */
export function fakeJwt(claims: Record<string, unknown> = {}): string {
  const payload = {
    sub: "alice-sub",
    email: "alice@lab.example",
    exp: Math.floor(Date.now() / 1000) + 3600,
    ...claims,
  };
  return `${base64url({ alg: "RS256", typ: "JWT" })}.${base64url(payload)}.signature`;
}

function LocationProbe() {
  const location = useLocation();
  return (
    <output data-testid="location" hidden>
      {location.pathname + location.search}
    </output>
  );
}

/**
 * Renders the whole app as main.tsx does (StrictMode, server check, session by sign-in method,
 * desktop integration), against a fake API and, for the desktop app, a fake bridge.
 */
export function renderRoot({
  api,
  bridge = null,
  url = "/",
  store = memoryStore(),
}: {
  api: FakeApi;
  bridge?: FakeBridge | null;
  url?: string;
  store?: KeyValueStore;
}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const result = render(
    <StrictMode>
      <Root
        desktop={bridge !== null}
        bridge={bridge}
        apiBaseUrl={bridge ? "" : BASE_URL}
        fetch={api.fetch}
        store={store}
        initialEntries={[url]}
        queryClient={queryClient}
        extra={<LocationProbe />}
      />
    </StrictMode>,
  );
  return { ...result, queryClient, store };
}
