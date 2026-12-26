# Papers wait to be processed

**Alert:** `IngestionBacklogOld` (warning)

## What it means

A paper that a worker could take has been waiting for more than 30 minutes. The workers do not keep up, or do not take jobs.

## What people notice

Papers stay queued for a long time. Everything else works.

## Check

1. Is `WorkerMissing` firing? Then see [No worker is working](worker-missing.md).
2. How much is waiting, and who sent it:

   ```sql
   SELECT tenant_id, workspace_id, state, count(*) AS jobs, min(created_at) AS oldest
   FROM ingestion_jobs
   WHERE state NOT IN ('COMPLETED', 'FAILED', 'CANCELLED', 'NEEDS_REVIEW')
   GROUP BY 1, 2, 3 ORDER BY jobs DESC;
   ```

3. "Stage duration" on the ingestion dashboard: is one stage slower than usual? `EXTRACTING` and `VERIFYING` wait for the model provider.

## Fix

- A large import: tell the person how long it will take, or start more workers. Any number can run side by side:

  ```sh
  docker compose -f infrastructure/compose.yaml --profile app up -d --scale ingestion-worker=3 ingestion-worker
  ```

  Each worker needs memory and database connections. Watch "Connections to the database server".

- The model provider is slow: see [A model provider fails](model-provider-failing.md).

## Escalate

When the backlog still grows with more workers.
