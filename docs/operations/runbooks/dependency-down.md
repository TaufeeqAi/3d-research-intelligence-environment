# A dependency is down

**Alerts:** `DependencyDown` (critical), which names the dependency, and `RequestLimitsNotShared` (warning) for the store of the request limits.

## What it means

The API has not reached the database, the search index or the object storage for two minutes, or the store of its request limits (Redis) for five.

## What people notice

| Dependency | Effect |
|---|---|
| `database` | Nothing works. Nothing is lost that was confirmed before. |
| `search_index` | Searches and questions fail. New papers are processed, but wait at "Indexing". Everything else works. |
| `object_storage` | Papers can be neither uploaded nor opened. Searches and answers work. |
| `limit_store` | Usually nothing. Each API process counts requests for itself and allows a quarter of every limit, so somebody who works very fast may be asked to wait. Not urgent, but the protection against floods is weaker. |

## Check

```sh
curl -s http://127.0.0.1:8000/api/v1/health/ready
docker compose -f infrastructure/compose.yaml ps postgres qdrant object-storage redis
docker compose -f infrastructure/compose.yaml logs --tail 50 postgres
```

Then look at the disk: a full disk stops all three. See [The disk is filling up](disk-filling-up.md).

## Fix

- Start the service that has stopped: `docker compose -f infrastructure/compose.yaml up -d --wait postgres` (or `qdrant`, `object-storage`, `redis`). The API and the workers connect again by themselves.
- The service runs but is not reached: check the address and the password in the settings of the API, then the network.
- Its data is damaged:
  - The **search index** can be built again from the database. Start an empty Qdrant, then run this for each workspace:

    ```sh
    pnpm api:cli reindex --tenant-id <tenant> --workspace-id <workspace> --rebuild
    ```

  - **Redis** holds nothing that has to be kept. Start an empty one; everybody begins with full limits ([Edge security](../edge-security.md#when-redis-is-lost)).

  - The **database** and the **object storage** cannot. Restore them from a backup, and treat it as a SEV1 incident.

After the search index is back, waiting changes are delivered within an hour. To deliver them now, see [Changes do not reach the search index](outbox-stalled.md#deliver-now).

## Escalate

At once for a database that does not start, and before any restore.
