# Nothing is heard from the API

**Alert:** `ApiMissing` (critical)

## What it means

No measurement of the API has arrived for about five minutes. Either no API process is running, or its telemetry does not reach the collector. The API reports the queues, the database and the backups for the whole deployment, so **no other alert about them can fire** until this is solved.

## What people notice

If the API is down: nothing works. If only the telemetry is lost: nothing.

## Check

1. Does the API answer?

   ```sh
   curl -s http://127.0.0.1:8000/api/v1/health
   ```

2. If it does not: is it running, and what did it say last?

   ```sh
   docker compose -f infrastructure/compose.yaml --profile app ps api
   docker compose -f infrastructure/compose.yaml --profile app logs --tail 50 api
   ```

3. If it does: does it know the collector? `OTEL_EXPORTER_OTLP_ENDPOINT` must be set. Its log says when an export failed. Continue with [The monitoring itself is broken](monitoring-broken.md).

## Fix

- The process ended: start it again. If it ends at once, the last log line names the setting or the dependency it cannot do without.
- It started to fail with a release: go back to the previous version.

## Escalate

At once when the API does not stay up.
