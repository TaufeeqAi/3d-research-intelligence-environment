import type { ApiClient, ReadinessResponse } from "@research/api-client";
import { Button, Panel, StatusBadge, type StatusTone } from "@research/ui";
import { useQuery } from "@tanstack/react-query";
import {
  Boxes,
  Database,
  HardDrive,
  RefreshCw,
  Search,
  Server,
  Workflow,
  type LucideIcon,
} from "lucide-react";
import type { ReactNode } from "react";

type ReadinessResult = { reachable: true; body: ReadinessResponse } | { reachable: false };

const DEPENDENCY_ICON: Record<string, LucideIcon> = {
  database: Database,
  search_index: Search,
  qdrant: Search,
  object_storage: HardDrive,
  storage: HardDrive,
  redis: Workflow,
  queue: Workflow,
};

function StatusRow({
  icon: Icon,
  name,
  children,
}: {
  icon: LucideIcon;
  name: string;
  children: ReactNode;
}) {
  return (
    <div className="flex items-center gap-3 px-5 py-3">
      <span
        aria-hidden="true"
        className="inline-flex size-8 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-fg-muted"
      >
        <Icon className="size-4" />
      </span>
      <dt className="min-w-0 flex-1 text-[0.8125rem] font-medium text-fg capitalize">
        {name.replaceAll("_", " ")}
      </dt>
      <dd className="m-0 shrink-0">{children}</dd>
    </div>
  );
}

export function SystemStatus({ client }: { client: ApiClient }) {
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
  const checking = health.isFetching || readiness.isFetching;

  return (
    <Panel
      title="System status"
      description="Connection from this client to the research API."
      actions={
        <Button
          size="sm"
          disabled={checking}
          onClick={() => {
            void health.refetch();
            void readiness.refetch();
          }}
        >
          <RefreshCw className={checking ? "animate-spin" : undefined} />
          Check again
        </Button>
      }
      flush
    >
      <dl className="m-0 divide-y divide-border">
        <StatusRow icon={Server} name="API">
          <StatusBadge tone={apiTone}>
            {health.isPending
              ? "Checking"
              : health.isSuccess
                ? `Reachable (v${health.data.version}, ${health.data.environment})`
                : "Unreachable"}
          </StatusBadge>
        </StatusRow>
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
      <StatusRow icon={Boxes} name="Dependencies">
        <StatusBadge tone="pending" />
      </StatusRow>
    );
  }
  if (!result.reachable) {
    return (
      <StatusRow icon={Boxes} name="Dependencies">
        <StatusBadge tone="error">Unknown (API unreachable)</StatusBadge>
      </StatusRow>
    );
  }
  return (
    <>
      {Object.entries(result.body.checks).map(([name, state]) => (
        <StatusRow key={name} icon={DEPENDENCY_ICON[name] ?? Boxes} name={name}>
          <StatusBadge tone={state === "ok" ? "ok" : "error"}>
            {state === "ok" ? "Available" : "Unavailable"}
          </StatusBadge>
        </StatusRow>
      ))}
    </>
  );
}
