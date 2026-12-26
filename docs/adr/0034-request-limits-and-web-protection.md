# ADR-034: Request limits before the work, and a web server of our own for the web app

| Field | Value |
|---|---|
| ID | ADR-034 |
| Title | Request limits before the work, and a web server of our own for the web app |
| Status | Proposed |
| Date | 2026-12-24 |
| Deciders | Principal architecture (pending approval), product owner |
| Milestone | M11 Security and reliability hardening |

## Context

Until M11 the API answered whoever asked, as often as they asked. The threat model listed that as open (B1-13). Uploads had a size limit, but it was checked after the whole file had arrived. FastAPI reads the body of a request before it finds out who sent it, so a stranger could make the server write files of any size to its disk only to be told to sign in.

Some requests cost far more than others: a question to a model costs money and minutes, a list of papers a millisecond. The API runs synchronous handlers in a pool of 40 threads per process, which slow requests can use up for everybody.

The web app had no server of its own. Nothing defined which headers it is delivered with, and it had no content security policy (B1-9).

## Problem

How are floods, oversized bodies and expensive work limited without getting in the way of people, across several API processes, and what delivers the web app with a policy that fits what it really loads?

## Decision

**Where a request is checked**

- Every route must use `GuardedRoute` (`backend/app/api/guard.py`). It signs the caller in, counts the request, takes a place for long work and compares the announced size, in this order, **before** a byte of the body is read.
- Every operation must belong to one class in `backend/app/api/classes.py`: reads, writes, searches, uploads, model work, exports, public or exempt. A test compares the list with the routes of the application. An operation without a class is limited like model work.
- Health checks are exempt. Readiness asks its dependencies at most once a second, whoever asks.

**How often**

- Limits hold per person and per tenant. Requests without sign-in, and failed attempts to sign in, are limited per network address.
- The algorithm is the generic cell rate algorithm: a bucket that refills evenly. One number per bucket is stored. A person can use the whole amount at once and never gets more than it per window.
- A failed sign-in over the limit is refused with 429. A valid one is **never** refused because of its address: a university may have one address for everybody, and otherwise one person with a loop could lock out all others.
- `X-Forwarded-For` must be believed only when a proxy named in `RESEARCH_TRUSTED_PROXIES` wrote it. An IPv6 client is counted by its /64 network.

**How many at once**

- Uploads, model work and exports hold a place while they run, per person, tenant and process. Work that outlives its request, such as a streamed answer whose reader hung up, or a handler that was answered with a timeout, keeps its place until it has ended.

**Where the counts live**

- In Redis when several processes run; staging and production do not start without it. Each decision is one Lua script on the clock of Redis. Local work and tests count inside the process, with the same algorithm.
- Keys hold tenant and user identifiers, or a keyed hash of an address, and end with their window. No token, name or address is stored.
- **When Redis cannot be reached, the API goes on.** Each process counts for itself with a share of every limit (a quarter by default). Redis is asked again every five seconds. The loss and the return are logged once each, and `research_dependency_ready{dependency="limit_store"}` shows them.

**How large and how long**

- Bodies are counted as they arrive, whatever was announced: 1 MiB for JSON, the upload limit and 64 KiB for a file. JSON may have 16 levels and 20,000 values. Text that cannot be stored (NUL, half of a surrogate pair) is refused.
- A request may pause for 30 seconds while it arrives, and an upload may take 15 minutes. An answer has to start within a minute, one that needs a model within ten. An answer that has started is not cut while its reader takes it.

**What every answer carries**

- Security headers are set in one middleware outside of everything that can answer, so errors, refusals and streams carry them. Answers are not stored by browsers or proxies unless a route says otherwise.
- The API refuses requests from pages of origins that are not listed, and, outside of tests, requests to names that are not its own.
- `/api/docs` and the OpenAPI document are off in staging and production.

**The web app**

- It is delivered by Caddy in a small image that runs without root and without any capability (`apps/web/Dockerfile`, `apps/web/Caddyfile`), which also passes `/api` on, so that the app and the API share one origin.
- We build Caddy ourselves, with the modules the configuration uses (`apps/web/server/main.go`), and put it into an empty image. The scan of the official image found flaws in Go and its libraries that were fixed weeks before Caddy's next release. Here Dependabot proposes each fix, and there is no shell and no system library that would need any.
- Scripts come only from that server: no inline script, no `eval`, no other host. The OpenID provider's origin is added to `connect-src` by configuration.
- When the server asks to wait, the web app must wait as long as it was told and say so. It must not send the request again earlier.

### Default numbers

Measured on 2026-12-24 with the built app in a real browser. Opening a page from nothing takes about 8 requests. A deliberately busy minute (24 page changes, typing in the command palette, the 3D map in five views) made 55 reads, 2 searches and 1 public request. An open overview page asks 12 times a minute. Following uploads makes up to 300 requests a minute, however many papers there are.

