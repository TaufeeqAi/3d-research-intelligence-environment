# A model provider fails

**Alerts:** `ModelProviderFailing`, `AnswersFailing` (warnings)

## What it means

`ModelProviderFailing`: a provider failed or did not answer more than one call in four. `AnswersFailing`: more than one question in ten failed, which usually has the same cause.

The system never falls back to another model by itself, because that would change how results were made without anybody knowing (ADR-027).

## What people notice

Questions end with an error that names the provider. Papers fail at extraction or verification. Built-in rules and other providers keep working.

## Check

1. The "Model providers" dashboard: which provider, which task? Is it errors, or timeouts?
2. Follow the traces link and open the logs. `status=401` or `403` is a key that was refused, `429` a limit that was reached, `5xx` a fault of the provider.
3. The provider's own status page.
4. Is one organization affected or all? Each may use a key of its own:

   ```sql
   SELECT organization_id, provider, label, key_hint, status, checked_at
   FROM provider_credentials ORDER BY checked_at DESC;
   ```

5. `AnswersFailing` without `ModelProviderFailing`: look at the search index. See [Changes do not reach the search index](outbox-stalled.md) and [A dependency is down](dependency-down.md).

## Fix

- Key refused: an administrator of the organization checks or replaces it in Settings, AI models. A key of the deployment (`ANTHROPIC_API_KEY`) is changed in the environment of the API and the workers, which are then restarted.
- Limit reached: wait, raise it with the provider, or run fewer workers.
- The provider is down: wait, or let administrators choose another provider for the affected tasks. Tell them that results will come from another model.

Then retry failed papers ([Papers fail to be processed](ingestion-failing.md)).

## Escalate

When keys of several organizations are refused at the same time. See [A provider key or the master key leaked](leaked-provider-or-master-key.md).
