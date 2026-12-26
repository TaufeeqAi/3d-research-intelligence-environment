# A provider key or the master key leaked

No alert. Signs: a provider reports use that nobody can explain, the bill rises, or a key was seen in a place where it should not be.

A text that starts with `riat_` is neither: see [An API token leaked](leaked-api-token.md).

Provider keys that organizations store are encrypted. The **master key** (`RESEARCH_CREDENTIALS_KEY`) opens them. It is never in the database. Logs and traces contain neither.

## A provider key leaked

**What it means:** somebody can use the provider at the expense of the owner of the key, and with some providers see what the account did.

1. Make the old key useless **at the provider**, now. Papers and questions fail until there is a new one. That is acceptable.
2. Make a new key at the provider.
3. Store it:
   - A key of an organization: an administrator replaces it in Settings, AI models. It is checked before it is stored.
   - The key of the deployment (`ANTHROPIC_API_KEY`): change it in the environment, then restart the API and the workers.
4. Look at the provider's usage log: since when, and for what was it used?
5. Who changed keys here lately?

   ```sql
   SELECT created_at, tenant_id, actor_id, action, object_id
   FROM audit_events WHERE action LIKE 'provider_credential.%' OR action LIKE 'task_model.%'
   ORDER BY created_at DESC LIMIT 50;
   ```

   An endpoint that nobody knows is a serious sign: papers and questions may have been sent there. Then continue with [An account is compromised](compromised-account.md).

## The master key leaked

**What it means:** whoever has the master key **and** a copy of the database or of a backup can read every stored provider key. With only one of the two they can read nothing.

1. Make a new master key. It is shown once. Put it into the secret store, not into a message.

   ```sh
   pnpm api:cli generate-credentials-key
   ```

2. In the environment of the API and of the workers, set `RESEARCH_CREDENTIALS_KEY` to the new key and `RESEARCH_CREDENTIALS_PREVIOUS_KEYS` to the old one. Restart both.
3. Move the stored keys to the new master key. The command says how many it moved. It is safe to run again.

   ```sh
   pnpm api:cli rewrap-credentials
   ```

4. Remove `RESEARCH_CREDENTIALS_PREVIOUS_KEYS` and restart both again.
5. **This does not help for copies made before.** An old backup can still be opened with the old master key. If anybody could have both, every organization has to replace its provider keys. These are affected:

   ```sql
   SELECT tenant_id, organization_id, provider, label, key_hint
   FROM provider_credentials ORDER BY tenant_id, organization_id;
   ```

6. Find out how it leaked, and close that way before you put the new key there.

## Escalate

A provider key: SEV2. The master key: SEV1, at once, together with the question who has access to backups.
