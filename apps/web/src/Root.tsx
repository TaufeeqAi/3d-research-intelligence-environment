import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { BrowserRouter, HashRouter } from "react-router";

import { App } from "./App";
import { SessionProvider } from "./SessionProvider";
import { ThemeProvider } from "./ThemeProvider";

/**
 * The app with everything around it. The desktop shell serves the files itself, where only
 * the hash part of a URL is free to change; in a browser the routes are real paths, so links
 * can be shared.
 */
export function Root({
  desktop = false,
  apiBaseUrl = "",
}: {
  desktop?: boolean;
  apiBaseUrl?: string;
}) {
  const [queryClient] = useState(
    () =>
      new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } }),
  );
  const Router = desktop ? HashRouter : BrowserRouter;
  return (
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <SessionProvider baseUrl={apiBaseUrl}>
          <Router>
            <App />
          </Router>
        </SessionProvider>
      </QueryClientProvider>
    </ThemeProvider>
  );
}
