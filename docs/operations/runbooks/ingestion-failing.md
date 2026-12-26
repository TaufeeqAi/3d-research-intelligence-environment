# Papers fail to be processed

**Alert:** `IngestionFailing` (warning)

## What it means

At least three papers failed in the last hour, and more than one in five. Files that cannot be read (`invalid_input`) are not counted: those are the uploader's matter.

## What people notice

"Failed" next to their papers, with a reason.

## Check

What fails, and where:

```sql
SELECT failed_stage, failure_class, count(*) AS jobs, max(updated_at) AS last
FROM ingestion_jobs
WHERE state = 'FAILED' AND updated_at > now() - interval '1 day'
GROUP BY 1, 2 ORDER BY jobs DESC;
```

| Class | Usual cause |
|---|---|
| `provider_error`, `timeout` | The model provider. See [A model provider fails](model-provider-failing.md). |
| `budget_exceeded` | Papers longer than `RESEARCH_EXTRACTION_TOKEN_BUDGET` allows. |
| `extraction_schema_violation` | The chosen model does not reply in the requested form. Another model is needed for this task. |
| `parser_error` | The parser broke on these files. Many from one tenant: see [A malicious document was uploaded](malicious-document.md). |
| `internal_error` | An error in the code or in a dependency. Open the trace of a failed job. |

"Failed jobs" on the ingestion dashboard leads to the traces.

## Fix

Remove the cause, then try the papers again. A paper continues at the stage that failed.

- A few papers: "Retry" on the Ingestion page of the workspace.
- All papers of a workspace, as one of its users. This also processes the papers that did not fail, and costs model calls again:

  ```sh
  pnpm api:cli reingest --subject <registered user> --workspace-id <workspace>
  ```

## Escalate

When the class is `internal_error` or `parser_error`: to the developer, with a trace ID. Never send the paper itself.
