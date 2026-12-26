# ADR-033: Self-hosted monitoring stack, enforced redaction and no debug capture

| Field | Value |
|---|---|
| ID | ADR-033 |
| Title | Self-hosted monitoring stack, enforced redaction and no debug capture |
| Status | Proposed |
| Date | 2026-12-24 |
| Deciders | Principal architecture (pending approval), product owner |
| Milestone | M11 Security and reliability hardening |

## Context

ADR-015 chose OpenTelemetry, and ADR-016 chose Prometheus, Tempo, Loki and Grafana behind the collector. ADR-016 left one decision to a later ADR: run these four services, or send the same data to a managed backend. Until M11 only the API was traced, nothing was measured, no log left its process, and the rule that telemetry holds no content (SEC-OB-1) rested on people being careful.

There is no hosted deployment and no operations team yet. The system runs on developers' machines, among them Windows with Docker Desktop, and may be self-hosted by others.

## Problem

Where does telemetry go in M11, how is it ensured that no content gets into it, and how do logs get to a central place on every platform the project supports?

## Decision

**Where it goes**

- The repository contains the self-hosted stack as an optional Compose profile, `observability`. The default services work without it, with the collector's debug exporter.
- A hosted deployment **may** use a managed backend instead. The processes send only OTLP to the collector, so the choice is made in the collector's configuration, never in the code. The product owner decides before the first hosted deployment.
- Alert rules are Prometheus rules in files, tested with `promtool`, not alerts made by hand in Grafana. Dashboards are provisioned files.
- Only Grafana is published, on the loopback address, with a login. Prometheus, Tempo and Loki have no login and must stay on an internal network.
- Sending alerts to people is not set up. It needs a channel that the owner chooses.

**What it contains**

- Redaction must happen inside the process, at the last step before a record is printed or exported, by allowlists of log fields, span attributes and metric label values. Adding a name to a list is the review that ADR-015 asks for.
- Exceptions are reported by type, place and codes, never by message. Messages of libraries are reduced to their template.
- Metric labels are closed sets that the code enforces. Any other value is recorded as `other`.
- **There is no debug capture of prompts or outputs** (SEC-OB-3), not even as an option. The content of a run is already stored with the run in the database, under the access rules of its tenant.

**How it gets there**

- Processes push metrics, traces and logs over OTLP. The API has no metrics endpoint.
- Logs are exported by the application itself, not read from container files or the Docker socket.
- A trace continues over asynchronous work: the W3C `traceparent` is stored with the job and in the payload of the outbox event.
- The totals of the queues over all tenants come from a `SECURITY DEFINER` function that returns only counts and ages (migration 0013). The application's role gets no other view across tenants.

**How long it is kept**

- Traces 7 days, logs 14 days, metrics 31 days (SEC-OB-4). A test pins these values.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| A managed backend from the start | Less to run, and alerting to people is included. But there is no hosted deployment to watch, telemetry would leave the machine of every self-hoster, and a provider that receives tenant identifiers needs a review first (SEC-PR-1). Wins when the service is hosted and nobody has time to run four stateful services. |
| Alerts in Grafana | One place to look. But the rules could not be tested with `promtool` and would depend on Grafana's database. |
| Reading container logs (Promtail, Alloy, or the Docker logging driver) | Needs the files or the socket of Docker. That does not work in a usable way on Docker Desktop for Windows, misses processes started by hand, and gives a container root-like access to the host. |
| A metrics endpoint on the API | One more thing to protect on a public service, and it does not work for short-lived commands. |
| Redaction in the collector | Too late: a wrong configuration, or a process that sends elsewhere, would leak. The processes also print their logs. |
| Looking for forbidden content (patterns) | Cannot recognise a sentence from a paper. |
| Debug capture with a switch and a time limit | A switch gets left on. Nobody has needed it yet: the stored run answers the same questions. |
| Queue numbers from a role that bypasses row-level security | The API or a second process would hold a credential that can read every tenant. |

## Consequences

**Positive**

- One command starts everything on a developer's machine. The same rules and dashboards serve a server later.
- A renamed metric, a missing runbook or a rule that never fires fails a test.
- A new log line cannot leak content by accident. The worst case is a field marked as withheld.

**Negative / costs**

- Exception messages are missing where they would help. Whoever investigates has the type, the place in the code and the codes.
- Four more images to keep up to date, and up to 2.2 GB of memory while they run.
- The configuration is for one machine: no replication, and the stores are not backed up. Losing them loses history, not data.
- Telemetry of the web and desktop apps, which ADR-015 plans, is not built.

## Security implications

Traces and logs name tenants, workspaces and papers. Whoever may open Grafana can see which tenant did what. Before a hosted deployment, Grafana must use the identity provider, so that access is personal. The stores have no login; publishing their ports would open them to everybody who can reach the machine.

The new database function runs with the rights of its owner. It takes no arguments, has a fixed `search_path`, and returns only names from the code, counts and ages. Like the functions that hand out work (ADR-021), it can be called by every role that may connect to the database, which are the application and the owner.

## Operational implications

[Observability](../operations/observability.md), [Service levels](../operations/service-levels.md), [Incident response](../operations/incident-response.md) and the [runbooks](../operations/runbooks/README.md) describe the daily work. Alerts watch the monitoring itself, but nothing outside watches whether Grafana and Prometheus run at all.

## Migration implications

Nothing changes for a deployment that does not set `OTEL_EXPORTER_OTLP_ENDPOINT`, except that log lines lose free text. Moving to a managed backend means replacing the exporters in `infrastructure/otel/collector.observability.yaml`, translating the rules, and connecting the runbook links again. Going back is the same step in reverse.

## Validation criteria

- [x] A marker word that is in the uploaded papers, the searches, the questions, the hypotheses, the provider's replies and the errors is in no exported log, span or metric (`test_nothing_anybody_wrote_is_in_any_telemetry`).
- [x] One trace goes from the upload request to the delivery to the search index (`test_one_trace_follows_a_paper_from_its_upload_to_the_index`).
- [x] Every alert has a runbook, a dashboard and a rule test, and every query uses metrics that the code declares (`tests/unit/test_monitoring_stack.py`, `promtool test rules`).
- [x] Prometheus, Tempo and Loki are not published, and Grafana asks for a login (`test_only_grafana_can_be_reached_and_it_asks_for_a_login`; seen live as a 401 on 24 December 2026).
- [ ] The workflow `.github/workflows/observability.yml` passes on GitHub.
- [ ] A hosted deployment sends its alerts to a person, shown by a test alert.

## Reconsider when

The service is hosted, running the stack takes more than half a day a month, or one machine can no longer hold 31 days of metrics.

## Related documents

- ADR-015, ADR-016, ADR-018, ADR-022
- [Security and Data Governance](../security/security-and-data-governance.md)
- [Observability](../operations/observability.md)
