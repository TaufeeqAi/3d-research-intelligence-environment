# The service is slow

**Alerts:** `ApiSlow`, `RetrievalSlow`, `FirstAnswerEventSlow` (warnings)

## What it means

One request in twenty takes longer than its target: 500 ms to acknowledge a request, 2 s to search, 1 s until the first sign of an answer. The alerts need more than 20 requests in half an hour, so a single slow one does not set them off.

## What people notice

Waiting. Nothing is wrong or lost.

## Check

1. The dashboard behind the alert: is it one route, one search path, or everything?
2. Is the database busy? See "Connections to the database server" on the storage dashboard, and what runs for long:

   ```sql
   SELECT pid, usename, state, now() - query_start AS running, left(query, 80) AS query
   FROM pg_stat_activity
   WHERE backend_type = 'client backend' AND state <> 'idle'
   ORDER BY query_start;
   ```

3. For searches, "Duration by path" says which path is slow. While Qdrant merges segments ("Optimizations running"), searches take longer.
4. Slow requests are always kept as traces. The points on "Latency until the response starts" lead to them.

## Fix

- Many papers are being processed on the same machine: wait, or run fewer workers.
- The graph paths are slow: remove them from `RESEARCH_ROUTED_PATHS` and restart the API.
- The embedding service is slow: searches wait for it. Check it, or see its provider's status page.
- It started with a release: go back to the previous version.

## Escalate

When it lasts a day, or when errors join it.
