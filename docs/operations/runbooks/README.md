# Runbooks

One page per thing that goes wrong. Every alert links to its page. Each page says what the alert means, what people notice, how to check it, how to fix it, and when to call for help.

If more than one alert fires, start with the one that is highest in this list. The ones below it are often its consequences.

| Alert | Severity | Page |
|---|---|---|
| `TenantBoundaryViolation` | critical | [Suspected cross-tenant leak](suspected-cross-tenant-leak.md) |
| `ApiMissing` | critical | [Nothing is heard from the API](api-missing.md) |
| `DependencyDown`, `RequestLimitsNotShared` | critical, warning | [A dependency is down](dependency-down.md) |
| `DiskAlmostFull`, `DiskFillingUp` | critical, warning | [The disk is filling up](disk-filling-up.md) |
| `DatabaseConnectionsHigh`, `DatabasePoolExhausted` | warning | [Database connections run out](database-connections.md) |
| `ApiErrorsFast`, `ApiErrorsSlow` | critical, warning | [The API answers with errors](api-errors.md) |
| `WorkerMissing`, `WorkerStuck` | critical | [No worker is working](worker-missing.md) |
| `OutboxStalled`, `OutboxDeliveriesFailing`, `OutboxEventsGivenUp` | critical, warning, warning | [Changes do not reach the search index](outbox-stalled.md) |
| `GraphEvidenceBroken` | critical | [Relationships without evidence](graph-evidence-broken.md) |
| `BackupTooOld`, `BackupStatusUnreadable`, `BackupNotVerified` | critical, critical, warning | [The backup is too old](backup-too-old.md) |
| `ModelProviderFailing`, `AnswersFailing` | warning | [A model provider fails](model-provider-failing.md) |
| `IngestionBacklogOld` | warning | [Papers wait to be processed](ingestion-backlog.md) |
| `IngestionFailing` | warning | [Papers fail to be processed](ingestion-failing.md) |
| `ApiSlow`, `RetrievalSlow`, `FirstAnswerEventSlow` | warning | [The service is slow](slow-responses.md) |
| `MonitoringTargetDown`, `TelemetryLost` | warning | [The monitoring itself is broken](monitoring-broken.md) |

No alert can see these. Somebody reports them:

- [A provider key or the master key leaked](leaked-provider-or-master-key.md)
- [An API token leaked](leaked-api-token.md)
- [The updater signing key leaked](leaked-updater-key.md)
- [An account is compromised](compromised-account.md)
- [A malicious document was uploaded](malicious-document.md)

"Critical" means somebody acts now. "Warning" means somebody looks at it today. Who does what in a serious case is in [Incident response](../incident-response.md).

## How to use the commands

Run them from the root of the repository. They are written for the Compose deployment in `infrastructure/compose.yaml`. On another platform, use its own way to show logs, restart a process and open a database console; the SQL and the `pnpm api:cli` commands stay the same.

**Database console.** SQL in these pages goes here:

```sh
docker compose -f infrastructure/compose.yaml exec postgres psql -U research_owner -d research
```

Only the owner of the tables, the role that runs the migrations, sees the rows of all tenants. In the Compose deployment that is `research_owner`. The application's own role, `research_app`, sees no rows here, and that is intended. Start with `BEGIN READ ONLY;` when you only want to look.

**Logs without Loki.**

```sh
docker compose -f infrastructure/compose.yaml --profile app logs --since 30m api ingestion-worker
```

**Is the API ready?**

```sh
curl -s http://127.0.0.1:8000/api/v1/health/ready
```

**Restart a process.** Both can be restarted at any time. A job that a worker was working on is handed back when it stops. After a crash another worker takes it up when its lease ends (`RESEARCH_WORKER_LEASE_SECONDS`, 5 minutes).

```sh
docker compose -f infrastructure/compose.yaml --profile app restart api
docker compose -f infrastructure/compose.yaml --profile app restart ingestion-worker
```

From an alert to its cause: open the alert in Grafana, follow `traces_url` or the link to the dashboard, open a trace, and choose "Logs for this span". See [Observability](../observability.md#from-an-alert-to-the-cause).
