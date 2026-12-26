# ADR-035: Give programs narrow tokens of their own, and keep one time per person that ends their sessions

| Field | Value |
|---|---|
| ID | ADR-035 |
| Title | Personal API tokens for programs, and ending sessions on the server |
| Status | Proposed |
| Date | 2026-12-24 |
| Deciders | Project owner, architecture |
| Milestone | M11 Enterprise release candidate |

## Context

The API signs people in through an OpenID provider and accepts its access tokens, which live for minutes ([ADR-029](0029-desktop-connection-sign-in-and-updates.md)). Two requirements of [Security and data governance](../security/security-and-data-governance.md) were open:

- **SEC-ID-4**: programs need tokens that are scoped, expire, can be revoked and are rotated. Without them a person puts a password or a refresh token into a script, which gives the script everything the person may do, for as long as the provider allows.
- **SEC-ID-5**: signing out ends the session at the provider. An access token that was issued before goes on working here until it expires, and nobody can sign out a lost device from another one.

Roles are held per organization and read from the database for every request ([ADR-017](0017-enforced-tenant-aware-boundaries.md), [ADR-030](0030-least-privilege-and-checks-at-the-point-of-use.md)).

## Problem

How does a program get access that is smaller than its owner's, ends by itself, and can be taken away at once? And how does a person, or an administrator, end every session now rather than when the tokens expire?

## Decision

### API tokens

1. **A token acts for one person, in one organization.** A signed-in person creates it with a name, one or more scopes, an end, and optionally one workspace it is limited to. It has no identity of its own: what it does is done by the person, and the audit trail names the token beside them.
2. **Scopes only narrow.** What a token may do is, for every request, the part of the person's _present_ role that its scopes cover. Whoever loses a role, an account, a tenant or a workspace loses it for their programs at the same moment. Nothing about a role is copied into the token.
3. **Four scopes, and a list of what is allowed.** `read`, `write_library`, `write_claims` and `manage_projects`. A permission that is added to the system later is closed to programs until somebody adds it to the list in the code and in the database constraint. Left out on purpose:
   - tokens, sessions and people: a stolen token must not be able to make itself permanent;
   - provider keys, the choice of models, export and deletion: it must not spend or redirect the organization's keys, or take or destroy everything;
   - reviews: _human verified_ has to mean that a person looked ([Evidence policy](../research/evidence-and-citation-policy.md)).

   Whole groups of routes (access, AI settings, export and deletion) refuse every token before the service is asked, also where reading them needs no more than `read`.
4. **Form.** `riat_<lookup id>_<secret><checksum>`, letters and digits. The prefix lets secret scanners and people recognise a leaked token. The lookup id (16 characters) finds the record, is not secret and is shown in lists. The secret has 43 random characters of 62, a little more than 256 bits, from the operating system's generator. The checksum (6 characters, CRC-32) is no protection: a mistyped or cut token is refused without a question to the database.
5. **Only a plain SHA-256 of the token is stored**, and compared in constant time. A slow, salted hash such as Argon2id protects a secret that a person chose, by making each guess expensive. There is nothing to guess here: at 10^12 attempts per second, 256 random bits take longer than the age of the universe by many orders of magnitude, and no two tokens are the same, so a salt separates nothing. A slow hash would cost every single request that time, and would let anybody occupy the server with wrong tokens. The hash covers the whole token with its lookup id, so a hash copied to another record opens nothing.
6. **Shown once.** The answer to _create_ and _rotate_ holds the token and is marked `no-store`. Nothing else ever holds it: not the database, a log, a trace, an audit or outbox event, or the web app after the dialog closes.
7. **Always an end.** At most `RESEARCH_API_TOKEN_MAX_DAYS` days (90 by default, never more than 365), chosen when it is created. A person has at most 25 active tokens.
8. **Rotation** gives the same token a new secret and a new end. The old secret works for a chosen overlap, one day by default and at most seven days, so that a program can be changed without a gap. With an overlap of 0 it stops at once, which is right when it leaked. The old secret never outlives the end it was given, and rotating twice stops the oldest at once.
9. **Revocation is immediate and final.** Every request looks the token up. A trigger refuses to bring a revoked token back. Its owner can revoke it, and an administrator of the organization can see and revoke every token for the organization, or turn tokens off for all of it. Turning off revokes nothing: when it is turned on again, tokens that have not ended work again.
10. **Two kinds of credential, never mixed.** In both sign-in modes a bearer credential that starts with `riat_` is checked as an API token and as nothing else. It never reaches the check of the provider's tokens, and those never reach this one.
11. **The lookup crosses tenants, once.** The tenant is unknown until the token is found. `resolve_api_token(lookup id)` runs with the owner's rights and returns one record with its hashes, its person's present role and the reason why it would be refused. The backend says that reason only to a caller whose secret matched; everybody else hears that the token is not valid.
12. **What is recorded.** `api_token.created`, `.rotated`, `.revoked`, and `.refused` when a dead token is still used, at most once an hour for each token. `organization.api_tokens_changed` for the switch. Every audit event says whether the person or one of their tokens acted. The last use is written at most once a minute.

