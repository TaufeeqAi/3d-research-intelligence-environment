# ADR-030: Least privilege for the runtime role, and boundary checks at the point of use

| Field | Value |
|---|---|
| ID | ADR-030 |
| Title | Least privilege for the runtime role, and boundary checks at the point of use |
| Status | Proposed |
| Date | 2026-12-24 |
| Deciders | Principal architecture and security architecture (pending approval) |
| Milestone | M11 Security and reliability hardening |

## Context

ADR-017 puts every tenant in one database, one bucket and one vector collection, and separates them with row-level security, key prefixes and filters. The M11 review attacked each of these below the API, as somebody would who had found a flaw in the application above. The rows held. What was left around them did not:

- The runtime role (`research_app`, used by the API and the workers) received every row privilege on every table through the owner's default privileges. It could create tenants and users, make a viewer an administrator, and rewrite the shared prompt, schema and model registries.
- The functions that work across tenants could be called by every role of the database, and some checks that run with the owner's rights gave a different error for a record of another tenant than for none.
- A process connected as the schema owner by mistake worked normally, without any row-level security.
- A model endpoint that a person types was checked when it was saved, by resolving its name once. The provider's SDK resolved the name again for each call and followed redirects. ADR-027 recorded this as an open risk.
- A write to the vector index replaced whatever point had the same identifier, in whichever tenant it was.

They have one thing in common: a decision made in one place was trusted in another.

## Problem

Which rights does the runtime role need, and where must a boundary be checked so that passing the check and using the result cannot come apart?

## Decision

**Database**

- The runtime role must hold only the privileges it uses. `tenants`, `organizations`, `users`, `memberships` and `alembic_version` are read-only for it; who exists is decided by an operator command that connects as the schema owner. The registries without a tenant are add-only.
- A function that runs with the owner's rights (`SECURITY DEFINER`) must be granted by name to the roles that need it and revoked from `PUBLIC`, must pin its search path, and must be declared in `backend/tests/integration/isolation/test_database_role.py`. It must not answer a question about another tenant: a record of another tenant gives the same error as one that does not exist.
- The API must not become ready, and the worker must not start, with a role that is a superuser, may bypass row-level security or owns the tables.

**Outgoing calls to typed endpoints (SEC-PR-7)**

- The address must be checked by the transport that opens the connection. It resolves the name once per request, refuses the request if any answer is not a public address, connects to an address it has checked, and still sends the endpoint's name for the certificate check and the `Host` header.
- It must not follow redirects, must talk to one https origin only, and must not go through a proxy from the environment, which would resolve the name itself.
- A stored key must be sent only to the origin it was stored for. Another origin needs the key typed again.
- `RESEARCH_ALLOW_PRIVATE_MODEL_ENDPOINTS` keeps its meaning and its defaults.

**Vector index**

- A write must carry the tenant and workspace as a condition, like every read and deletion, and must fail when a point of another scope is in its way.

**Tokens**

- The API must refuse a token that says it is anything but an access token (an ID, refresh or logout token), even when it is signed by the provider for the API's audience.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Separate database roles for the API and the workers | The better end state: the API would then lose the functions that lease work of every tenant. It needs a second credential and connection setting in every deployment. The grants are already by name, so it is a change of roles, not of schema. Worth doing when the two are deployed with separate secrets. |
| Force row-level security on the owner too | Migrations and operator commands work across tenants by design and would need a bypass, which is the same exemption under another name. |
| A role per tenant, or a signed tenant setting | Protects against injected SQL that changes `app.tenant_id`. Roles per tenant do not fit connection pooling; a signed setting needs a key inside the database. No statement is built from input today. |
| An egress proxy that filters addresses | Belongs in a hosted deployment as a second layer, and covers other traffic too. It cannot replace the check: self-hosted deployments have none. |
| Put the workspace into the identifier of a vector point | Removes the collision instead of refusing it, but every existing point would have to be written again. |

## Consequences

**Positive**

- A flaw in the API can no longer create an administrator, a tenant or a false prompt lineage.
- DNS rebinding and redirects no longer reach private addresses; the open risk of ADR-027 is closed.
- A new table, function, route or index method fails a test until somebody states who may use it.

**Negative / costs**

- A feature that lets the application manage people or delete tenants must first be granted the right to do so, in a migration that says why.
- Every write of up to 128 index points costs one more request, which counts them.
- Deployments that reach model providers through a proxy cannot use it for typed endpoints; the fixed providers still use it.

## Security implications

This decision is the second line of defence behind the application's own checks. What remains: injected SQL could set `app.tenant_id`, the API's role can still lease events of every tenant, and the public addresses of the deployment itself are not refused as endpoints. The [threat model](../security/threat-model.md) lists these with the rest.

## Operational implications

- A runtime role that is created by hand needs the grants in the [data platform](../architecture/data-platform.md) §3. The migration finds existing runtime roles by their right to add outbox events, so it does not depend on their names.
- `/health/ready` reports the database as not ready when the API is connected with a role that bypasses row-level security. The worker exits with status 1 and logs `worker.database_role_bypasses_row_level_security`.
- The index needs Qdrant 1.16 or later, which introduced conditional writes; the Compose stack uses 1.20.

## Migration implications

Migration 0011 changes privileges and functions only; no row is touched. It is reversible: the downgrade restores the grants and the former functions. Stored endpoints that resolve to private addresses stop working on hosted deployments at the next call, with an error that names the reason.

## Validation criteria

- [x] The runtime role holds exactly the declared privileges, and every table, function, view and sequence of the schema is declared (`backend/tests/integration/isolation/test_database_role.py`).
- [x] The API does not become ready and the worker does not start as the schema owner (same file).
- [x] Private, loopback, link-local, mapped and metadata addresses, rebinding between two requests, redirects and other origins are refused, and a certificate for another name is not accepted (`backend/tests/unit/test_model_endpoint_egress.py`).
- [x] A stored key is not sent to a new address (`backend/tests/integration/test_ai_settings.py`).
- [x] Every method of the vector index is attacked with identifiers of another scope (`backend/tests/unit/test_vector_index_isolation.py`).
- [x] ID, refresh and logout tokens that name the API are refused (`backend/tests/unit/test_oidc_tokens.py`).

## Reconsider when

- the API and the workers get separate credentials, which makes separate roles cheap;
- a customer needs a dedicated database (SEC-TI-9);
- the application starts to manage people itself, for example with invitations.

## Related documents

- [Threat model](../security/threat-model.md)
- [Security requirements and data governance](../security/security-and-data-governance.md), sections 2, 3 and 7
- [Data platform](../architecture/data-platform.md)
- [ADR-017: Enforced tenant-aware boundaries in every data path](0017-enforced-tenant-aware-boundaries.md)
- [ADR-027: Provider keys and a model per task](0027-provider-keys-and-a-model-per-task.md)
- [ADR-029: Desktop connection, sign-in and updates](0029-desktop-connection-sign-in-and-updates.md)
