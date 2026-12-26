# The monitoring itself is broken

**Alerts:** `MonitoringTargetDown`, `TelemetryLost` (warnings)

## What it means

`MonitoringTargetDown`: Prometheus gets no numbers from the part it names. `telemetry` stands for the API, the workers and the disk together. `TelemetryLost`: the collector receives traces or logs but cannot store them.

The service itself is not affected. But other alerts may be blind, so do not leave it for tomorrow if `telemetry` or `otel-collector` is named.

## What people notice

Nothing.

## Check

```sh
docker compose -f infrastructure/compose.yaml -f infrastructure/compose.observability.yaml --profile observability ps
docker compose -f infrastructure/compose.yaml -f infrastructure/compose.observability.yaml --profile observability logs --tail 50 otel-collector tempo loki
```

## Fix

- Start the part again: `pnpm monitoring:up`.
- It was stopped for lack of memory (`docker inspect` says `"OOMKilled": true`): raise its `mem_limit`, or keep fewer traces with `TRACE_SAMPLE_PERCENT`.
- Its disk is full: see [The disk is filling up](disk-filling-up.md).
- Nothing arrives at the collector: `OTEL_EXPORTER_OTLP_ENDPOINT` of the API and the workers, then the network between them.

Traces and logs of the gap are lost. The logs of the processes themselves still have them (`docker compose logs`).

## Escalate

When it is still broken the next day.
