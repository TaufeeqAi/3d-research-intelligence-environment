# Threat model

| Field | Value |
|---|---|
| Document | Threat model of the Research Intelligence environment |
| Version | 1.0 (waiting for review) |
| Date | 2026-12-24 |
| Owner | Security architecture |
| Status | Written for the M11 exit gate; not yet reviewed by a person (see [§12](#12-review-record)) |
| Related | [Security requirements and data governance](security-and-data-governance.md), [Data platform](../architecture/data-platform.md), [Desktop application](../architecture/desktop.md), ADR-017, ADR-020, ADR-027, ADR-029, [ADR-030](../adr/0030-least-privilege-and-checks-at-the-point-of-use.md) |

This document says what the system protects, from whom, and at which boundaries. Each threat names the control, the file that implements it and the test that proves it. It describes the code as of its date. A change that adds a boundary, a way in or a new kind of data must change this document in the same pull request.

---

## 1. How to read the tables

Threats are grouped by trust boundary. **Kind** is the STRIDE category: Spoofing, Tampering, Repudiation, Information disclosure, Denial of service, Elevation of privilege.

| Status | Meaning |
|---|---|
| **Met** | The control exists and an automated test fails without it |
| **Partly** | The control exists; the residual risk names what is missing or untested |
| **Open** | There is no control yet |
| **Operator** | It depends on how a deployment is set up; the code cannot enforce it |
| **Owner** | Waits for a decision of the owner (§10) |

Paths are relative to `backend/` unless they start with `apps/`, `infrastructure/` or `.github/`. `isolation/` stands for `backend/tests/integration/isolation/`.

---

## 2. Assets

| ID | Asset | Class | Why it matters |
|---|---|---|---|
| A1 | Imported papers, parse results, evidence spans | C2 | Licensed content; the list of papers alone shows what a group works on |
| A2 | Questions, answers, claims, hypotheses, reviews | C3 | Unpublished research |
| A3 | Names, email addresses, memberships | C4 | Personal data |
| A4 | Provider keys of organizations and of the deployment | C6 | Spend money and read what is sent to the provider |
| A5 | Access, refresh and API tokens | C6 | Act as a person |
| A6 | Database, object storage and vector index credentials, the credentials master key | C6 | Open every tenant at once |
| A7 | The updater's signing key | C6 | Runs code on every desktop |
| A8 | Integrity of evidence: spans, lineage, review history | C2, C3 | The product's promise is that a statement can be traced to its source |
| A9 | Availability of the service | C5 | |

## 3. Actors

| ID | Actor | What they can do |
|---|---|---|
| T1 | A stranger on the internet | Send requests without a valid identity |
| T2 | A person in another tenant | Valid tokens, and possibly real identifiers of the victim (from a link, a screenshot, a former membership) |
| T3 | A person in the same tenant without a role in the organization, or without the role the action needs | As T2, and inside the same row-level security scope |
| T4 | The author of a document | Decides every byte of a PDF that a researcher imports |
| T5 | A model provider, or a server a person entered as one | Sees the content of requests, decides the replies |
| T6 | A page or program on the person's computer | Reach loopback ports, open links into the app |
| T7 | Somebody with code execution in the API or worker | The process's credentials |
| T8 | A supplier: a package, a CI action, the release host | Code that is built in |
| T9 | An operator of the deployment | The schema owner's credentials. Trusted, but recorded where possible |

---

## 4. System and trust boundaries

```mermaid
flowchart LR
  subgraph person["Person's computer"]
    browser["Browser: web app"]
    subgraph desktop["Desktop app"]
      webview["Webview: same web app"]
      shell["Native shell (Rust)"]
    end
    vault[("OS credential store")]
  end

  subgraph hosted["Deployment"]
    api["API"]
    worker["Worker"]
    sandbox["PDF sandbox process"]
    db[("PostgreSQL")]
    objects[("Object storage")]
    vectors[("Vector index")]
  end

  idp["Identity provider"]
  models["Model providers and typed endpoints"]
  papers["Public paper sources"]
  release["Release host"]
  ci["CI and release workflow"]

  browser -- "B1: HTTPS, bearer token" --> api
  webview -- "B1: HTTPS, bearer token" --> api
  webview -- "B2: named commands" --> shell
  shell --> vault
  shell -- "B2: signed updates" --> release
  shell -- "B8: code + PKCE" --> idp
  browser -- "B8: code + PKCE" --> idp
  api -- "B8: published keys" --> idp
  api -- "B3: tenant per transaction" --> db
  worker -- "B3: tenant per transaction" --> db
  worker -- "B4: untrusted file" --> sandbox
  api -- "B5: https, checked address" --> models
  worker -- "B5: https, checked address" --> models
  worker --> papers
  api -- "B6: tenant key prefix" --> objects
  worker -- "B6: tenant key prefix" --> objects
  api -- "B7: tenant and workspace filter" --> vectors
  worker -- "B7: tenant and workspace filter" --> vectors
  ci -- "B9: signed bundles" --> release
```

Two rules hold at every boundary inside the deployment:

1. **The tenant comes from the signed-in identity**, or, in the worker, from the row of the job or event. An identifier in a request only selects among what that tenant and workspace can see.
2. **An answer about something that belongs to somebody else is the answer about something that does not exist**, letter for letter.

---

## 5. Browser, desktop webview and API (B1)

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B1-1 | S | A request without a valid identity reaches data | Every route resolves the caller first, except a short public list: health, readiness, metadata and the API description (`app/api/dependencies.py`) | `isolation/test_every_route.py`: `test_a_request_without_a_known_identity_is_refused`, `test_public_routes_hold_nothing_of_a_tenant` | None known | Met |
| B1-2 | S | The development header signs somebody in on a hosted server | Settings refuse `auth_mode=dev` in staging and production; in `oidc` mode the header is ignored (`app/core/config.py`) | `tests/unit/test_config.py`: `test_production_rejects_development_sign_in`; `tests/unit/test_oidc_tokens.py`: `test_the_development_header_is_ignored_in_oidc_mode` | A server started with `RESEARCH_ENVIRONMENT=local` on a public address is open | Met |
| B1-3 | I | T2 uses real identifiers of another tenant in the path, the query or the body: read, list, search, download, stream or write | Tenant from the identity; `open_workspace`; repositories scoped by workspace; row-level security below (`app/application/access.py`, `app/infrastructure/postgres/`) | `isolation/test_every_route.py`: `test_outsiders_with_real_identifiers_learn_nothing`, `test_one_foreign_identifier_in_an_own_request_is_not_found`, `test_the_streamed_answer_is_refused_before_it_starts` | Response time is not compared | Met |
| B1-4 | E | T3 uses their role in one organization on the workspaces of another in the same tenant, where row-level security does not help | `open_workspace` requires a role in the workspace's own organization and answers 404 without one | Same tests, attacker `sister`; `test_a_role_in_one_organization_is_worth_nothing_in_another` | None known | Met |
| B1-5 | I | An object of one workspace is read through the address of another workspace the caller may use | Every lookup names the workspace next to the identifier | Same tests, attacker `neighbour` | None known | Met |
| B1-6 | E | A role does more than its permissions say | `ROLE_PERMISSIONS` and `authorize` in every service (`app/domain/identity/policy.py`) | `isolation/test_every_route.py`: `test_each_role_may_do_what_its_permissions_say_and_nothing_else` | Overrides per project are stored but not evaluated (§10) | Met |
| B1-7 | E | A new route is added without any of these checks | The suite walks the routes of the running app and fails for one without a declared expectation | `test_every_route_declares_what_it_requires`, `test_every_identifier_a_route_accepts_is_attacked` | An identifier that the API accepts in free text is not recognized | Met |
| B1-8 | T | Another website makes the browser send a request (CSRF) | No cookies: a token is sent in a header, which another origin can only do after CORS allows it; allowed origins are listed, and local ones are refused in production (`app/main.py`, `app/core/config.py`) | `tests/unit/test_request_context.py`: `test_cors_rejects_unknown_origins`; `tests/unit/test_config.py`: `test_production_rejects_localhost_cors_origins` | None known | Met |
| B1-9 | I | Script in the web app reads the token (cross-site scripting) | React renders text as text and the code has no raw HTML; the browser keeps tokens in session storage, not in local storage; the web server's content security policy allows scripts only from itself (`apps/web/Caddyfile`, SEC-RQ-8) | `apps/web/scripts/check-server.mjs` and `check-in-browser.mjs`, run by `.github/workflows/web-container.yml`: an inline script does not run; `apps/web/src/test/untrustedText.test.tsx` fails when raw HTML or an address from data is added | A script that does run can use the token until it expires; it would have to come from the server itself. Styles may be inline | Met |
| B1-10 | S | A crafted link leads out of the app after sign-in | Return addresses must be pages of the app (`apps/web/src/session.ts`) | `apps/web/src/test/browserSignIn.test.tsx`: "does not follow a return address that leaves the app" | None known | Met |
| B1-11 | R | A person denies a change | An audit row in the same transaction as the change; the database refuses to alter or delete history | `tests/integration/test_platform_flow.py`: `test_every_change_is_audited_and_queued_for_projection`; `tests/integration/test_schema_rules.py`: `test_evidence_and_history_cannot_be_changed_or_deleted` | Reads and refused attempts are logged, not audited | Met |
| B1-12 | I | An error shows data or internals | Domain errors become problem documents; database errors are translated without their detail line (`app/api/errors.py`, `app/infrastructure/postgres/unit_of_work.py`) | `isolation/test_every_route.py` searches every refusal for the victim's identifiers and texts | None known | Met |
| B1-13 | D | Floods, very large bodies, expensive questions | The caller is identified, counted and given a place before the body is read; limits by cost per person, tenant and address, shared in Redis; sizes and times limited while a request arrives (`app/api/guard.py`, `app/application/limits.py`, SEC-RQ-1 to SEC-RQ-4); token budget per run | `tests/unit/test_request_guard.py`: `test_the_file_of_somebody_who_is_not_signed_in_is_not_read`, `test_a_handler_that_hangs_is_answered_for_and_keeps_its_place`; `tests/unit/test_request_classes.py`: `test_every_operation_belongs_to_exactly_one_class`; `tests/integration/test_limit_store.py`: `test_the_api_goes_on_without_redis_and_limits_more_strictly` | A flood that fills the network has to be stopped in front of the server. People behind one address share the limits for requests without sign-in | Met |
| B1-14 | S, E | A program's token is stolen, or does more than it was made for | API tokens of their own (SEC-ID-4, ADR-035): for one organization or workspace, with an end and scopes that only narrow the present role; none can manage tokens, people, keys or models, review, export or delete; revoked with the next request; stored as a hash and shown once; a prefix that scanners find (`app/domain/identity/tokens.py`, `app/domain/identity/policy.py`, `app/api/sign_in.py`) | `isolation/test_every_route_with_a_token.py`; `tests/integration/test_api_tokens.py`: `test_a_revoked_token_stops_at_once_and_for_good`, `test_tokens_stay_out_of_logs_traces_answers_and_events` | A stolen token reads what its owner may read until somebody notices. It is not bound to a computer or a network | Met |
| B1-15 | I | Export and deletion leave or reveal data | Deletion looks in every store again before it counts as done, and the database refuses to complete it while a row is left; exports are limited to people who may export, hold no keys, expire after 72 hours and are audited (SEC-DP-5, SEC-DP-6, ADR-031) | `tests/integration/test_deletion.py`, `tests/integration/test_export.py`, `tests/integration/test_lifecycle_services.py`; the restore drill deletes a workspace after the backup and finds it gone after the restore | Earlier backup sets and earlier versions in a bucket that keeps versions hold the data until they age out. A file that was downloaded is out of reach | Met |

---

## 6. Desktop: webview, native shell and updater (B2)

Files are under `apps/desktop/src-tauri/src/` unless named otherwise.

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B2-1 | E | Script in the webview uses native functions | The webview holds 15 app commands and the right to listen to events, each listed with its use; no plugin is reachable from script; no shell, file system, HTTP or process plugin is registered (`capabilities/default.json`, `apps/desktop/PERMISSIONS.md`) | `lib.rs`: `every_command_is_granted_by_name_and_nothing_else_is`; `scripts/check-desktop-permissions.mjs` in CI | What the 15 commands allow, see the next rows | Met |
| B2-2 | E | A page from the internet calls the commands | The capability belongs to the main window and names no remote address; CI refuses one that does | `scripts/check-desktop-permissions.mjs` | None known | Met |
| B2-3 | I | Script sends data to another server | The CSP allows connections to the chosen server only, and no inline or foreign script (`csp.rs`) | `csp.rs`: `the_webview_reaches_only_the_chosen_server` | `style-src 'unsafe-inline'` allows styles, not scripts | Met |
| B2-4 | I, S | The window itself navigates away, with a token in the address or to a page that imitates the app, which a CSP does not prevent | Navigation outside the app's own pages is stopped; new windows are refused (`navigation.rs`) | `navigation.rs`: `the_window_does_not_leave_the_app` tests the rule. That the shell applies it is checked in the source only | An end-to-end journey should try it on each system | Partly |
| B2-5 | I | The webview reads local files | Script never sees or names a path: the person picks or drops files, the shell gives a random handle that works once, for 30 minutes, for a PDF under the size limit (`import.rs`) | `import.rs`: `a_handle_reads_its_pdf_once`, `a_file_that_is_not_a_pdf_or_too_large_is_refused_on_reading`, `discarded_handles_cannot_be_read` | Script can open the file dialog; the person still chooses | Met |
| B2-6 | I | The refresh token is stolen from the webview or the disk | It stays in the shell, and in the operating system's credential store or, without one, in memory. The webview gets access tokens, which live for minutes (`auth/vault.rs`, `auth/mod.rs`) | `auth/vault.rs`: `without_a_store_the_secret_lives_only_in_memory`; `auth/tests.rs`: `signing_in_refreshing_and_signing_out` | Another program that runs as the same person can read the credential store on Windows and Linux. Script in the webview can ask for access tokens while the app runs | Met |
| B2-7 | S | Another program on the computer intercepts or injects the sign-in | System browser; a listener on `127.0.0.1` and a random port; a random `state`; PKCE S256; a wrong callback neither ends nor answers the wait (`auth/loopback.rs`, `auth/oidc.rs`) | `auth/loopback.rs`: `callbacks_without_the_expected_state_neither_end_nor_answer_the_wait`; `auth/oidc.rs`: `the_pkce_challenge_is_the_s256_of_the_verifier` | None known | Met |
| B2-8 | S | The person is led to a false server, which gets their questions and files | Only https, or http on this computer; the address is shown when signing in; a change forgets the session (`server.rs`) | `server.rs`: `plain_http_is_only_for_this_computer`, `anything_but_an_origin_is_refused` | `server_set` needs no native confirmation, so script in the webview could change the server. The new server would still need the person to sign in there. A native confirmation would close this | Partly |
| B2-9 | S | The server names a false identity provider | The provider must be https and name itself exactly as the server names it; redirects are not followed; a stored refresh token goes only to the provider and client that issued it (`auth/oidc.rs`, `http.rs`) | `auth/oidc.rs`: `endpoints_must_be_https_unless_on_this_computer`; `auth/tests.rs`: `signing_out_after_a_restart_revokes_only_at_the_issuing_provider` | The server is trusted to name the provider. The browser shows its address | Met |
| B2-10 | T, E | A false update runs code | Bundles must carry a signature of the key built into the app; the manifest comes over https from the release host (`updates.rs`, `tauri.conf.json`) | `updates.rs`: `a_tampered_bundle_is_refused`, `a_bundle_signed_with_another_key_is_refused` | The tests use the plugin's verification library, not the plugin. The manifest is not signed: somebody who controls the release host could offer an older signed bundle as a newer version. Losing the key means shipping a new one in a release signed with the old | Partly |
| B2-11 | S | A false installer at first download | None: installers are not signed for the operating system yet | | SmartScreen and Gatekeeper warn, and people learn to ignore it. Needs certificates (§10) | Open |
| B2-12 | I | Logs and crash notes hold tokens or research | Everything written is redacted; events from script are cut and limited; nothing is sent anywhere (`diagnostics.rs`) | `diagnostics.rs`: `tokens_codes_and_headers_are_redacted`, `frontend_events_are_rate_limited_cut_and_redacted` | Redaction works by pattern; an error message can hold a title | Met |
| B2-13 | E | The test hooks, a debugging port among them, ship in a release | The `e2e` feature refuses to compile without debug assertions (`lib.rs`) | The compiler | None known | Met |

---

## 7. API, workers and database (B3)

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B3-1 | I, T | A query without a tenant filter reads or changes another tenant | Row-level security on every table with a tenant, for reads and writes, with the tenant set for one transaction (`migrations/`, `app/infrastructure/postgres/unit_of_work.py`) | `isolation/test_database_role.py`: `test_every_table_of_a_tenant_has_exactly_the_tenant_policy`, `test_no_row_of_another_tenant_can_be_read_changed_or_removed`, `test_no_row_can_be_written_into_or_moved_to_another_tenant` | Tables that nothing writes yet are tested by their policy only. They are listed in the test | Met |
| B3-2 | I | A pooled connection keeps the tenant of the last request | The setting ends with the transaction; without one, nothing is visible | `test_the_tenant_of_a_session_ends_with_its_transaction`, `test_a_session_without_a_valid_tenant_sees_nothing` | None known | Met |
| B3-3 | E | The API or a worker runs as the schema owner, for whom the policies do not hold | The API does not become ready and the worker does not start (`app/infrastructure/postgres/database.py`, `app/worker.py`). The Compose API container no longer receives the owner's address | `test_a_service_running_as_the_schema_owner_does_not_become_ready`, `test_a_worker_does_not_start_as_the_schema_owner` | An API that is not ready still answers if the load balancer ignores readiness. A deployment that gives the API `RESEARCH_MIGRATION_DATABASE_URL` hands T7 the owner's rights | Met; Operator for the setting |
| B3-4 | E | T7 creates an administrator, a user or a tenant with the runtime role | Read-only rights on those tables (migration 0011) | `test_who_exists_is_not_decided_by_the_runtime_role`, `test_the_runtime_role_holds_only_the_privileges_it_needs` | None known | Met |
| B3-5 | T | The shared prompt, schema and model registries are rewritten, so that lineage lies for every tenant | Add-only rights (migration 0011) | `test_the_registries_all_tenants_share_cannot_be_rewritten` | A false entry can be added; it changes no existing record | Met |
| B3-6 | I | Functions that run with the owner's rights leak across tenants | Each is declared, pins its search path and is granted by name; checks give the same error for a foreign record as for none (migration 0011) | `test_functions_with_the_owners_rights_are_known_and_not_open_to_everyone`, `test_checks_answer_the_same_for_another_tenants_record_as_for_none`, `test_functions_across_tenants_return_no_more_than_their_purpose` | The API and the workers share a role, so T7 in the API can lease events of every tenant with their payload, which can hold the text of a claim. Separate roles would close this (ADR-030) | Partly |
| B3-7 | E | Injected SQL sets another tenant for the session | No statement is built from input; SQLAlchemy binds every value | Linting (`S608`), review | Row-level security does not stop somebody who can run any SQL: the setting is theirs to change | Met for injection |
| B3-8 | T | A record refers to a record of another tenant or workspace | Composite foreign keys, which hold for the owner too | `tests/integration/test_schema_rules.py`: `test_a_reference_cannot_point_into_another_tenant`; `isolation/test_forged_work.py`: `test_a_job_for_the_file_of_another_workspace_cannot_be_written` | A primary or unique key tells somebody with SQL access that an identifier they already know is taken | Met |
| B3-9 | T, I | An event or job names records of another workspace, through a bug or T7 | Handlers look up by workspace; jobs read only objects and products of their own workspace (`app/application/ingestion/pipeline.py`, `app/application/graph/`, `app/application/graphrag/`, `app/application/retrieval/`) | `isolation/test_forged_work.py`, with every event type and every value one stage hands to the next | None known | Met |
| B3-10 | I | A backup or dump exposes the data or keys | Provider keys are sealed with a master key kept outside the database (`app/infrastructure/secrets/cipher.py`) | `tests/unit/test_credential_cipher.py` | Papers and claims are not encrypted by the application, so the storage must be. Backup sets are encrypted (ADR-032); a dump made by hand is not | Met for keys and backup sets |
| B3-11 | T | T7 or an administrator moves a sealed key to another organization | The encryption is bound to tenant, organization and credential | `test_a_sealed_key_copied_to_another_credential_does_not_open` | None known | Met |

---

## 8. Untrusted documents and model providers

### Worker and untrusted PDF (B4)

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B4-1 | E | A PDF exploits the parser | A process per file with an empty environment. On Linux the kernel lets it read only its own code and the file (Landlock) and refuses sockets, new processes and every other call it does not need (seccomp); a Python audit hook and resource limits are the second layer. A worker in staging or production does not start without the kernel's part. What the process returns is checked. The worker's container is read-only, without capabilities (`app/infrastructure/parsing/confinement.py`, `sandbox.py`, `infrastructure/compose.yaml`) | `tests/unit/test_parser_sandbox.py`: `test_the_kernel_refuses_native_code_the_network_and_processes`, `test_the_kernel_refuses_native_code_the_files_of_others`, `test_a_worker_does_not_start_where_the_parser_cannot_be_isolated`, `test_a_forged_document_is_refused` | A flaw in the kernel. On Windows and macOS native code is not restricted, so these are for development. The process can still return a false text for its own file | Met on Linux |
| B4-2 | D | A PDF exhausts memory or time, or kills the worker again and again | Limits on size, pages, decompressed data, characters, tables, memory and time; a stage that was started and never reported counts as a failed attempt (`app/infrastructure/parsing/library_limits.py`, `pdf.py`, `app/domain/ingestion/models.py`) | `tests/unit/test_hostile_documents.py`: `test_a_hostile_file_costs_at_most_its_own_job`; `tests/integration/test_hostile_documents.py`: `test_hostile_files_fail_alone_and_say_why`, `test_a_document_that_kills_the_worker_is_given_up` | Many files that each use the full time keep the workers busy. No quota per workspace | Met for one file |
| B4-3 | T | Text in a document gives instructions to a model | Document text is escaped and cannot leave its element; the steps have no tools; replies must match a schema; quotations, numbers and scope are checked by code; text that a reader cannot see is left out and reported (`app/infrastructure/llm/prompting.py`, `metering.py`, `app/domain/extraction/verification.py`, `app/infrastructure/parsing/visibility.py`) | `tests/unit/test_prompt_injection.py` and `tests/integration/test_prompt_injection.py`, with models that obey every attack; `tests/unit/test_model_calls.py` | A document can bias which of its own true sentences are picked, keep something from being reported, and sway the support check about a sentence that is really there. Fonts whose glyphs show another text are not detected | Partly |
| B4-4 | I | A document makes one workspace's model see another workspace's text | A model is given the text of one paper, or passages found within the caller's scope | `isolation/test_every_route.py`: `test_searching_for_another_workspaces_words_finds_nothing` | None known | Met |

### Model providers and typed endpoints (B5)

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B5-1 | I, E | An administrator enters an address that leads into the deployment's network or to a cloud metadata service (SSRF) | Only https to public addresses on hosted deployments, checked when the connection is opened: private, loopback, link-local, shared, mapped, translated and metadata addresses are refused, and one such answer refuses the name (`app/infrastructure/llm/egress.py`) | `tests/unit/test_model_endpoint_egress.py`: `test_an_address_inside_a_network_is_not_public`, `test_a_task_never_connects_to_a_name_with_a_private_address` | The deployment's own public addresses are not refused. An egress firewall should be the second layer | Met; Operator for the firewall |
| B5-2 | E | The name changes its address between check and use (DNS rebinding) | The transport connects to the address it checked; the certificate must carry the endpoint's name | `test_a_name_that_changes_its_address_after_it_was_saved_is_refused`, `test_the_connection_goes_to_the_address_that_was_checked`, `test_the_certificate_must_carry_the_name_of_the_endpoint` | None known | Met |
| B5-3 | E, I | The endpoint redirects to an inside address or takes the key elsewhere | No redirects; one origin per client | `test_a_redirect_to_another_server_is_not_followed`, `test_the_guarded_client_talks_to_one_origin_only` | None known | Met |
| B5-4 | I | An administrator reads a stored key by pointing it at their own server | A stored key goes only to the origin it was stored for (`app/application/ai/service.py`) | `tests/integration/test_ai_settings.py`: `test_a_stored_key_is_not_sent_to_an_address_the_caller_chooses` | None known | Met |
| B5-5 | I | A key is shown, logged or queued | Write-only interface; opened in memory when work starts | `test_a_key_is_checked_stored_sealed_and_never_returned` | T7 can read keys while they are in use, and the master key from the environment. A key management service would narrow this (ADR-027) | Met |
| B5-6 | T | A provider returns false or malformed results | Schema validation; quotations and numbers checked by code; a model may not check its own work | `tests/integration/test_ai_settings.py`: `test_the_support_check_may_not_grade_its_own_model` | A wrong reading that quotes correctly needs a reviewer | Met |
| B5-7 | I | A provider keeps or trains on content | Terms are reviewed before use (SEC-PR-1); organizations choose providers | | Not technical | Operator |
| B5-8 | D | A provider or a loop spends without limit, or sends a reply without end | Token budgets per paper, answer, counter-evidence search and build, required for every call; estimates when a provider does not report its use; replies limited in size and total time (`app/domain/ai/budget.py`, `app/infrastructure/llm/metering.py`, `egress.py`) | `tests/unit/test_model_calls.py`; `tests/integration/test_prompt_injection.py`: the tests on budgets; `tests/unit/test_model_endpoint_egress.py`: `test_a_reply_that_trickles_is_stopped_after_its_time` | No budget per organization and day | Partly |

---

## 9. Storage, identity and supply chain

### Object storage (B6)

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B6-1 | I, T | A key of another tenant is read or overwritten | Every store is opened for one tenant and refuses other prefixes (`app/infrastructure/storage/__init__.py`) | `tests/unit/test_object_storage_isolation.py`: `test_a_correct_key_of_another_tenant_is_refused`, `test_a_tenant_whose_identifier_starts_like_another_is_someone_else` | Workspaces of one tenant are separated by the record that names the key and, in the worker, by its prefix, not by the store | Met |
| B6-2 | T | A key climbs out with `..`, an absolute path, encoding or a look-alike | One shape of key is accepted; nothing from a request becomes part of one | `test_a_key_the_backend_did_not_derive_is_refused_by_every_store` | None known | Met |
| B6-3 | I | Files are read past the API | Downloads go through the API after the permission check; there are no signed addresses. The bucket must be private | `isolation/test_every_route.py` (`getAssetContent`) | The adapter cannot tell whether a bucket is public | Met; Operator for the bucket |
| B6-4 | T | A stored file is replaced | The checksum is compared before a file is served or read | `isolation/test_stored_files.py`: `test_a_file_that_was_changed_in_storage_is_not_served` | None known | Met |
| B6-5 | S, E | A stored file is served as a web page | Uploads must be PDFs and are stored as such; anything else is only offered for saving; `nosniff` and a policy under which nothing in a file runs; a file needs a token, so a link does not open it | `test_uploads_are_checked_before_anything_is_stored`; `tests/unit/test_request_protection.py`: `test_nothing_in_a_stored_file_can_run` | None known | Met |

### Vector index (B7)

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B7-1 | I | A search or listing returns points of another scope | The adapter adds tenant and workspace to every filter; a point holds identifiers, not text, and text is read under row-level security (`app/infrastructure/retrieval/qdrant.py`) | `tests/unit/test_vector_index_isolation.py`: `test_a_read_with_the_identifiers_of_another_scope_finds_nothing`, `test_a_filter_that_allows_nothing_finds_nothing` | None known | Met |
| B7-2 | T, D | A write or deletion with a foreign chunk identifier replaces or removes another tenant's point | Both carry the scope as a condition; a write that was refused fails loudly | `test_a_write_with_the_chunk_id_of_another_scope_takes_nothing_over`, `test_a_delete_with_the_identifiers_of_another_scope_removes_nothing` | Needs a server with conditional writes (Qdrant 1.16 or later). An older one ignores the condition | Met |
| B7-3 | I, T | Somebody reaches the index directly | `RESEARCH_QDRANT_API_KEY` is sent when it is set; the Compose stack listens on loopback (`app/composition.py`) | | The key opens every tenant, and nothing insists on one in production. A hosted index must have a key and be reachable by the API and the workers only | Operator |
| B7-4 | I | Keyword statistics reveal words of other tenants | BM25 weights come from the whole collection | None | Scores depend slightly on how common a word is across tenants. Measuring it needs many searches and yields word frequencies only. A dedicated collection (SEC-TI-9) removes it | Partly |

### Identity provider (B8)

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B8-1 | S | A forged token: no signature, a symmetric algorithm, another key, another issuer or audience | Published asymmetric keys only; algorithm, issuer, audience and subject are checked (`app/infrastructure/identity/oidc.py`) | `tests/unit/test_oidc_tokens.py` | None known | Met |
| B8-2 | S | An expired token, or one that is not valid yet | Expiry, not-before and issue time, with a small tolerance | `test_an_expired_token_is_refused_and_says_so`, `test_a_token_that_is_not_yet_valid_is_refused` | None known | Met |
| B8-3 | S | An ID, refresh or logout token is used as an access token | The audience may not be a client id; tokens that say they are another kind are refused even with the right audience | `test_another_kind_of_token_is_refused_even_when_it_names_the_api`; `tests/unit/test_config.py`: `test_the_api_audience_must_not_be_a_client_id` | A provider that adds the API to the audience of its ID tokens and marks them in none of the known ways | Met |
| B8-4 | E | A person or tenant that was suspended, or lost a role, goes on with a valid token | Status and roles are read from the database for each request; claims of the token are not used | `tests/integration/test_oidc_sign_in.py`: `test_a_valid_token_of_an_inactive_user_or_tenant_is_refused_at_once`, `test_a_role_taken_away_is_gone_with_the_next_request` | An answer that is already streaming finishes | Met |
| B8-5 | S | A stolen access token, or a session on a lost device, is used | Tokens live for minutes; refresh tokens rotate and are revoked at sign-out. The person, an administrator or an operator can end every session at once: a time per person, compared with the `auth_time` of each token (SEC-ID-5, ADR-035) | `tests/integration/test_sessions.py`: `test_signing_out_everywhere_ends_every_session_of_that_person_only`; `tests/unit/test_oidc_tokens.py`: `test_a_session_that_began_before_the_end_of_sessions_is_refused`; `apps/web/src/test/browserSignIn.test.tsx`: "says when the session was ended elsewhere, and has the person prove who they are" | Somebody has to notice. Tokens are not bound to a device. An ordinary sign-out leaves the access token valid until it expires. A provider that sends no `auth_time` lets a renewed token pass as a new sign-in | Met; Operator for the lifetime and `auth_time` |
| B8-6 | S | The same subject at another provider signs in as somebody else | People are registered by issuer and subject, never by email address | `test_the_same_subject_under_another_issuer_is_someone_else` | None known | Met |
| B8-7 | D | The provider is down, or forged key ids flood it | Keys are cached; unknown ids lead to one fetch in 30 seconds; the API answers 503 rather than 401 | `test_cached_keys_keep_working_while_the_provider_is_down`, `test_an_unknown_key_id_is_looked_up_once_then_refused` | New keys wait up to 30 seconds | Met |
| B8-8 | S | The development realm is used for real | It is behind a Compose profile and on loopback. Its realm file has a known password and a password grant client | | Never import it into a shared provider | Operator |

### CI and release (B9)

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| B9-1 | E | A pull request reads secrets or changes the repository | CI has read-only rights and no secrets beyond the job's own token (`.github/workflows/ci.yml`) | Review | None known | Met by configuration |
| B9-2 | E | The updater's key leaks from the release | It is a secret of a protected environment, set only for the step that signs; web assets are built before; no caches are restored; the action that gets the key is pinned to a commit (`.github/workflows/release-desktop.yml`) | Review | The environment, its reviewers and its tag rule are repository settings; the environment does not exist yet | Operator |
| B9-3 | T | An action is replaced behind its tag | Every workflow names actions by commit and scanner images by digest; Dependabot proposes updates | `backend/tests/unit/test_workflow_pins.py` | A pinned version can itself be malicious | Met |
| B9-4 | T | A malicious or vulnerable dependency | Lockfiles; Dependabot waits a week before it proposes a new package release; install scripts of JavaScript packages are off; audits of the JavaScript, Python and Rust dependencies (`.github/workflows/ci.yml`, `apps/desktop/src-tauri/deny.toml`) | CI | Of the JavaScript build and test tools only critical findings fail; what ships fails from moderate on. A new malicious release is known to no audit | Met |
| B9-5 | I | A secret is committed | gitleaks over the whole history in CI | CI | The repository is public: a secret is exposed the moment it is pushed, before CI runs | Met |
| B9-6 | T | A change reaches the main branch without review | Branch protection (SEC-SC-6) | | A repository setting that this review did not see | Operator |
| B9-7 | E | A vulnerable base image; no list of what a release contains | The API and web images are built from base images pinned by digest and scanned on every run; their bills of materials are kept with the run, the desktop app's is attached to the release (SEC-SC-2, SEC-SC-3) | CI | Findings without a fix are listed, not refused. The images of PostgreSQL, Qdrant, Redis and the monitoring stack are not scanned | Met |

### Operations

| ID | Kind | Threat | Control | Test | Residual risk | Status |
|---|---|---|---|---|---|---|
| OP-1 | R, E | An operator reads a tenant's research | The `system_operator` role reads nothing through the API (`app/domain/identity/policy.py`) | `isolation/test_every_route.py`: `test_a_system_operator_reads_no_research` | T9 has the database itself. Access grants that are recorded and end by themselves (SEC-ID-3) do not exist | Partly |
| OP-2 | D, T | Data is lost | Encrypted backup sets of the database and the stored files, checksums, a private key that the host making the backups does not have (ADR-032); status file and alerts `BackupTooOld`, `BackupNotVerified` | `backend/tests/unit/test_backup_sets.py`; the drill in `.github/workflows/restore-drill.yml` loses everything every week and restores it | Up to 24 hours of work can be lost. The time to restore is not measured for a large installation. No copy at another place is made by itself, and the owner has to keep the two keys | Met for the mechanism. Schedule, keys and the copy elsewhere are set up at deployment |
| OP-3 | R | An attack is not noticed | Metrics, alerts and runbooks, with refused requests counted (`app/core/metrics.py`, `infrastructure/observability/`, `docs/operations/runbooks/`) | `tests/unit/test_monitoring_stack.py`, alert rule tests in `.github/workflows/observability.yml` | Alerts are shown in Grafana but sent to nobody until a deployment sets a receiver | Partly |
| OP-4 | I | Logs and traces hold research or tokens | A log record keeps only approved fields; exception text and SQL parameters are removed inside the process (`app/core/redaction.py`) | `tests/integration/test_observability.py`: `test_nothing_anybody_wrote_is_in_any_telemetry`; `tests/unit/test_oidc_tokens.py`: `test_tokens_are_not_written_to_the_log` | The web and desktop apps send no telemetry, so they are not covered | Met |

---

## 10. Decisions for the owner

### Overrides per project and explicit grants

**Today.** A role is held per organization and applies to all of its workspaces and projects. The tables `project_members` and `access_policies` exist, are under row-level security and are neither written nor read. Everybody with a role in an organization can read every project in it.

| Option | Effect |
|---|---|
| Keep it as it is | Simple to explain. Two groups that must not see each other's work need two organizations |
| Private projects: members only, administrators included or not | What research groups usually ask for. Every list, search, graph and index query must learn about projects, because papers are shared by a workspace |
| Full policies with allow and deny | Most flexible, hardest to understand and to test |

### Reviewing one's own work

**Today.** `org_admin` and `workspace_owner` may both write and review, so they can approve a claim, a merge or a hypothesis they wrote. `researcher` cannot review and `reviewer` cannot write, so for them the two are separate. The history shows who wrote and who approved.

| Option | Effect |
|---|---|
| Keep it as it is | A single person can use the product. The history shows a self-approval, and nobody is warned |
| Allow it, and mark it wherever the status is shown | Keeps small groups working and makes the weaker evidence visible |
| Refuse it | Strongest. A workspace with one active person can approve nothing |

### Others

| Question | Why it is open |
|---|---|
| Certificates for Windows and macOS installers (B2-11) | Costs money and needs an identity check of the owner |
| Separate database roles for the API and the workers (B3-6) | A second credential in every deployment |
| A native confirmation before the desktop app changes its server (B2-8) | One more click, against a script that would first have to get past the CSP |

---

## 11. What this review changed

| Finding | Severity | Fixed in |
|---|---|---|
| A name saved as a model endpoint could later point inside the network, and an endpoint could redirect there | High on hosted deployments, for an organization's administrator | `app/infrastructure/llm/egress.py` |
| An administrator could have a stored key sent to an address of their choice | High | `app/application/ai/service.py` |
| The runtime role could create tenants, users and administrators, and rewrite the shared registries | High once the API is broken, otherwise not reachable | Migration 0011 |
| A write to the vector index could replace the point of another tenant | Medium, not reachable through the API | `app/infrastructure/retrieval/qdrant.py` |
| An ID token was accepted if the provider also listed the API as its audience | Medium, depends on the provider | `app/infrastructure/identity/oidc.py` |
| The desktop window could navigate to any address | Medium, needs script in the webview | `apps/desktop/src-tauri/src/navigation.rs` |
| The API and the worker ran without a sign when connected as the schema owner, and the Compose API container held the owner's address | Medium | `app/infrastructure/postgres/database.py`, `app/worker.py`, `infrastructure/compose.yaml` |
| Functions that work across tenants could be called by every database role | Low | Migration 0011 |
| The answer for a workspace of another organization in the same tenant showed that it exists (403, not 404) | Low | `app/application/access.py` |
| The answer for a baseline entity of another workspace showed that it exists | Low | `app/application/analysis/hypotheses.py` |
| A system operator could list the names of workspaces | Low | `app/application/identity/service.py` |
| Database checks told whether an identifier of another tenant exists | Low, needs SQL access | Migration 0011 |
| An ingestion job could use the products of another workspace of its tenant | Low, needs a forged job | `app/application/ingestion/pipeline.py` |
| Code in the parser process could read the deployment's settings file, the environment of the worker and papers of other jobs | High once the PDF library is broken | `app/infrastructure/parsing/confinement.py` |
| Text that no reader can see was extracted and could be cited | High for the promise of evidence | `app/infrastructure/parsing/visibility.py` |
| A file that kills the worker was handed to one worker after the other without end | High for availability | `app/domain/ingestion/models.py` |
| Document text was not escaped in the prompts of extraction and support check, and two kinds of model calls had no token budget | Medium | `app/infrastructure/llm/prompting.py`, `metering.py` |
| Papers stayed in the temporary folder after a timeout or crash of the parser | Medium | `app/infrastructure/parsing/sandbox.py` |
| Small files could cost gigabytes or hours in the PDF library and in text patterns | Medium | `app/infrastructure/parsing/library_limits.py`, `app/domain/common/` |
| Exported CSV and Markdown carried formulas and markup of a paper | Medium, needs the person to open the file | `apps/web/src/lib/escaping.ts` |
| A title with an unusual character made the browser of everybody on the map ask a public font server | Low | `packages/scene/src/render/labelText.ts` |
| The body of an upload was read and stored for a while before the caller was identified, so anyone could fill the disk | High on hosted deployments | `app/api/guard.py` |
| The answer to a malformed request repeated its content, which could be a provider key | Medium, the key goes back only to its sender but may reach logs | `app/api/errors.py` |
| Any web page could reach a local API through a name that resolves to 127.0.0.1, where the development sign-in asks only for the name of a user | Medium, developers only | `app/api/protection.py` |
| Anyone could make the API query the database and the vector index without limit through the readiness check | Low | `app/application/system/readiness.py` |
| A refused or broken upload left its file in storage without a record | Low | `app/application/ingestion/service.py`, `app/infrastructure/storage/__init__.py` |

---

## 12. Review record

The exit gate of M11 needs a review by a person. Nobody has reviewed this document yet.

| Role | Name | Date | Decision | Notes |
|---|---|---|---|---|
| Owner | | | | |
| Security reviewer | | | | |

**Review again** when a boundary in §4 is added or moved, when a row changes to Open, before each release of the desktop app, and at least once a year.