### Sessions

13. **One time per person.** `users.sessions_valid_from`. A provider token whose session began earlier is refused with `401` and the code `session_ended`. The time is read by the query that finds the person anyway, so it costs no extra question.
14. **Who can set it, and which way.** The person (_Sign out everywhere_), an administrator of an organization the person belongs to, or an operator. The function `end_user_sessions` sets it to the present, never to a chosen time and never back. Ending sessions can revoke the person's API tokens too, if asked; an administrator revokes only those of their own organization.
15. **When a session began** is the `auth_time` of the token, or its time of issue when that is earlier or `auth_time` is missing. A renewed token keeps its `auth_time`, so a refresh token from before does not lead around the end. The web and desktop apps ask the provider with `prompt=login` after a session was ended, because the browser may still be signed in there and would get the same session again.
16. **No tolerance for clocks.** The comparison is exact. In doubt, a person signs in once more. This differs from the tolerance for expiry (`RESEARCH_OIDC_CLOCK_SKEW_SECONDS`) on purpose: there a mistake refuses good tokens, here it would accept ended ones.
    - The provider's clock is behind by _n_ seconds: somebody who signs in again within _n_ seconds is refused and has to try again.
    - The provider's clock is ahead by _n_ seconds: a session that began in the last _n_ seconds before the end survives it. Its access token ends by itself after minutes, but a renewed one works too. Keep the clocks together (NTP).
    - `auth_time` has whole seconds: a sign-in within the same second as the end is refused.
17. **What stays with the provider.** Idle and absolute limits, passwords, second factors, and its own browser and refresh sessions. This server ends what those sessions can do _here_. An administrator who wants to lock somebody out disables the account there and here.
18. **Closing an account** for an operator: `disable-user` suspends the account, ends its sessions and revokes its tokens for good, in one step. `enable-user` opens it again; the tokens do not come back.

### After a restore

19. A backup does not know what was ended after it was made. A restored database would accept tokens that were revoked since, and sessions that were ended since. **A restore therefore ends every session and revokes every API token**, for all tenants (`revoke-all-access`), before it reports success. People sign in once more, and programs need new tokens. Accounts that were closed, and roles that were taken away, after the backup come back with it and have to be closed again by hand; the restore guide says so.
20. **Hashes in a backup** are of random values with more than 256 bits. Whoever reads one can neither sign in with it nor find the token it belongs to. Names of tokens, their owners, scopes and times are readable in it, like the rest of the database.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Signed tokens (JWT) that carry their scopes | Cannot be revoked without a list that every request reads, which is the lookup we have; a role that changed would live on in the token |
| Client credentials at the identity provider (a service account per program) | Needs an administrator of the provider for every script, and has no person to answer for it. Wins for integrations of a whole organization; it can be added beside this, as registered users with a role |
| Argon2id or bcrypt for the stored hash | See decision 5 |
| HMAC with a server key ("pepper") instead of a plain hash | Protects against an attacker who can write a hash into the database but not read the key. That attacker can change roles as well. Costs one more key to keep, rotate and restore |
| Tokens that act for the organization instead of a person | Nobody would be responsible for what one does, and it would survive the person who made it |
| A finer scope for each route | Nobody chooses well from forty checkboxes. Four that match the permissions of the roles can be checked against the same rules |
| Letting tokens review, export or manage workspaces | See decision 3. Export for a program is a likely wish; it would need its own scope, a short life and probably a second person |
| A list of ended sessions or tokens (`sid`, `jti`) | Grows with every sign-out and needs clean-up; the provider would have to tell us every session. One time per person answers the question people ask: "end all of them" |
| Back-channel logout (OpenID Connect) | Tells the server about a sign-out at the provider as it happens. Worth adding when providers of customers support it: it can set the same time |
| Asking the provider about every token (introspection) | One network call per request, and an outage of the provider stops everything |
| Ending the sessions of a tenant or organization in the product | An operator can do it with `revoke-all-access --tenant-id`. Wins when a customer asks to do it themselves |

## Consequences

**Positive**

- A script holds something that can do little, for a limited time, and can be replaced without changing the person's account.
- Somebody who lost a laptop signs it out from any other device, at once.
- One place, `permissions_in`, decides for people and programs alike. A new route is closed to programs unless a test says otherwise.

**Negative / costs**

