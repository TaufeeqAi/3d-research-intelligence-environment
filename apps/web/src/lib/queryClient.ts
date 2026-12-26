import { QueryClient } from "@tanstack/react-query";

import { retryQuery, retryQueryDelay } from "./waiting";

/** How the app loads and keeps what the API answers. */
export function appQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: retryQuery, retryDelay: retryQueryDelay, refetchOnWindowFocus: false },
    },
  });
}
