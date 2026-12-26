# A malicious document was uploaded

No alert of its own. Signs: `IngestionFailing` with `parser_error` or `timeout`, a worker that restarts again and again, or answers that contain orders, advertising or links from a paper.

## What it means

Uploaded files are not trusted. Two kinds are dangerous:

- **A file that attacks the parser.** The parser runs in a process of its own, without secrets and without network, with limits on time, memory and output (ADR-020). The usual result is a failed job.
- **A text that gives orders to the model.** Models are given paper text as data, and what they return must be found word for word in the paper. Such a text can still appear in an answer as a quotation.

## Contain

1. Stop the job: "Cancel" on the Ingestion page of the workspace.
2. The paper is already processed: remove it from the projects that use it. Searches and answers of a project use only its own papers.
3. Several files from one account: lock the account. See [An account is compromised](compromised-account.md).

## Check

Who uploaded it, and is the same file somewhere else? `sha256` identifies it without opening it.

```sql
SELECT a.sha256, a.tenant_id, a.workspace_id, a.paper_version_id, a.byte_size, a.origin_url,
       a.created_by, a.created_at
FROM document_assets a JOIN ingestion_jobs j ON j.asset_id = a.id
WHERE j.id = '<job id>';
```

```sql
SELECT tenant_id, workspace_id, paper_version_id, created_by, created_at
FROM document_assets WHERE sha256 = '<sha256>';
```

Did it get further than the parser?

- The log of the worker around that time: errors outside `ingestion.stage_failed`, or a restart.
- Connections from the worker to addresses you do not know, in the log of the firewall.

**Do not open the file on your own computer**, and do not send it by mail. Whoever has to look at it uses a machine made for that.

## Fix

- It broke the parser: report it to the makers of the parser library (`pdfminer.six`) without the file, unless its owner agrees. Update the library. Add a harmless file with the same effect to the tests.
- It did break out: that is a SEV1 incident. Stop the workers, replace their machine, and change every secret they had: the password of the database, the key of the object storage, the keys of the providers and the master key.

  ```sh
  docker compose -f infrastructure/compose.yaml --profile app stop ingestion-worker
  ```

## Escalate

SEV3 for a file that only failed. SEV1 as soon as anything suggests that it did more.