- One lookup by a unique index for each request of a program, and a short write once a minute.
- A provider that sends no `auth_time` in access tokens weakens decision 15: a renewed token then looks like a new sign-in, and the refresh session has to be ended at the provider.
- After every restore all programs need new tokens. This is work at a bad moment; the alternative is not knowing which revoked tokens work again.
- What a program writes is recorded as written by its person. Claims and conflicts it adds start as _proposed_ and wait for a review like any other, and the audit trail names the token.
- A person can still create a token with all their reading rights and lose it. The prefix, the short default life and the administrator's switch limit this, and do not prevent it.

## Security implications

- **A stolen token** reads and writes what its scopes and its person's role allow in one organization, or one workspace, until it ends or is revoked. It cannot create, list, rotate or revoke tokens, end sessions, see or change people, provider keys or model choices, review, export or delete.
- **Somebody with the runtime role's password** can call `resolve_api_token` with a lookup id and gets hashes, which do not open anything. They can insert a token for a person of a tenant, with the scopes and the lifetime that the constraints allow: the same trust that row-level security places in the application's `app.tenant_id` (ADR-017). They cannot widen an existing token, bring a revoked one back, delete one, or move the time of a session back.
- An unknown lookup id and a wrong secret get the same answer. The time they take differs by the comparison of a hash, which tells an attacker at most that a lookup id exists; it is shown in lists and opens nothing.
- API tokens are not limited in how often they can be used by this decision; the general limits of the API apply.
- The secret is not shown in the interface again, and the web app keeps no copy of it. While the dialog is open, a script that runs in the page could read it, like everything else on the page.
- Development sign-in (`X-Dev-Subject`) has no sessions, so ending them has no effect on it. It is refused in staging and production.

## Operational implications

- One setting, `RESEARCH_API_TOKEN_MAX_DAYS`. Making it smaller limits new and rotated tokens, not existing ones.
- Commands: `disable-user`, `enable-user`, `end-sessions` and `revoke-all-access` ([compromised account](../operations/runbooks/compromised-account.md), [leaked API token](../operations/runbooks/leaked-api-token.md)).
- Refused tokens are logged as `auth.api_token_refused` with a reason and never with the token. `rotated` or `revoked` over days is a program somebody forgot, or somebody who found an old token.
- The clocks of the server and of the provider must be kept together.

## Migration implications

Revision 0014 adds the tables `api_tokens` and `api_token_settings`, the column `users.sessions_valid_from`, the column `audit_events.api_token_id`, and two functions; it re-creates `resolve_principal` with one more column. A process of the earlier version goes on working with the new schema. The downgrade removes all of it, and with it every token.

A new scope needs a migration for the constraint `ck_api_tokens_scopes_allowed` as well as the list in the code.

## Validation criteria

- [x] Scopes only narrow the present role, for every route and every role (`tests/integration/isolation/test_every_route_with_a_token.py`, `tests/unit/domain/test_api_tokens.py`).
- [x] A role taken away, a closed account, tenant or workspace, a revocation and the organization's switch act on the next request (`tests/integration/test_api_tokens.py`).
- [x] The text of a token is in no table, log record, span, problem document or outbox event (`test_the_text_of_a_token_is_stored_nowhere`, `test_tokens_stay_out_of_logs_traces_answers_and_events`).
- [x] The database refuses other scopes, longer lives, changed tokens and revived ones, also to the runtime role (`tests/integration/test_api_tokens.py`, `tests/integration/isolation/test_database_role.py`).
- [x] A session from before the end is refused, also when it is renewed; a new sign-in works (`tests/unit/test_oidc_tokens.py`, `tests/integration/test_sessions.py`, and once by hand with Keycloak 26.8).
- [x] After a restore, a token that was revoked after the backup is refused (`tests/integration/test_access_operator.py`: `test_what_was_ended_after_the_backup_stays_ended_after_the_restore`).
- [x] The web app shows a token once and keeps no copy; an ended session is not renewed (`apps/web/src/test/access.test.tsx`, `browserSignIn.test.tsx`, `desktopSignIn.test.tsx`).

## Reconsider when

- An organization runs integrations that no single person should own: add service accounts.
- A customer's provider sends no `auth_time`, or supports back-channel logout.
- A program needs more than the four scopes for a real use, or the write of the last use shows up among the slow statements.

## Related documents

- [API tokens: how to use them](../development/api-tokens.md)
- [Security and data governance](../security/security-and-data-governance.md)
- [Data platform](../architecture/data-platform.md)
- [Backup and restore](../operations/backup-and-restore.md)
- [ADR-029: Desktop connection, sign-in and updates](0029-desktop-connection-sign-in-and-updates.md)
- [ADR-030: Least privilege and checks at the point of use](0030-least-privilege-and-checks-at-the-point-of-use.md)
