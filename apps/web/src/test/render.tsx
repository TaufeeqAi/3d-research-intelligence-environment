import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";

import { App } from "../App";
import { memoryStore } from "../session";
import { SessionProvider } from "../SessionProvider";
import type { FakeApi } from "./fakeApi";

export const BASE_URL = "http://api.test";

function LocationProbe() {
  const location = useLocation();
  return (
    <output data-testid="location" hidden>
      {location.pathname + location.search}
    </output>
  );
}

/** Renders the whole app at a URL, signed in as "alice", against a fake API. */
export function renderApp(
  url: string,
  api: FakeApi,
  {
    subject = "alice",
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  }: { subject?: string | null; queryClient?: QueryClient } = {},
) {
  const store = memoryStore(subject ? { "ri.devSubject": subject } : {});
  const result = render(
    <QueryClientProvider client={queryClient}>
      <SessionProvider baseUrl={BASE_URL} fetch={api.fetch} store={store}>
        <MemoryRouter initialEntries={[url]}>
          <App />
          <LocationProbe />
        </MemoryRouter>
      </SessionProvider>
    </QueryClientProvider>,
  );
  return { ...result, queryClient, store };
}

/** The app's current path and query. */
export function currentLocation(): string {
  return document.querySelector('[data-testid="location"]')?.textContent ?? "";
}
