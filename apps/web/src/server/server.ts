import { createApiClient, type ServerMeta } from "@research/api-client";
import { createContext, useContext } from "react";

import type { AppInfo, DesktopBridge } from "../desktop/bridge";
import { ApiError, errorMessage, unwrap } from "../lib/api";
import { compareVersions, SUPPORTED_API_VERSIONS } from "./versions";

/** The server the app talks to, once it is known to be usable. */
export interface ServerInfo {
  /** What API calls are made against; empty means the page's own origin. */
  baseUrl: string;
  /** The server's origin, for people to read and to key remembered settings. */
  origin: string;
  meta: ServerMeta;
  /** The desktop app's own version and platform; null in the browser. */
  app: AppInfo | null;
}

export type ServerCheck =
  | { kind: "connect"; current: string | null; problem: string | null }
  | { kind: "unreachable"; origin: string; detail: string }
  | { kind: "unsupported"; origin: string; meta: ServerMeta }
  | { kind: "outdated"; origin: string; meta: ServerMeta; app: AppInfo }
  | { kind: "ready"; server: ServerInfo };

export const ServerContext = createContext<ServerInfo | null>(null);

/** The server in use; null before it is known (or outside the gate, in tests). */
export function useServer(): ServerInfo | null {
  return useContext(ServerContext);
}

function looksLikeMeta(value: unknown): value is ServerMeta {
  if (typeof value !== "object" || value === null) return false;
  const meta = value as Partial<ServerMeta>;
  return (
    typeof meta.api_version === "string" &&
    typeof meta.min_desktop_version === "string" &&
    typeof meta.sign_in === "object" &&
    meta.sign_in !== null
  );
}

async function readMeta(
  baseUrl: string,
  fetch: typeof globalThis.fetch | undefined,
  origin: string,
): Promise<ServerMeta | string> {
  try {
    const meta: unknown = await unwrap(
      createApiClient({ baseUrl, fetch }).GET("/api/v1/meta", { cache: "no-store" }),
    );
    if (!looksLikeMeta(meta)) {
      return `${origin} answered, but not as a Research Intelligence server.`;
    }
    return meta;
  } catch (error) {
    if (error instanceof ApiError) {
      if (error.retryAfter !== null) return `${origin} is busy. ${errorMessage(error)}`;
      return error.status === 404
        ? `${origin} answered, but not as a Research Intelligence server.`
        : `${origin} answered with status ${error.status}.`;
    }
    return `No answer from ${origin}. Check the address and your network connection.`;
  }
}

/**
 * Finds the server and checks that this app can work with it (desktop.md §1): in the desktop
 * app the stored address, in the browser the page's own API; then its API major version and
 * the oldest desktop version it supports.
 */
export async function checkServer({
  bridge,
  baseUrl,
  fetch,
}: {
  bridge: DesktopBridge | null;
  baseUrl: string;
  fetch?: typeof globalThis.fetch;
}): Promise<ServerCheck> {
  let origin = baseUrl || window.location.origin;
  let app: AppInfo | null = null;
  if (bridge) {
    let stored: { origin: string } | null;
    try {
      [stored, app] = await Promise.all([bridge.serverGet(), bridge.appInfo()]);
    } catch (error) {
      return {
        kind: "connect",
        current: null,
        problem: error instanceof Error ? error.message : "The server setting could not be read.",
      };
    }
    if (!stored) return { kind: "connect", current: null, problem: null };
    origin = stored.origin;
    baseUrl = stored.origin;
  }

  const meta = await readMeta(baseUrl, fetch, origin);
  if (typeof meta === "string") return { kind: "unreachable", origin, detail: meta };
  if (!SUPPORTED_API_VERSIONS.includes(meta.api_version)) {
    return { kind: "unsupported", origin, meta };
  }
  if (app && compareVersions(app.version, meta.min_desktop_version) < 0) {
    return { kind: "outdated", origin, meta, app };
  }
  return { kind: "ready", server: { baseUrl, origin, meta, app } };
}
