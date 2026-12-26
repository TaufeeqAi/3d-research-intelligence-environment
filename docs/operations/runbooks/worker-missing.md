# No worker is working

**Alerts:** `WorkerMissing`, `WorkerStuck` (critical)

## What it means

`WorkerMissing`: no worker process reports. `WorkerStuck`: a worker is alive, but has finished nothing for 30 minutes. Workers process papers and bring changes to the search index and the graph.

## What people notice

Uploaded papers stay at "Uploaded". New papers are not found by searches. Searches and answers about older papers work.

## Check

```sh
docker compose -f infrastructure/compose.yaml --profile app ps ingestion-worker
docker compose -f infrastructure/compose.yaml --profile app logs --tail 50 ingestion-worker
```

What a stuck worker holds, and until when:

```sql
SELECT id, state, lease_owner, lease_expires_at, attempt_count
FROM ingestion_jobs WHERE lease_owner IS NOT NULL;
```

## Fix

- Start or restart it:

  ```sh
  docker compose -f infrastructure/compose.yaml --profile app up -d ingestion-worker
  docker compose -f infrastructure/compose.yaml --profile app restart ingestion-worker
  ```

- It restarts again and again: the log names the cause. A setting it cannot do without, or memory.
- The same job is there every time: cancel the job in the app, on the page of the paper. Keep its ID for the developer. See also [A malicious document was uploaded](malicious-document.md).

The job of a worker that was killed is taken up again when its lease ends, after at most 15 minutes. Its finished steps are kept.

## Escalate

When a restarted worker stops again.
