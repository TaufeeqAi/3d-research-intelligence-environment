import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { BrowserRouter, HashRouter, MemoryRouter } from "react-router";

import { App } from "./App";
import type { DesktopBridge } from "./desktop/bridge";
import { DesktopContext } from "./desktop/context";
import { DesktopServices } from "./desktop/DesktopServices";
import { DesktopShell } from "./desktop/DesktopShell";
import { DesktopWorkspace } from "./desktop/DesktopWorkspace";
import { ServerGate } from "./server/ServerGate";
import { browserStore, type KeyValueStore } from "./session";
import { SessionProvider } from "./SessionProvider";
import { ThemeProvider } from "./ThemeProvider";

export interface RootProps {
  /** The desktop build: routes live in the URL's hash part (the shell serves the files). */
  desktop?: boolean;
  /** API origin for the browser; empty means same origin. The desktop app asks Rust. */
  apiBaseUrl?: string;
  /** The desktop app's native bridge; null in the browser. */
  bridge?: DesktopBridge | null;
  /** For tests: a fake API, an in-memory store and a starting URL. */
  fetch?: typeof globalThis.fetch;
  store?: KeyValueStore;
  initialEntries?: string[];
  queryClient?: QueryClient;
  /** For tests: rendered inside the router, next to the app. */
  extra?: ReactNode;
}

function AppRouter({
  desktop,
  initialEntries,
  children,
}: {
  desktop: boolean;
  initialEntries?: string[];
  children: ReactNode;
}) {
  if (initialEntries) {
    return <MemoryRouter initialEntries={initialEntries}>{children}</MemoryRouter>;
  }
  return desktop ? <HashRouter>{children}</HashRouter> : <BrowserRouter>{children}</BrowserRouter>;
}

/**
 * The app with everything around it: the server check (desktop.md §1), the session for the
 * server's sign-in method, and the desktop integration. The desktop shell serves the files
 * itself, where only the hash part of a URL is free to change; in a browser the routes are
 * real paths, so links can be shared.
 */
export function Root({
  desktop = false,
  apiBaseUrl = "",
  bridge = null,
  fetch,
  store = browserStore,
  initialEntries,
  queryClient: injected,
  extra,
}: RootProps) {
  const [queryClient] = useState(
    () =>
      injected ??
      new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } }),
  );

  return (
    <ThemeProvider store={store}>
      <QueryClientProvider client={queryClient}>
        <DesktopContext.Provider value={bridge}>
          <DesktopShell>
            <ServerGate baseUrl={apiBaseUrl} fetch={fetch}>
              {(server) => (
                <SessionProvider
                  baseUrl={server.baseUrl}
                  origin={server.origin}
                  method={server.meta.sign_in}
                  bridge={bridge}
                  fetch={fetch}
                  store={store}
                >
                  <DesktopServices>
                    <AppRouter desktop={desktop} initialEntries={initialEntries}>
                      <App />
                      <DesktopWorkspace store={store} />
                      {extra}
                    </AppRouter>
                  </DesktopServices>
                </SessionProvider>
              )}
            </ServerGate>
          </DesktopShell>
        </DesktopContext.Provider>
      </QueryClientProvider>
    </ThemeProvider>
  );
}
