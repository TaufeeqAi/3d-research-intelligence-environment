# Suspected cross-tenant leak

**Alert:** `TenantBoundaryViolation` (critical). Or: somebody reports that they see data of another customer.

This is a SEV1 incident until it is shown that nothing was disclosed. Start with [Incident response](../incident-response.md).

## What it means

The backend checks every request against the caller's tenant. Behind that there is a second line: row-level security in the database (`row_level_security`) and the check of file names (`object_storage`). The alert says that the second line had to stop something, so the first has a hole. The refused request disclosed nothing. But nobody knows yet what else that code does. (The search index holds no text; the text of a hit is read from the database, behind the second line.)

## What people notice

With the alert alone: an error on one page. In the worst case: names or papers they do not know.

## Check

1. **Save the evidence first.** Traces are deleted after 7 days, logs after 14. Follow [Preserve the evidence](../incident-response.md#4-preserve-the-evidence).
2. Find the request. In Grafana, Explore, Loki:

   ```logql
   {service_name=~"research-.+"} |= `tenant_boundary.refused`
   ```

   Open its trace. It shows the route, the tenant that asked and the place in the code.

3. What else was asked for in this workspace? The request log has the full path of every request, not the person:

   ```logql
   {service_name="research-api"} |= `<workspace id>`
   ```

4. Is the second line still in place? The first query must return only `alembic_version`, `model_registry`, `prompt_registry` and `schema_registry`, which hold no customer data. The second must return `f` twice.

   ```sql
   SELECT relname FROM pg_class
   WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace AND NOT relrowsecurity;
   ```

   ```sql
   SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'research_app';
   ```

5. Does the API connect as `research_app`? Look at the user name in `RESEARCH_DATABASE_URL`. The owner of the tables is not bound by row-level security.

## Fix

- **Somebody saw foreign data, or you cannot rule it out:** stop the API. Being down is better than leaking.

  ```sh
  docker compose -f infrastructure/compose.yaml --profile app stop api
  ```

- **Only the alert, and the refused request is understood:** the service may stay up. If it started with a release, go back to the previous version.
- Repair the check in the code, with a test that fails without the repair. Look for the same mistake in other places.

## Escalate

At once: to the incident lead and to whoever is responsible for data protection. They decide who has to be told, and by when. Do not contact the customers on your own.
