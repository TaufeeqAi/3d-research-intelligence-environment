import { describe, expect, it } from "vitest";

import { createApiClient, type Claim, type Problem, type ReadinessResponse } from "./index";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("createApiClient", () => {
  it("calls the versioned health endpoint on the configured origin", async () => {
    const requested: string[] = [];
    const client = createApiClient({
      baseUrl: "http://api.test",
      fetch: async (input) => {
        requested.push(input instanceof Request ? input.url : String(input));
        return jsonResponse({
          status: "ok",
          service: "research-api",
          version: "0.1.0",
          environment: "test",
        });
      },
    });

    const { data } = await client.GET("/api/v1/health");

    expect(requested).toEqual(["http://api.test/api/v1/health"]);
    expect(data?.service).toBe("research-api");
  });

  it("exposes a 503 readiness body as a typed error", async () => {
    const body: ReadinessResponse = { status: "not_ready", checks: { database: "unavailable" } };
    const client = createApiClient({
      baseUrl: "http://api.test",
      fetch: async () => jsonResponse(body, 503),
    });

    const { data, error, response } = await client.GET("/api/v1/health/ready");

    expect(response.status).toBe(503);
    expect(data).toBeUndefined();
    expect(error).toEqual(body);
  });

  it("signs development requests and types the canonical records", async () => {
    const workspace = "019b0000-0000-7000-8000-000000000001";
    const claim = "019b0000-0000-7000-8000-000000000002";
    const seen: (string | null)[] = [];
    const client = createApiClient({
      baseUrl: "http://api.test",
      devSubject: "alice",
      fetch: async (input) => {
        seen.push(input instanceof Request ? input.headers.get("x-dev-subject") : null);
        const problem: Problem = {
          type: "about:blank",
          title: "Rule violated",
          status: 422,
          detail: "invariant I1: a claim taken from a paper can be accepted only with evidence",
          code: "invariant_violation",
        };
        return jsonResponse(problem, 422);
      },
    });

    const { data, error } = await client.POST(
      "/api/v1/workspaces/{workspace_id}/claims/{claim_id}/reviews",
      {
        params: { path: { workspace_id: workspace, claim_id: claim } },
        body: { to_status: "human_verified" },
      },
    );

    const accepted: Claim["accepted"] | undefined = data?.accepted;
    expect(seen).toEqual(["alice"]);
    expect(accepted).toBeUndefined();
    expect(error?.code).toBe("invariant_violation");
  });
});
