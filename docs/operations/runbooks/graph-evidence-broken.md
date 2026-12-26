# Relationships without evidence

**Alert:** `GraphEvidenceBroken` (critical)

## What it means

`check-graph` found relationships whose evidence does not lead to a place in a paper. Every relationship must have one. Answers and the research map may show something that nobody can check.

The alert counts the worst check of the last day. It ends a day after the last bad check, so it stays for a while after the repair.

## What people notice

A link of the map or an answer whose source does not open.

## Check

The metric does not say which workspace it was. List them, then check each. `problems` names the relationships.

```sql
SELECT tenant_id, id AS workspace_id, name FROM workspaces ORDER BY created_at;
```

```sh
pnpm api:cli check-graph --tenant-id <tenant> --workspace-id <workspace>
```

## Fix

1. Build the graph again from the records, and check it again:

   ```sh
   pnpm api:cli rebuild-graph --tenant-id <tenant> --workspace-id <workspace>
   pnpm api:cli check-graph --tenant-id <tenant> --workspace-id <workspace>
   ```

2. Still there? Then the records themselves are damaged. Keep the output, and do not delete anything.

## Escalate

When the rebuild did not help: to the developer and to whoever is responsible for the scientific data. Tell the users of the workspace which papers are affected.
