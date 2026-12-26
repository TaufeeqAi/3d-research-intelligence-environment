# Service levels

| Field | Value |
|---|---|
| Document | Service levels |
| Version | 1.0 |
| Date | 2026-12-24 |
| Owner | Platform/SRE |
| Status | Provisional targets for the beta (ADR-016). Measured since milestone M11 |
| Related | [Observability](observability.md), [Metric definitions](../research/metric-definitions.md), [Runbooks](runbooks/README.md) |

What the service promises, how it is measured, and when somebody is told that the promise is being missed. The rules are in `infrastructure/observability/prometheus/rules/service-levels.yaml`.

---

## 1. Targets

| Service level | Target | Measured as | Alert |
|---|---|---|---|
| Availability | 99.5% over 30 days | Share of API requests that did not end with a 5xx status | `ApiErrorsFast`, `ApiErrorsSlow` |
| Acknowledgement | p95 at most 500 ms | Time until the response starts, for requests that only read or accept something | `ApiSlow` |
| Retrieval | p95 at most 2 s | Duration of a search, all paths and their fusion, without writing an answer | `RetrievalSlow` |
| First answer event | p95 at most 1 s | Time from a streamed question to the first event that is sent back | `FirstAnswerEventSlow` |

Latencies are taken over the last 30 minutes. They come from histograms, so they are estimates between two bucket limits; the targets are bucket limits, so "met" or "missed" is exact.

**Not counted:**

- The two health routes. A load balancer asks them all day, and a dependency that is down has its own alert.
- For the acknowledgement: requests that do their work before they reply, such as uploads, searches, answers, analyses and the check of a provider key. Their work is measured instead.
- 4xx answers. The request was wrong or refused. Requests refused by a limit are counted on their own (`research_http_requests_refused_total`).

**What the numbers do not see:** a request that never reaches the API, for example when the network or the proxy is down, or no API process runs. `ApiMissing` covers the last case. A check from outside is needed for the others, and there is none yet.

## 2. The error allowance

99.5% leaves 0.5% of the requests of 30 days for errors: at a steady load, as many as in 3.6 hours of complete failure. The dashboard "Service levels" shows how much is left.

| Alert | Errors | The allowance would last | Severity |
|---|---|---|---|
| `ApiErrorsFast` | More than 7.2% in the last hour and in the last 5 minutes | 2 days | critical |
| `ApiErrorsSlow` | More than 3% in the last 6 hours and in the last 30 minutes | 5 days | warning |

The shorter window ends the alert soon after the errors stop. Both alerts need more than 5 failed requests, and the latency alerts more than 20 requests in half an hour. With less traffic than that, a percentage says nothing.

When the allowance is used up: no new features are released until it recovers; what caused the errors goes first. The owner may decide otherwise. The decision is written down.

## 3. Rules without an allowance

These must hold always. One case is an incident.

| Rule | Alert |
|---|---|
| No request crosses a tenant boundary, not even one that is stopped | `TenantBoundaryViolation` |
| Every relationship in the graph leads to its place in a paper (when `check-graph` runs) | `GraphEvidenceBroken` |
| There is a complete backup of the last 26 hours | `BackupTooOld` |
| Changes reach the search index within 5 minutes | `OutboxStalled` |

ADR-016 also asks for a regular check in production that every accepted item leads to its place in a paper. The graph check covers relationships and runs when somebody starts it. A scheduled check of claims and results does not exist yet.

## 4. Review

Look at the targets again after the first three months with real users. They are provisional: chosen before there was any traffic.
