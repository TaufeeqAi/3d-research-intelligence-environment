# ADR-027: Provider keys stored by organizations, and a model chosen per task

| Field | Value |
|---|---|
| ID | ADR-027 |
| Title | Provider keys stored by organizations, and a model chosen per task |
| Status | Proposed |
| Date | 2026-12-14 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M8 Web research workspace (revision), M11 Security and reliability hardening (key management service) |

## Context

Until now every model call went to Anthropic, configured once per deployment in environment variables (`RESEARCH_EXTRACTOR=anthropic`, `ANTHROPIC_API_KEY`, one model name per task). Researchers asked to bring their own keys from the settings page, to choose the model of each task themselves, and to use other providers, including free open models served by Groq, OpenRouter and similar services or by Ollama on their own machine. Two things make this more than a dropdown:

- **Keys are secrets of the customer.** The security baseline already requires that secrets never sit in code, logs or client bundles (C6, SEC-DP-3), and that providers are reached through an internal interface with the provider and model recorded on every run (SEC-PR-2).
- **The evidence rules do not change with the provider.** Quotations are located and numbers compared by code (V1, V2), and a support check must never grade the work of the model that produced it (V3). Any provider has to face the same checks.

## Problem

Where and how are provider keys stored, who manages them, how does a task find its model at the time the work runs, and how do providers with different APIs fit behind the existing ports?

## Decision

- **Keys belong to an organization** and are managed by its administrators (new permission `manage_ai_providers`, held by `org_admin` only). A credential has a provider, a name, an optional endpoint, the last four characters of the key for people to tell keys apart, a status from the last check, and a version that rises whenever the key or endpoint changes.
- **Envelope encryption in PostgreSQL.** Each key is encrypted with AES-256-GCM under its own random data key; the data key is encrypted ("wrapped") with a master key that is never stored in the database (`RESEARCH_CREDENTIALS_KEY` locally, a secret manager or key management service in production). The encryption is bound to the tenant, organization and credential as authenticated data, so a sealed key copied to another row, organization or tenant does not open. The table is under row-level security like every tenant table.
- **Write-only API.** A key goes in once, in a request body over HTTPS, is checked with the provider (the provider is asked for its model list), and is stored only if the provider accepts it. No response, log line, activity record, job payload, outbox event or trace ever carries it; responses show `…abcd`. A key can be replaced or removed, never read back. A key that a task uses cannot be removed.
- **A choice per task, resolved when the work starts.** Tasks are extraction, the support check, answer drafting, counter-evidence and theme reports. Each takes the workspace's choice, else the organization's, else the deployment's configuration (the environment variables keep working and remain the default). A choice is the built-in rules, nothing (the support check only: items then wait for a person) or a model through one of the organization's credentials. The worker and the API resolve it per workspace when a job or request starts and open the key only then, in memory.
- **The support check stays independent.** Saving a choice that would let the support check use the same provider and model as extraction or answer drafting is refused.
- **No quiet fallback.** When the model chosen for a task cannot be used (a removed credential, a key that cannot be opened, a provider that refuses), the work fails with a provider error naming the credential. It never switches to other rules, which would change the lineage of what it produces without anyone knowing. Theme reports keep their existing, recorded fallback to extractive reports for individual communities.
- **Two wire protocols behind one adapter interface.** Anthropic is called through its SDK with native structured outputs, exactly as before. OpenAI, Google Gemini, Groq, OpenRouter, Together AI, Mistral, DeepSeek, Cerebras, Hugging Face, Ollama and any other OpenAI-compatible endpoint are called through the chat completions API with the `openai` SDK: the reply's JSON Schema is put in the instructions, the strictest response format the provider is known to accept is requested, and a provider that refuses that format is asked again with a looser one. The reply is validated against the schema either way; a reply that does not match is rejected, never repaired (SEC-UC-5). Prompts and the code checks are shared by every provider.
- **Lineage.** Each run records the provider, model, prompt and settings of the adapter that did the work, as before; the prompt names of non-Anthropic runs drop the `claude-` prefix. Cost estimates exist only for models with a known price; token budgets apply to every provider.
- **Endpoints people type are checked.** On a hosted deployment, an editable endpoint (Ollama, a custom OpenAI-compatible server) must be https and must not resolve to a private, loopback or link-local address, so the settings page cannot be used to reach machines inside the network. Local and test deployments allow private addresses so Ollama on the same machine works (`RESEARCH_ALLOW_PRIVATE_MODEL_ENDPOINTS`).
- **Desktop.** The connected desktop app (ADR-019 mode A) is the same web app against the same backend: keys live on the server exactly as for the web. In the later local-engine mode (mode B), the Rust shell keeps keys in the operating system's credential store (Windows Credential Manager, macOS Keychain, Linux Secret Service) and hands them to the local engine over its authenticated local channel; the local engine implements the same credential port, and keys are never written to its database.
- **Embeddings are out of scope.** Changing the embedding model means re-indexing the workspace and needs its own decision.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Keep one deployment-wide key in environment variables | No self-service, one provider, no per-task choice; remains the default for self-hosting and CI. |
| Encrypt in the database with `pgcrypto` | The plaintext key travels in SQL text and can reach database logs and statement statistics. |
| Store keys unencrypted in the database | Any dump or backup would expose every customer's keys. |
| Keep keys only in the browser | Exposed to cross-site scripting, and the worker, which runs without the browser, needs the key. |
| One secret-manager entry per customer key | Strong, but adds a network dependency and per-key cost to every job; the key-wrapping port can move to a key management service later without changing the stored format. |
| A separate SDK per provider | More code paths to test for the same request; the OpenAI-compatible API covers every provider but Anthropic, whose native structured outputs are kept. |
| Fall back to the built-in rules when a key fails | Silently changes the lineage of what is produced. |