| Class | Per person | Per tenant | Reasoning |
|---|---|---|---|
| Reads | 1,200 / min | 12,000 / min | Twenty times a busy minute; a dozen tabs and a folder of papers together stay below half |
| Searches | 240 / min | 1,200 / min | Each may read a whole graph or file; still four a second for one person |
| Writes | 240 / min | 2,400 / min | Four decisions a second, faster than anybody reviews |
| Uploads | 120 / min | 600 / min | Uploads go one after another; a folder takes a little longer instead of failing |
| Model work | 30 / min | 200 / min | One every two seconds; the budget per run limits the cost of each |
| Exports | 30 / hour | 100 / hour | An export reads everything a workspace has |
| Public | 300 / min per address | | One request per page load, for many people behind one address |
| Failed sign-ins | 120 / min per address | | Tokens cannot be guessed; this keeps the noise down |

At once, per person, tenant and process: uploads 4, 12, 8; model work 3, 12, 16; exports 2, 6, 8. Together one process gives these at most 32 of its 40 threads, so that pages still open while everything else is busy.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Limits only in the reverse proxy | A proxy sees addresses, not people or tenants, and does not know what a request costs. It is still needed against floods that are larger than the API can refuse (see the operations page). |
| A library (`slowapi`, `limits`, `fastapi-limiter`) | They run as decorators or dependencies, so after the body was read. None combines quotas per person and tenant in one step, places for long work and a fallback. What was needed is a few hundred lines. |
| A counter per calendar minute | Lets twice the amount through around the full minute, and then refuses everybody at once. |
| A log of all requests in the window | Exact, but stores every request; one number is enough. |
| Refusing everything while Redis is down | Turns the loss of a cache into an outage. |
| Allowing everything while Redis is down | Whoever can overload Redis switches the limits off. |
| PostgreSQL as the store | A write for every read, on the database the limits are meant to protect. |
| `max_body_size` of FastAPI | Limits the size, but after the caller was not yet asked who they are, and without a limit for time. |
| The official Caddy image | Nothing to build. But its fixes wait for the next release, and the scan in CI would fail until then. |
| nginx instead of Caddy | Equally good. It cannot serve prepared Brotli files without a module, and hiding its name needs another one. |
| The API serves the web app | One process less, but a slow handler would then keep people from loading the page that says so. |

## Consequences

**Positive**

- A stranger costs the server almost nothing: they are refused after the headers.
- One tenant cannot take the threads, the disk or the model budget of the others.
- A new route cannot be forgotten: it fails a test until somebody has thought about its cost.

**Negative / costs**

- Every request asks Redis once, and long work twice more (to take a place and to give it back).
- Redis is now needed by a deployment, and there are 25 more settings.
- `GuardedRoute` signs the caller in through FastAPI's `solve_dependencies`, which is not a documented interface. The tests fail if an update changes it.
- Handlers cannot be stopped. A request that was answered with a timeout goes on, and may still be stored.

## Security implications

Closes B1-13 and the open part of B1-9 of the threat model. Residual risks:

- A flood that fills the network never reaches these limits. The proxy or the network provider has to stop it.
- After an early refusal, uvicorn reads the rest of the body and drops it. That costs bandwidth, not disk or memory.
- Everybody behind one address shares the limit for failed sign-ins and for public requests.
- While Redis is down, several processes together may allow more or less than one limit.
- Styles may be inline in the web app. An injected style can change how a page looks but runs nothing.

## Operational implications

Redis needs no backup and may be emptied at any time: everybody starts with full limits. Settings, tuning and what a proxy has to provide are in [Edge security](../operations/edge-security.md). `DependencyDown` names `limit_store` when Redis is lost.

## Migration implications

No database change. A deployment has to set `RESEARCH_RATE_LIMIT_STORE`, `RESEARCH_REDIS_URL`, `RESEARCH_RATE_LIMIT_SECRET`, `RESEARCH_ALLOWED_HOSTS` and, behind a proxy, `RESEARCH_TRUSTED_PROXIES` before it starts this version. To go back, start the version before; nothing stored depends on it.

## Validation criteria

- [x] Every operation has a class, and every route is guarded: `backend/tests/unit/test_request_classes.py`
- [x] Bodies of strangers are not read; sizes, pauses and timeouts hold: `backend/tests/unit/test_request_guard.py`, `backend/tests/unit/test_served_over_http.py`
- [x] Redis and memory decide the same, processes count together, and the API survives the loss of Redis: `backend/tests/integration/test_limit_store.py`
- [x] A client cannot choose the address it is counted under: `backend/tests/unit/test_client_address.py`
- [x] Every answer carries the headers, foreign pages and names get nothing: `backend/tests/unit/test_request_protection.py`
- [x] Failed uploads leave no file behind: `backend/tests/integration/test_request_edges.py`
- [x] The container delivers the app with its headers, and a browser finds nothing that the policy stops: `.github/workflows/web-container.yml`
- [x] The web app waits as it is told: `apps/web/src/test/waiting.test.tsx`

## Reconsider when

- `research_http_requests_refused_total{reason="rate_limit"}` shows refusals of people who use the app normally.
- One API process has more than 40 threads, or handlers become asynchronous: the places per process depend on it.
- A tenant needs limits of its own.

## Related documents

- [Edge security](../operations/edge-security.md)
- [Security requirements and data governance](../security/security-and-data-governance.md) §13
- [Threat model](../security/threat-model.md)
- [ADR-029](0029-desktop-connection-sign-in-and-updates.md), [ADR-033](0033-self-hosted-monitoring-stack.md)
