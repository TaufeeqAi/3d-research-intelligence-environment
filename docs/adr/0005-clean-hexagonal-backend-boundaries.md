# ADR-005: Clean / hexagonal architecture at backend module boundaries

| Field | Value |
|---|---|
| ID | ADR-005 |
| Title | Clean / hexagonal architecture at backend module boundaries |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M1 Engineering foundation |

## Context

Scientific rules (what makes a claim accepted, when a hypothesis may be accepted, how conditions affect comparability) must hold no matter which framework calls them: an HTTP handler, a LangGraph node, a worker job or a test. Several infrastructure choices are explicitly reversible (Qdrant, the graph engine, LangGraph, the parser, the LLM provider). If business rules depend on those libraries, reversing a choice means rewriting the rules.

## Problem

How do we keep scientific logic independent of frameworks and infrastructure?

## Decision

Backend code is layered as `domain → application → infrastructure / api / agents`, with dependencies pointing inward only:

- **`domain/`**: entities, value objects (e.g. `ConditionSet`), status rules and invariants from the [Scientific Ontology](../research/scientific-ontology.md) §6, and repository / service **ports** (interfaces). It **must not** import FastAPI, SQLAlchemy, Qdrant, Redis, LangGraph, LLM SDKs or parser libraries.
- **`application/`**: use-case services that coordinate domain objects and ports (e.g. `RegisterPaperVersion`, `VerifyClaimEvidence`, `AnswerResearchQuestion`). Transactions are opened here.
- **`infrastructure/`**: adapters that implement ports (PostgreSQL repositories, Qdrant index, object storage, LLM providers, parsers).
- **`api/`**: FastAPI routes that authenticate, validate input, call one application service and map the result. **No scientific business logic in handlers.**
- **`agents/`**: LangGraph nodes call application services; they **must not** issue database queries directly or hold canonical records in workflow memory.

Rules are enforced by import-linter contracts in CI.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Framework-centric layout (models and logic in route modules / ORM models) | Fast at first, but couples invariants to SQLAlchemy and FastAPI; reversing infrastructure choices becomes rewrites. |
| Full domain-driven design with event sourcing | Event sourcing everything adds heavy complexity; we need versioned records and an outbox, not a full event store. |

## Consequences

**Positive**

- Invariants are unit-testable without databases or models.
- Swapping Qdrant, the parser or the LLM provider touches one adapter.
- LangGraph workflows and HTTP routes share the same use cases.

**Negative / costs**

- More files and mapping code between domain objects, ORM rows and API schemas.
- Developers must learn and follow the boundary rules.

## Security implications

Authorization and tenant scoping are applied in application services and repository adapters, so every entry point (API, worker, agent) passes through the same checks (ADR-017). Agents cannot bypass them by querying tables directly.

## Operational implications

Tracing spans are added at application-service boundaries, giving consistent traces across API, worker and agent paths (ADR-015).

## Migration implications

New modules start in this layout. Code that violates the boundaries is refactored before merge rather than tolerated.

## Validation criteria

- [ ] An import-linter contract fails CI if `domain` imports any listed framework or infrastructure package.
- [ ] Domain invariant tests run with no network or database (pure unit tests).
- [ ] A test-double adapter for each port exists and is used in application-service tests.
- [ ] Code review checklist item: no SQL or ORM session use in `api/` or `agents/`.

## Reconsider when

A boundary rule blocks a measured performance requirement that cannot be met inside the adapter layer.

## Related documents

- ADR-001, ADR-011, ADR-017
- [Architecture Charter](../architecture/architecture-charter.md)
