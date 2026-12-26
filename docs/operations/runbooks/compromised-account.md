# An account is compromised

No alert. Signs: a person reports sign-ins or changes that were not theirs, or the identity provider does.

## What it means

Somebody acts with the rights of that person, or a program does with one of their API tokens. A member of an organization reads and changes its projects. An administrator of an organization can also change model providers, and so send papers and questions to a server of their choice.

## Contain

1. Lock the account here. It takes effect with the next request, whatever token is used: the account is suspended, all its sessions end, and its API tokens are revoked for good. The command says how many.

   ```sh
   pnpm api:cli disable-user --issuer <issuer> --subject <subject>
   ```

   No command line at hand? This locks the account too. It does not revoke its API tokens, which would work again after unlocking, and it is not in the audit trail, so run the command as soon as you can.

   ```sql
   UPDATE users SET status = 'suspended', updated_at = now()
   WHERE issuer = '<issuer>' AND external_subject = '<subject>'
   RETURNING id, tenant_id;
   ```

2. Lock it at the identity provider too, and end all its sessions there. Step 1 makes them useless here; only the provider can keep them from being used elsewhere.
3. If you do not know which account it is, but know the customer, lock the whole tenant: `status = 'suspended'` in `tenants` refuses all its people and their programs. Agree on it with the customer. To make everybody sign in again and end every API token, without locking anybody out:

   ```sh
   pnpm api:cli revoke-all-access --tenant-id <tenant id>
   ```
4. **Only a device was lost, and the account is in order?** Then signing out everywhere is enough: the person does it from any other device (user menu, _Sign out everywhere_), an administrator of the organization on the page _Access and API tokens_, or you:

   ```sh
   pnpm api:cli end-sessions --issuer <issuer> --subject <subject>
   ```

## Check

What the account changed:

```sql
SELECT created_at, workspace_id, action, object_type, object_id, api_token_id, request_id
FROM audit_events WHERE actor_id = '<user id>' ORDER BY created_at DESC LIMIT 200;
```

`api_token_id` is filled when one of the person's API tokens acted, and not the person.

Look for these first:

- `api_token.created`: whoever had the account may have made a token to come back with. Step 1 revoked them all.
- `provider_credential.*` and `task_model.set`: does a task now use an endpoint that nobody knows? Then content may have left the system. See [A provider key or the master key leaked](leaked-provider-or-master-key.md).
- `claim.review_status_changed`, `relationship.reviewed`, `entity.merged`: scientific decisions made in this person's name.

**Reading is not recorded per person.** The audit trail has changes only. The request log shows for 14 days what was asked for in a workspace, not by whom. Assume that everything this account could see was seen.

## Fix

1. The person gets back control of their account at the identity provider: new password, second factor.
2. Reverse the changes that were not theirs, with the person.
3. Unlock. The person signs in anew and makes new API tokens for their programs.

   ```sh
   pnpm api:cli enable-user --issuer <issuer> --subject <subject>
   ```

## Escalate

SEV2. SEV1 for an administrator, or if content left the system. The customer has to be told. The incident lead does that.
