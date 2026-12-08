import type { ApiClient, ReadinessResponse } from "@research/api-client";
import { Panel, StatusBadge, type StatusTone } from "@research/ui";
import { useQuery } from "@tanstack/react-query";

import { api } from "../api";

type ReadinessResult = { reachable: true; body: ReadinessResponse } | { reachable: false };

export function SystemStatus({ client = api }: { client?: ApiClient }) {
  const health = useQuery({
    queryKey: ["system", "health"],
    queryFn: async () => {
      const { data, error } = await client.GET("/api/v1/health");
      if (error || !data) throw new Error("API did not answer");
      return data;
    },
  });

  const readiness = useQuery({
    queryKey: ["system", "readiness"],
    queryFn: async (): Promise<ReadinessResult> => {
      try {
        // A 503 still carries a readiness report, returned as `error` by the client.
        const { data, error } = await client.GET("/api/v1/health/ready");
        const body = data ?? error;
        return body ? { reachable: true, body } : { reachable: false };
      } catch {
        return { reachable: false };
      }
    },
  });

  const apiTone: StatusTone = health.isPending ? "pending" : health.isSuccess ? "ok" : "error";

  return (
    <Panel title="System status" description="Connection from this client to the research API.">
      <dl className="status-list">
        <div>
          <dt>API</dt>
          <dd>
            <StatusBadge tone={apiTone}>
              {health.isPending
                ? "Checking"
                : health.isSuccess
                  ? `Reachable (v${health.data.version}, ${health.data.environment})`
                  : "Unreachable"}
            </StatusBadge>
          </dd>
        </div>
        <ReadinessRows result={readiness.data} pending={readiness.isPending} />
      </dl>
    </Panel>
  );
}

function ReadinessRows({
  result,
  pending,
}: {
  result: ReadinessResult | undefined;
  pending: boolean;
}) {
  if (pending || !result) {
    return (
      <div>
        <dt>Dependencies</dt>
        <dd>
          <StatusBadge tone="pending" />
        </dd>
      </div>
    );
  }
  if (!result.reachable) {
    return (
      <div>
        <dt>Dependencies</dt>
        <dd>
          <StatusBadge tone="error">Unknown (API unreachable)</StatusBadge>
        </dd>
      </div>
    );
  }
  return (
    <>
      {Object.entries(result.body.checks).map(([name, state]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>
            <StatusBadge tone={state === "ok" ? "ok" : "error"}>
              {state === "ok" ? "Available" : "Unavailable"}
            </StatusBadge>
          </dd>
        </div>
      ))}
    </>
  );
}
