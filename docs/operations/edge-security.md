# Edge security

What stands between the internet and the API: what a deployment has to provide, what the product does itself, and how to change the limits. The reasons are in [ADR-034](../adr/0034-request-limits-and-web-protection.md).

```text
browser, desktop app
        │  https
        ▼
  proxy of the deployment      TLS, limits per connection, protection against large floods
        │  http, X-Forwarded-For, X-Forwarded-Proto, Host unchanged
        ▼
  web server (apps/web)        the web app, its headers; passes /api on
        │  http
        ▼
  API                          who asks, how often, how much, how long
        │
        ▼
  Redis                        the counts, shared by all API processes
```

## 1. What a deployment has to provide

The product does not end TLS. Without the following it is **not** safe on a public network.

| What | Why |
|---|---|
| TLS 1.2 or newer with a valid certificate, and a redirect from http to https | Tokens and papers travel in every request (SEC-DP-1) |
| `Host` passed on unchanged | The API answers only to its own names, and compares the origin of a page with them |
| `X-Forwarded-For` and `X-Forwarded-Proto` **set**, not passed on from the client | Otherwise a client chooses the address it is counted under |
| A limit for connections and requests per address, far above ours (for example 100 connections) | The API can only refuse what reaches it |
| A limit for headers (32 KiB) and for bodies (the upload limit and 1 MiB) | The API's own server has no limit for headers before it has read them |
| No buffering for `text/event-stream`, and a read timeout of at least 60 seconds | Streamed answers send a sign of life every 15 seconds |
| A timeout of at least 10 minutes for the start of an answer below `/api` | Questions to a model without streaming take minutes |
| The API, Redis, PostgreSQL, Qdrant and the object storage not reachable from outside | Only the web server is meant to be |

An example for nginx, for a server that also provides TLS:

```nginx
limit_conn_zone $binary_remote_addr zone=per_address:10m;

server {
    listen 443 ssl;
    server_name research.example.org;
    ssl_protocols TLSv1.2 TLSv1.3;
    # ssl_certificate and ssl_certificate_key

    limit_conn per_address 100;
    client_max_body_size 51m;
    large_client_header_buffers 4 32k;
    server_tokens off;

    location / {
        proxy_pass http://web:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_read_timeout 610s;
    }
}
```

## 2. Settings that are required

Staging and production do not start without the first four.

| Setting | Value |
|---|---|
| `RESEARCH_RATE_LIMIT_STORE` | `redis` |
| `RESEARCH_REDIS_URL` | `rediss://:<password>@<host>:6379/0`. Give Redis a password when anything else can reach it |
| `RESEARCH_RATE_LIMIT_SECRET` | At least 32 random characters, the same for every API process: `openssl rand -hex 32`. Changing it only resets the counts per address |
| `RESEARCH_ALLOWED_HOSTS` | The names of this server, such as `["research.example.org"]`; `"*.example.org"` for every name below one |
| `RESEARCH_TRUSTED_PROXIES` | The addresses or networks of **every** proxy between client and API, such as `["10.0.3.0/24"]` |
| `RESEARCH_CORS_ORIGINS` | Only origins that are not the server's own: the desktop app, and a web app on another name |

The web server reads three variables: `WEB_API_UPSTREAM` (the API as host:port), `WEB_CONNECT_SRC` (the origin of the OpenID provider, and of the API when it has another name) and `WEB_TRUSTED_PROXIES` (the proxies in front of it, separated by spaces).

### Trusted proxies

The API starts at the other end of the connection. If that is a trusted proxy, it believes the **last** entry of `X-Forwarded-For`, which that proxy added, and goes on as long as the entries are trusted proxies themselves. Everything before that was written by the client and is ignored.

- **Too few named:** everybody is counted under the address of the proxy and shares the limits for public requests and failed sign-ins. People see "Too many requests from this network".
- **Too many named:** clients in these networks can choose their address. Never name a network that clients are in. `0.0.0.0/0` is refused.

To check, send `curl -H 'X-Forwarded-For: 198.51.100.1' https://research.example.org/api/v1/meta` more often than `RESEARCH_LIMIT_PUBLIC` allows, with another address each time. It has to be refused all the same.

## 3. Limits

All are settings; `.env.example` lists them with their defaults.

