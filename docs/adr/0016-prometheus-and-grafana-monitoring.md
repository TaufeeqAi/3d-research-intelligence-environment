# ADR-016: Prometheus, Grafana, Loki and Tempo for monitoring

| Field | Value |
|---|---|
| ID | ADR-016 |
| Title | Prometheus, Grafana, Loki and Tempo for monitoring |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M1 (local stack optional), M11 Security and reliability hardening |

## Context

OpenTelemetry (ADR-015) produces metrics, traces and logs. They need storage, dashboards, correlation and alerting. Provisional SLOs include beta API availability of 99.5%, standard retrieval p95 ≤ 2 s, API acknowledgement p95 ≤ 500 ms and research SSE first event p95 ≤ 1 s. The team is small, so operating cost matters.

## Problem

Which backends store and display telemetry, and when are they introduced?

## Decision

- Target stack: **Prometheus** (metrics), **Tempo** (traces), **Loki** (logs) and **Grafana** (dashboards, correlation and alerting), fed by the OpenTelemetry Collector.
- In local development the stack is **optional** (a Compose profile); console exporters are enough for M1.
- Required dashboards by M11: API (rate, errors, p50/p95/p99), ingestion (backlog, stage durations, failure rates by class), retrieval (latency, empty-result rate), projection lag (outbox age), LangGraph runs (duration, retries, interrupts, failed nodes), LLM usage (tokens, estimated cost, timeouts), PostgreSQL and Qdrant health, worker saturation and queue age, evaluation regressions.
- Alerts are tied to SLOs and to critical invariants (for example, any accepted item failing locator resolution in the production invariant check).
- Metric naming and cardinality follow ADR-015.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| One managed observability backend fed by OpenTelemetry (launch-plan choice) | Avoids running four stateful services; usually faster to set up. Preferred if the team has no SRE capacity, or if hosted deployment starts before M11. Because instrumentation is OpenTelemetry, switching is an exporter change. |
| Elastic stack | Capable; heavier to operate; no specific advantage for this workload. |
| No central monitoring until production | Defects in ingestion and projection lag would go unseen during alpha. |

## Consequences

**Positive**

- Open-source, self-hostable stack with no per-seat or per-volume vendor pricing.
- Traces, logs and metrics correlated in one UI.

**Negative / costs**

- Four extra services to deploy, secure, upgrade and back up.
- Retention and storage sizing must be planned.

## Security implications

Dashboards and log queries are behind authentication with role-based access. Log retention and redaction follow the data governance policy. Telemetry endpoints are not publicly exposed.

## Operational implications

Each component has resource limits and its own health alerts. Retention defaults are documented (e.g. shorter for debug-level logs). Runbooks link to the relevant dashboards.

## Migration implications

Introduce progressively: console exporters (M1) → local Compose profile (M3–M4) → staging and production stack or managed backend (M11). The decision between self-hosted and managed is confirmed by a follow-up ADR before M11 if cost or capacity favours managed.

## Validation criteria

- [x] Each SLO in the charter has a dashboard panel and an alert rule (`test_every_service_level_has_a_panel_and_an_alert`; the rules are tested with `promtool`).
- [ ] From an alert, an operator can reach the related trace and logs in under three navigation steps (runbook test). M11: the trace is reached in two steps and its logs in the third, measured through Grafana's API on 24 December 2026.
- [ ] An induced outbox stall raises a projection-lag alert in staging. M11: shown on a local machine on 24 December 2026, firing after seven minutes and ending after the repair; there is no staging yet.

## Reconsider when

Operating the stack costs more (time or money) than a managed backend with equal capability, or SRE capacity is not available.

## Related documents

- ADR-015
- [Architecture Charter](../architecture/architecture-charter.md)
