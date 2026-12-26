# Changes do not reach the search index

**Alerts:** `OutboxStalled` (critical), `OutboxDeliveriesFailing`, `OutboxEventsGivenUp` (warning)

## What it means

Every change is written to the database together with an event. Workers deliver the events to the search index, the graph and the community index, normally within seconds. The oldest event has now waited for more than five minutes, or one has been failing for 15 minutes. Nothing is lost: events stay until they are delivered.

`OutboxEventsGivenUp`: eight attempts within about an hour failed for a reason that is not an outage, so nobody tries again. The paper shows as failed in the stage `INDEXING`.

## What people notice

New papers stay at "Indexing" and are not found. Searches and answers rest on an older state. The page of a paper is up to date.

## Check

1. Is `WorkerMissing` or `DependencyDown` firing? Start there. They are the usual causes.
2. Follow the alert's traces link. It shows the deliveries that failed. Open one, then its logs: `error_type` and `exception` name the cause.
3. No failed deliveries? Then nobody is delivering. See [No worker is working](worker-missing.md).
4. What was given up: `pnpm api:cli failed-events`. What is waiting:

   ```sql
   SELECT event_type, count(*) AS events, max(attempts) AS attempts,
          min(created_at) AS oldest, min(available_at) AS next_try, max(last_error) AS error
   FROM outbox_events WHERE processed_at IS NULL AND failed_at IS NULL GROUP BY event_type;
   ```

## Fix

Remove the cause. Typical errors:

| `last_error` | Cause |
|---|---|
| `UnavailableError (dependency_unavailable)` | The worker cannot reach Qdrant or the object storage. Check them, and `RESEARCH_QDRANT_URL` and `RESEARCH_S3_ENDPOINT_URL` **of the worker**: the API may well reach them. Such an event is tried every 30 seconds and never given up. |
| `NotFoundError (not_found)` | A stored file is missing. Was the object storage restored from an older backup than the database, or is the worker set to another storage? |
| Anything else | An error in the code. Escalate with the trace. |

### Deliver now

A failed delivery is tried again after a growing pause of up to an hour. When the cause is gone, this makes the workers try at once:

```sql
UPDATE outbox_events SET available_at = now()
WHERE processed_at IS NULL AND failed_at IS NULL AND available_at > now();
```

The number of waiting events falls within seconds, and the alert ends within a minute or two. An event waits for the earlier ones of the same record, so repair the oldest first.

Events that were given up need to be queued again, when the cause is gone:

```sh
pnpm api:cli failed-events --requeue all
```

Never delete events to end the alert. The search index would miss those changes for good. If an event cannot be delivered, bring the workspace in line instead (`pnpm api:cli reindex` and `pnpm api:cli rebuild-graph`), then let a developer decide about the event.

## Escalate

When the cause is in the code, or after an hour.
