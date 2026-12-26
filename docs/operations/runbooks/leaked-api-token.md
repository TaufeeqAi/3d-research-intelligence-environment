# An API token leaked

No alert. Signs: a secret scanner or a person finds a text that starts with `riat_`, the audit trail shows changes by a token that nobody can explain, or a token was used at a time when its program does not run.

## What it means

Whoever has the token acts for the person who made it, in one organization, within the scopes of the token and that person's present role, until it ends or is revoked. They can read research, and with other scopes add papers, claims and projects. They **cannot** make new tokens, see or change people, provider keys or models, review, export or delete.

## Contain

Do not try the token out. The part between the first and the second `_`, 16 characters, is its lookup id. It is not secret; the rest is. Do not copy the rest into a ticket or a message.

1. **Whose is it?**

   ```sql
   SELECT t.id AS token_id, t.name, t.scopes, t.workspace_id, t.created_at, t.last_used_at,
          t.expires_at, t.revoked_at, u.id AS user_id, u.display_name, u.issuer, u.external_subject
   FROM api_tokens t JOIN users u ON u.id = t.user_id
   WHERE t.lookup_id = '<lookup id>';
   ```

   No row: it is not from this installation, or its tenant was deleted.

2. **Revoke it.** It is refused from the next request on. The person does it under _Access and API tokens_, or an administrator of the organization on the same page. If neither can be reached, revoke every token of that person and end their sessions:

   ```sh
   pnpm api:cli end-sessions --issuer <issuer> --subject <subject> --revoke-api-tokens
   ```

   Does a program need to go on? The person rotates the token and chooses that the old one **stops at once**.

3. Many tokens may have leaked, for example from a CI system that several people used? An administrator turns off API tokens of the organization on that page. Turning them on again brings back every token that was not revoked, so revoke those first.

4. Then remove the token from the place where it was found. The other way round, somebody may still have a copy that works. A token that was in a public repository counts as read, also if it was there for a minute.

## Check

What was changed with it:

```sql
SELECT created_at, workspace_id, action, object_type, object_id, request_id
FROM audit_events WHERE api_token_id = '<token id>' ORDER BY created_at DESC LIMIT 200;
```

`last_used_at` says when it was last used, to about a minute. An `api_token.refused` event after you revoked it means that somebody still tries.

**Reading is not recorded per token.** Assume that everything the token could read was read.

If more than this token was in the same place, a password for example, continue with [An account is compromised](compromised-account.md).

## Fix

1. Reverse the changes that were not the program's, with the person.
2. The person makes a new token: fewer scopes, one workspace, a shorter life, and a better place to keep it ([API tokens](../../development/api-tokens.md#where-to-keep-it)).
3. Let your secret scanner look for `riat_` followed by 16 letters or digits, `_`, and 49 more.

## Escalate

SEV2 if it was used by somebody else, or nobody can rule it out. SEV3 if it was revoked before anybody can have seen it.