## Consequences

**Positive**

- Organizations use their own keys and providers, including free open models, without a deployment change.
- The same prompts and code checks apply whatever the provider, so evidence rules do not weaken.
- A leaked database dump or backup does not expose keys.

**Negative / costs**

- Losing the master key makes every stored key unusable; people must enter them again. Rotation needs the previous master keys configured until `rewrap-credentials` has run.
- Structured output from small open models is less reliable; failures surface as schema violations, and free tiers often have request or token limits too small for whole-paper extraction.
- A choice is resolved with a small database read at the start of each job or request.

## Security implications

Keys are classified C6. They are sealed at rest under a master key held outside the database, bound to their row, readable only by the worker and API processes at the moment of use, and never returned, logged or queued. Only organization administrators manage them, every change is written to the activity log without the key, and row-level security keeps tenants apart. Editable endpoints are restricted on hosted deployments to prevent server-side request forgery; the check resolves the host when the URL is saved, which narrows but does not remove DNS rebinding risk. The threat model review of M11 covers master-key custody and rotation.

## Operational implications

- Set `RESEARCH_CREDENTIALS_KEY` (generate it with `pnpm api:cli generate-credentials-key`). Without it the settings page shows keys cannot be stored, and the deployment's own configuration keeps working.
- Rotation: set the new key, move the old one to `RESEARCH_CREDENTIALS_PREVIOUS_KEYS`, restart, run `pnpm api:cli rewrap-credentials`, then remove the old key.
- Provider failures appear as failed jobs and runs with the provider's status (401 rejected key, 404 unknown model, 413 request too large, 429 rate limit or quota).

## Migration implications

Migration 0008 adds `provider_credentials` and `task_model_assignments` under row-level security. Existing deployments behave as before until an organization stores a key and chooses a model. Records already extracted keep their lineage; `reingest` extracts papers again with the new choice.

## Validation criteria

- [x] A stored key is checked first, sealed, never returned by the API or written to the activity log (integration tests).
- [x] A sealed key does not open with another context or another master key, and rotation re-wraps it without touching the encrypted key (unit tests).
- [x] A task follows the workspace, then the organization, then the server; the worker's adapters follow the same order with the key opened only then (integration tests).
- [x] The support check cannot use the model of the work it checks; a key in use cannot be removed (integration tests).
- [x] Every provider's reply is validated against the schema; a refused response format is retried once with a looser one (unit tests).
- [ ] Master key held in a key management service in production (M11).

## Reconsider when

A customer requires keys to stay in their own key management service, a provider stops offering an OpenAI-compatible API, or embeddings become selectable per workspace.

## Related documents

- ADR-005, ADR-017, ADR-019, ADR-020, ADR-025
- [Security and Data Governance](../security/security-and-data-governance.md) (C6, SEC-DP-3, SEC-PR-1–4, SEC-UC-5)
- [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) (V1–V3)
