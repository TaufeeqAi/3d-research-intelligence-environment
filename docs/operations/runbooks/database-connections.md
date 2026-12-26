# Database connections run out

**Alerts:** `DatabaseConnectionsHigh`, `DatabasePoolExhausted` (warnings)

## What it means

`DatabaseConnectionsHigh`: the database server has more than 80% of its connections in use, by all clients together. `DatabasePoolExhausted`: one process uses more than 90% of the connections it may open.

## What people notice

Nothing yet. Then everything becomes slow, and then fails.

## Check

Who holds connections, and for how long:

```sql
SELECT usename, client_addr, state, count(*) AS connections, max(now() - state_change) AS longest
FROM pg_stat_activity WHERE backend_type = 'client backend'
GROUP BY 1, 2, 3 ORDER BY connections DESC;
```

Transactions that were opened and forgotten:

```sql
SELECT pid, usename, now() - xact_start AS open_for, left(query, 80) AS last_query
FROM pg_stat_activity
WHERE state = 'idle in transaction' AND xact_start < now() - interval '5 minutes';
```

## Fix

- More API processes or workers than before: run fewer, or raise `max_connections` of the server (it restarts). Each process opens at most `RESEARCH_DATABASE_POOL_SIZE` + 10.
- A forgotten transaction: end it. Its work is rolled back.

  ```sql
  SELECT pg_terminate_backend(<pid>);
  ```

- One process holds everything: keep the output of the queries above for the developer, then restart that process.

## Escalate

When it comes back after a restart. Something does not give connections back.
