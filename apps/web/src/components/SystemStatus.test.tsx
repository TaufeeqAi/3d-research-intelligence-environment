import { createApiClient } from "@research/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { SystemStatus } from "./SystemStatus";

afterEach(cleanup);

function renderWithResponses(responses: Record<string, { status: number; body: unknown }>) {
  const client = createApiClient({
    baseUrl: "http://api.test",
    fetch: async (input) => {
      const url = new URL(input instanceof Request ? input.url : String(input));
      const match = responses[url.pathname];
      if (!match) throw new TypeError("network error");
      return new Response(JSON.stringify(match.body), {
        status: match.status,
        headers: { "content-type": "application/json" },
      });
    },
  });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <SystemStatus client={client} />
    </QueryClientProvider>,
  );
}

const health = {
  status: 200,
  body: { status: "ok", service: "research-api", version: "0.1.0", environment: "test" },
};

describe("SystemStatus", () => {
  it("shows the API version and each available dependency", async () => {
    renderWithResponses({
      "/api/v1/health": health,
      "/api/v1/health/ready": {
        status: 200,
        body: { status: "ready", checks: { database: "ok" } },
      },
    });

    expect(await screen.findByText("Reachable (v0.1.0, test)")).toBeTruthy();
    expect(await screen.findByText("Available")).toBeTruthy();
    expect(screen.getByText("database")).toBeTruthy();
  });

  it("shows an unavailable dependency reported with a 503", async () => {
    renderWithResponses({
      "/api/v1/health": health,
      "/api/v1/health/ready": {
        status: 503,
        body: { status: "not_ready", checks: { database: "unavailable" } },
      },
    });

    expect(await screen.findByText("Unavailable")).toBeTruthy();
  });

  it("reports an unreachable API", async () => {
    renderWithResponses({});

    expect(await screen.findByText("Unreachable")).toBeTruthy();
    expect(await screen.findByText("Unknown (API unreachable)")).toBeTruthy();
  });
});