| Limit | Setting | Answer |
|---|---|---|
| Requests per minute (exports per hour) of a person and of a tenant | `RESEARCH_LIMIT_READS`, `_WRITES`, `_SEARCHES`, `_UPLOADS`, `_MODEL_WORK`, `_EXPORTS` | 429 `rate_limited` |
| Requests per minute of an address | `RESEARCH_LIMIT_PUBLIC`, `RESEARCH_LIMIT_FAILED_SIGN_INS` | 429 `rate_limited` |
| Requests that run at once, of a person and of a tenant | `RESEARCH_AT_ONCE_UPLOADS`, `_MODEL_WORK`, `_EXPORTS` | 429 `too_many_at_once` |
| The same for one API process | the third number of these | 503 `server_busy` |
| Size of a request without a file, and of a file | `RESEARCH_REQUEST_MAX_BYTES`, `RESEARCH_UPLOAD_MAX_BYTES` | 413 `payload_too_large` |
| Size of the address and headers | `RESEARCH_REQUEST_MAX_HEADER_BYTES` | 431 `headers_too_large` |
| Time for a request to arrive | `RESEARCH_REQUEST_PAUSE_SECONDS`, `RESEARCH_REQUEST_UPLOAD_SECONDS` | 408 `request_timeout` |
| Time until an answer starts | `RESEARCH_REQUEST_ANSWER_SECONDS`, `RESEARCH_REQUEST_MODEL_ANSWER_SECONDS` | 504 `answer_timeout` |

A 429 or 503 of a limit says in `Retry-After` how many seconds to wait. Counted answers carry `RateLimit-Policy` and `RateLimit`, for example `"reads";r=1187;t=1`: 1,187 requests left, all of them back in one second. The web and desktop apps wait by themselves and say so.

### Change a limit

1. Look at "Requests refused by a limit" on the API dashboard, or at `sum by (reason) (rate(research_http_requests_refused_total[5m]))`.
2. `rate_limit`: the answer names the class and whether the person or the organization reached it. Raise that number. A person may not have more than their tenant.
3. `concurrency_limit` with 503: one process is full. Start another API process before you raise the third number. Together, the three classes should leave at least 8 of the 40 threads of a process free.
4. Restart the API processes. The counts in Redis go on.

To forget all counts, for example after a mistake in a script, delete the keys `limits:*` in Redis.

### When Redis is lost

The API goes on. Each process counts for itself and allows `RESEARCH_RATE_LIMIT_FALLBACK_SHARE` of every limit. Set it to one divided by the number of API processes to keep the total. The log says `limits.shared_store_lost` once per process, and `limits.shared_store_back` at the end; every five seconds one request finds out, and takes up to a second longer. See [A dependency is down](runbooks/dependency-down.md).

## 4. The web app

`apps/web/Dockerfile` builds the image; the `app` profile of `infrastructure/compose.yaml` runs it on <http://127.0.0.1:8088>. It runs as user 10001, with a read-only file system and no capabilities.

- **Content security policy.** Scripts only from the server itself. `connect-src` allows the server itself and what `WEB_CONNECT_SRC` names. If sign-in fails with "Refused to connect" in the browser's console, the provider's origin is missing there.
- **Caching.** Files below `/assets` have a hash in their name and are kept for a year. The page itself is asked for at every visit, so an update is seen at once.
- **HTTPS only.** `Strict-Transport-Security` is sent when the proxy says that the request came over https. Browsers remember it for a year. The API sends its own outside local use; `RESEARCH_HSTS_SECONDS` sets the time there, and 0 leaves it out.

After a change to the web app, its server or its policy:

```sh
pnpm --filter @research/web build:server
docker build -f apps/web/Dockerfile --build-context site=apps/web/dist -t research-web .
docker run -d --rm --name web-check -p 127.0.0.1:8088:8080 \
  --add-host host.docker.internal:host-gateway -e WEB_API_UPSTREAM=host.docker.internal:18099 research-web
node apps/web/scripts/check-server.mjs http://127.0.0.1:8088 18099
docker stop web-check
```

With an API behind it, `node apps/web/scripts/check-in-browser.mjs http://127.0.0.1:8088 /sign-in` opens pages in an installed Chrome, Chromium or Edge and reports what the policy stopped.

## 5. What is told to everybody

`GET /api/v1/health` and `GET /api/v1/meta` name the version of the server on purpose: the desktop app needs it to know whether they fit together. Nothing else names a product or a version. The API description is off in staging and production; `RESEARCH_API_DOCS=true` switches it on.
