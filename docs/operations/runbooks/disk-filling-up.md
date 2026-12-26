# The disk is filling up

**Alerts:** `DiskFillingUp` (warning, less than 15% free), `DiskAlmostFull` (critical, less than 5% free)

## What it means

The disk that holds the data is running out. A full disk stops PostgreSQL, and with it the whole service.

On Docker Desktop this is the virtual disk of the Linux machine that runs the containers, not the disk of the computer. Look at both.

## What people notice

Nothing, until uploads and changes fail.

## Check

```sh
docker system df
docker compose -f infrastructure/compose.yaml exec postgres df -h /var/lib/postgresql
```

The largest tables:

```sql
SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) AS size
FROM pg_class WHERE relkind = 'r' ORDER BY pg_total_relation_size(oid) DESC LIMIT 10;
```

Write-ahead log that is kept for a backup or a replica that no longer fetches it:

```sql
SELECT pg_size_pretty(sum(size)) AS wal FROM pg_ls_waldir();
SELECT slot_name, active, restart_lsn FROM pg_replication_slots;
```

## Fix

In this order:

1. Make the disk larger, if you can. It is the only fix without a risk.
2. Remove images and build caches that are not in use: `docker image prune` and `docker builder prune`. Both ask first. **Never** run `docker volume prune` or `docker system prune --volumes`: they delete data.
3. Stop the monitoring stack (`pnpm monitoring:down`) and shorten its retention. It uses up to 5 GB for metrics; traces and logs come on top.
4. Write-ahead log is the cause: repair the backup or the replica. Never delete files in the data directory by hand.

## Escalate

At once for `DiskAlmostFull` when the disk cannot be made larger.
