# Observability

| Field | Value |
|---|---|
| Document | Observability |
| Version | 1.0 |
| Date | 2026-12-24 |
| Owner | Platform/SRE |
| Status | Implemented (milestone M11) |
| Related | [Service levels](service-levels.md), [Incident response](incident-response.md), [Runbooks](runbooks/README.md), ADR-015, ADR-016, ADR-033, SEC-OB-1 to SEC-OB-4 |

How the system is watched: what it measures, where that goes, who may see it, how long it is kept, and what must never be in it.

---

## 1. Start it

The stack is optional. Without it, the collector prints what it receives to its own log, as before.

```sh
pnpm monitoring:up      # Prometheus, Tempo, Loki and Grafana, and the services of pnpm services:up
```

Set this in `.env`, then start the API and the worker:

```sh
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
```

Open <http://127.0.0.1:3000> and sign in as `admin` with `GRAFANA_ADMIN_PASSWORD` (`grafana_dev` unless you set it). The first page is "Service levels".

```sh
pnpm monitoring:down    # stops it, keeps what it stored, and resets the collector
```

The stack may use up to 2.2 GB of memory; in a test with little traffic it used about 1 GB. On a slow disk, the first start of Grafana can take many minutes.

| Setting | Read by | Meaning |
|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | API, workers, CLI | Where telemetry is sent. Not set: nothing is sent. |
| `OTEL_SERVICE_NAME` | API, workers | Name of the process. The worker calls itself `research-ingestion-worker` unless another name than the default is set. |
| `RESEARCH_METRICS_INTERVAL_SECONDS` | API, workers | How often metrics are sent (15). |
| `RESEARCH_BACKUP_STATUS_FILE` | API | [Status file of the backups](#backup-status-file). Not set: backups are not watched. |
| `GRAFANA_ADMIN_PASSWORD`, `GRAFANA_PORT` | Compose | Login and local port of Grafana. |
| `GRAFANA_URL`, `RUNBOOK_URL` | Compose | Where the links in the alerts lead. |
| `TRACE_SAMPLE_PERCENT` | Compose | Share of ordinary traces that is kept (100). |

## 2. The path of telemetry

```text
API ─────┐  OTLP/HTTP: traces, metrics, logs
worker ──┼──► OpenTelemetry collector ──► Tempo        traces    7 days
CLI ─────┘         │   ▲                ├─► Loki         logs     14 days
   redacted here   │   └ Qdrant, disk   └◄─ Prometheus  metrics  31 days ──► alert rules
                   │                                                             │
                   └─ default: its own log                         Grafana ◄─────┘
```

- **Redaction happens in the process**, before anything is sent or printed (`backend/app/core/redaction.py`). Nothing after it has to be trusted to do it.
- **The API has no metrics endpoint.** It sends metrics; nobody can fetch them from it.
- **Logs are sent by the processes themselves**, over the same connection. This works for processes in containers and for those started by hand, and it needs no access to the files or the socket of Docker, which Docker Desktop on Windows does not offer in a usable way. The processes also print the same records to their output.
- **Only Grafana can be reached**, on 127.0.0.1, with a login. Prometheus, Tempo and Loki have no login, so they are on a network of their own without a way out.
- PostgreSQL's log is not collected. It quotes rows and parameters.
- The web app and the desktop app send no telemetry. ADR-015 plans it (`packages/telemetry`); it is not built.

## 3. What must not be in it

Paper text, prompts, model outputs, questions, names, addresses of people, keys (SEC-OB-1). This is enforced by lists of what is allowed, not by looking for what is not:

| Kind | What passes |
|---|---|
| Log fields | Names in `LOG_FIELDS`. Others are dropped, and their names are listed in `withheld`. |
| Messages of libraries | The template without its values. |
| Exceptions | Type, place in the code, and codes such as an SQLSTATE. Never the message. |
| Span attributes | Names in `SPAN_ATTRIBUTES`. SQL without literals. No URLs, client addresses or user agents. |
| Metric labels | Values from closed lists in `backend/app/core/metrics.py`. Anything else is counted as `other`. |

`tests/integration/test_observability.py` sends a marker word through uploads, extraction, search, answers, hypotheses, provider errors and database errors, and fails if the word is anywhere in the telemetry.

**Adding a field or an attribute** is a decision: add its name to the list only if its value can never be text that a person or a document wrote. Log messages are constants: `logger.info("ingestion.job_claimed", job_id=...)`. `tests/unit/test_log_calls.py` checks every call.

**Identifiers** (tenant, workspace, paper, job, run) are in traces and logs, never in metric labels (SEC-OB-2).

**There is no debug capture** of prompts or outputs, not even as a setting (SEC-OB-3). What a model was given and what it returned is stored with the run in the database, under the access rules of the tenant. If a capture is ever added, it needs an ADR, a time limit, redaction and its own access control.

## 4. How long it is kept

| Store | Kept | Set in |
|---|---|---|
| Traces (Tempo) | 7 days | `infrastructure/observability/tempo.yaml`, `block_retention` |
| Logs (Loki) | 14 days | `infrastructure/observability/loki.yaml`, `retention_period` |
| Metrics (Prometheus) | 31 days, at most 5 GB | `infrastructure/compose.observability.yaml`, `--storage.tsdb.retention.*` |

Metrics cover the 30 days of the service levels. Logs and traces name tenants and papers, so they are kept no longer than an investigation needs (SEC-OB-4). A test fails when these values change. The audit trail is not telemetry: it is in the database and is kept.

**Sampling.** Every trace with an error is kept, every trace over 5 seconds, and `TRACE_SAMPLE_PERCENT` of the others. A worker may continue a trace long after the request that started it. If that trace was kept, its new parts are too. If not, only parts with an error or over 5 seconds are.

## 5. Metrics

All names, labels and allowed values are declared in `backend/app/core/metrics.py`. The dashboards and alert rules are tested against that list.

| Metrics | What they say |
|---|---|
| `research_http_request_duration_seconds`, `research_http_requests_refused_total` | Requests by route template and status class; requests refused by a limit |
| `research_ingestion_*` | Backlog by state, age of the oldest waiting job, duration and result of stages and jobs |
| `research_outbox_*` | Undelivered events, age of the oldest, duration and result of deliveries |
| `research_retrieval_*` | Duration of searches and of each path, and whether they found something |
| `research_answer_*` | Duration and result of answers and their steps, time to the first event of a stream |
| `research_llm_*` | Calls, tokens, estimated cost and retries by provider |
| `research_db_pool_*`, `research_database_*` | Connections of each process and of the server, size, deadlocks, rollbacks |
| `research_dependency_ready` | Whether database, search index, object storage and, where it is used, the store of the request limits answer |
| `research_worker_*` | Last progress and busy time of each worker |
| `research_tenant_boundary_violations_total`, `research_graph_check_problems` | Rules that must never be broken |
| `research_evaluation_score` | Scores of the `evaluate-*` commands |
| `research_backup_*` | Age and verification of the last backup |

The queue numbers cover all tenants together. The database function `work_queue_statistics()` returns totals only, so the API learns nothing about a single tenant.

The system answers questions with a fixed sequence of steps (ADR-022). There is no LangGraph runtime, so the dashboard of LangGraph runs that ADR-016 asks for shows these steps instead.

### Backup status file

The backup job writes this file at the end of each run. The API reads the path in `RESEARCH_BACKUP_STATUS_FILE`.

```json
{ "last_success_at": "2026-12-24T02:00:11Z", "set_id": "2026-12-24T020000Z", "verified": true }
```

| Field | Meaning |
|---|---|
| `last_success_at` | When the last **complete** backup finished. ISO 8601 **with** time zone. |
| `set_id` | Name of the backup, for people. Not sent as telemetry. |
| `verified` | `true` when it was checked after it was made. |

A failed run leaves `last_success_at` as it was. Write to a temporary file and rename it, so that nobody reads half a file.

| Metric | Value |
|---|---|
| `research_backup_last_success_timestamp_seconds` | `last_success_at` as Unix time |
| `research_backup_verified` | 1 or 0 |
| `research_backup_status_readable` | 0 when the file is missing or not as described here |

### Counting refused requests

Code that refuses a request before doing its work (429, 413 and the like) calls one function:

```python
from app.core.metrics import count_refused

count_refused("rate_limit")  # or concurrency_limit, body_too_large, timeout, origin
```

| Reason | What happened | Answer |
|---|---|---|
| `rate_limit` | More requests than a person, tenant or address may send | 429 |
| `concurrency_limit` | A person or tenant has too much running (429), or the process is full (503) | 429, 503 |
| `body_too_large`, `headers_too_large` | The request is too large | 413, 431 |
| `timeout` | The request arrived too slowly (408), or the handler took too long (504) | 408, 504 |
| `origin` | A page of another website sent the request | 403 |
| `host` | The request was sent to a name the server does not go by | 400 |

A few of each are normal. Many `rate_limit` or `concurrency_limit` from people who only use the app mean that a limit is too low; [Edge security](edge-security.md#change-a-limit) says how to change it.

A new reason is added to `REFUSAL` in `backend/app/core/metrics.py`.

## Dashboards

They are files in `infrastructure/observability/grafana/dashboards` and cannot be changed in Grafana. Change the file; Grafana reads it again within a minute.

| Dashboard | Question it answers |
|---|---|
| Service levels | Do we keep our promises, and if not, what is wrong? Start here. |
| API | Which route fails or is slow? |
| Ingestion | What is waiting, how long does each stage take, what fails? |
| Retrieval | Which search path is slow or finds nothing? |
| Projections and outbox | How far are the search index and the graph behind? |
| Answers | Which step of answering is slow or fails? |
| Model providers | Which provider fails, and what does it cost? |
| Database, search index, disk and backups | Does the storage hold? |
| Workers | Are they alive, and are there enough of them? |
| Evaluation | Did quality get worse after a change? |

The free disk space is that of the disk under the collector's container. On Docker Desktop that is the virtual disk of the Linux machine, not the disk of the computer. On a server, mount the root file system into the collector and set `root_path`.

## From an alert to the cause

1. **Alert → traces.** Open the alert on "Service levels". `runbook_url` explains it. `traces_url` lists the traces that belong to it.
2. **Trace → its parts.** One trace follows a paper from the upload request through every stage of the worker to the delivery to the search index. Red parts failed.
3. **Part → logs.** "Logs for this span" shows the log lines of the whole trace, from all processes.

In Explore you can also go the other way: "Open the trace" beside a log line.

## 6. Who is told

**Nobody yet.** Alerts are shown in Grafana. Which channel they are sent to is a decision for the owner of the deployment. To send them, run an Alertmanager with your receiver on the `telemetry` network, give it a way out, and name it in `infrastructure/observability/prometheus/prometheus.yaml`, where the lines are prepared.

Until then, somebody has to look at "Service levels" every day.

## 7. Before it is used for a hosted deployment

- Set `GRAFANA_ADMIN_PASSWORD`, and connect Grafana to the identity provider so that access is personal and has roles. Whoever may read logs can see which tenant did what.
- Put Grafana behind HTTPS. Do not publish the ports of the collector.
- Choose where alerts go (section 6), and `TRACE_SAMPLE_PERCENT`.
- Decide between this stack and a managed backend (ADR-033). Only the collector's configuration changes.

## 8. Change a rule or a dashboard

1. Change the file. Give a new alert a severity, a summary, a description, a `runbook_url`, a `dashboard_url`, a runbook page and a test in `infrastructure/observability/prometheus/tests`.
2. Run the checks. CI runs the same ones (`.github/workflows/observability.yml`).

   ```sh
   cd backend && uv run pytest tests/unit/test_monitoring_stack.py tests/integration/test_runbooks.py
   ```

   ```sh
   docker run --rm -v "$PWD/infrastructure/observability/prometheus:/work:ro" --entrypoint promtool \
       prom/prometheus:v3.17.0 test rules /work/tests/service-levels.yaml /work/tests/platform.yaml
   ```
