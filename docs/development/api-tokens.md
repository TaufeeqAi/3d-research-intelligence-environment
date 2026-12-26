# API tokens

How a script or another program uses the API: with a token of its own, never with a person's password. The decisions and their reasons are in [ADR-035](../adr/0035-api-tokens-for-programs-and-ending-sessions.md).

| Question | Answer |
|---|---|
| Who does a token act for? | The person who created it, in one organization |
| What may it do? | The part of that person's _present_ role that its scopes cover, and never more |
| How long does it live? | Until the end chosen when it was created, at most `RESEARCH_API_TOKEN_MAX_DAYS` days (90 by default) |
| How does it stop? | Revoke it, let it end, or lose the role. All of these act on the next request |
| Can the server show it again? | No. Only a hash is stored. If you lose it, rotate it |

---

## 1. Create one

In the web or desktop app: **Settings → Access and API tokens → New token**. Give it

- a **name** that says which program uses it, and where;
- the **scopes** it needs, and no more:

  | Scope | A program may |
  |---|---|
  | `read` | See papers, evidence, claims, conflicts and the graph; search, ask questions, look for gaps |
  | `write_library` | Upload papers, correct their details, start or repeat their processing |
  | `write_claims` | Add claims, notes, conflicts and hypotheses. They wait for a review like any other |
  | `manage_projects` | Create projects and choose their papers |

- one **workspace**, unless it really needs all of them;
- an **end**.

Copy the token when it is shown. It looks like this: `riat_` + 16 characters + `_` + 49 characters. The part up to the second `_` is not secret and appears in the list, so that you can tell which token was found somewhere.

**No token can** create, rotate or revoke tokens, end sessions, see the people of an organization, read or change provider keys and model choices, review, manage workspaces, export or delete. Sign in as a person for these.

### Where to keep it

In the secret store of the place where the program runs: the secrets of your CI, a password manager, or a file that only the program's account can read. Not in source code, not in a notebook, and not in an address: servers and browsers write addresses to logs.

---

## 2. Use it

Send it in the header of every request, in both sign-in modes of the server:

```text
Authorization: Bearer riat_...
```

The interactive description of every route is at `/api/docs` of the server.

### With curl

The examples read the token from the environment and hand the header to curl through its standard input, so that it does not appear in the list of running programs. They need bash, `jq` and curl 7.82 or newer.

```bash
# RESEARCH_API_TOKEN holds the token, RESEARCH_API the address, for example
# https://research.example.org/api/v1
api() {
  curl --silent --show-error --fail-with-body --header @- "$@" \
    <<<"Authorization: Bearer $RESEARCH_API_TOKEN"
}

# Who am I, and what may this token do?
api "$RESEARCH_API/me" | jq '{display_name, permissions: .roles[0].permissions}'

# The workspaces it may enter
api "$RESEARCH_API/workspaces" | jq --raw-output '.items[] | "\(.id)  \(.name)"'
```

Upload a paper (scope `write_library`). The same file uploaded twice is recognised and stored once:

```bash
WORKSPACE=$(api "$RESEARCH_API/workspaces" | jq --raw-output '.items[0].id')
api --form "file=@paper.pdf;type=application/pdf" --form title="An example paper" \
  "$RESEARCH_API/workspaces/$WORKSPACE/uploads" | jq '{paper_id, created, state: .job.state}'
```

### With Python

Only the standard library:

```python
import json
import os
import sys
import urllib.error
import urllib.request

API = os.environ["RESEARCH_API"]
TOKEN = os.environ["RESEARCH_API_TOKEN"]


def call(path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        API + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        problem = json.load(error)
        # Say what the server said. Do not print the request: it holds the token.
        sys.exit(f"{path}: {problem['status']} {problem['code']}: {problem['detail']}")


def papers(workspace_id: str):
    """Every paper of a workspace, page by page."""
    offset, size = 0, 100
    while True:
        page = call(f"/workspaces/{workspace_id}/papers?limit={size}&offset={offset}")["items"]
        yield from page
        if len(page) < size:
            return
        offset += size


for workspace in call("/workspaces")["items"]:
    titles = [paper["title"] for paper in papers(workspace["id"])]
    print(f"{workspace['name']}: {len(titles)} papers")
    for title in titles:
        print("  -", title)
```

### What the answers mean

| Status and `code` | Meaning | Do |
|---|---|---|
| `401 unauthenticated`: _this API token was revoked_, _has expired_, _was replaced by a new one_ | The token is right and has ended | Create or fetch a new one. Do not repeat the request |
| `401 unauthenticated`: _the API token is not valid_ | Mistyped or cut, or its owner has no access any more | Check the value; ask its owner |
| `401 unauthenticated`: _this organization does not allow API tokens_ | An administrator turned tokens off | Ask them |
| `403 permission_denied` | A scope is missing, the owner's role does not allow it, or the action is only for people | Create a token with the scope, if a program should do this |
| `404 not_found` | Not there, or not in the workspace this token is for | |

A program that goes on using a dead token is noted in the audit trail once an hour. Let it stop at the first `401`.

---

## 3. Rotate and revoke

**Rotate** a token before it ends, and at least as often as your rules say. In the list: _Actions → Rotate_. You get a new token with the same name and scopes, and choose how long the old one goes on working (one day unless you say otherwise, at most seven). Change the program within that time. The list shows when it was last used, to about a minute.

**Somebody else may have it?** Revoke it, or rotate it and let the old one stop at once. Then see [An API token leaked](../operations/runbooks/leaked-api-token.md).

**For administrators of an organization**, the same page lists every token for the organization with its owner, and can revoke one, or turn API tokens off for everybody. Nobody but the owner ever sees a token.

After the server was restored from a backup, every token has ended and programs need new ones ([why](../adr/0035-api-tokens-for-programs-and-ending-sessions.md#after-a-restore)).

---

## 4. Trying it on your machine

The development sign-in works for creating a token without the web app. This makes one for the first workspace of `alice` that can read and upload, for one day ([local setup](local-setup.md) creates that user):

```bash
RESEARCH_API=${RESEARCH_API:-http://127.0.0.1:8000/api/v1}
dev() { curl --silent --show-error --fail-with-body --header "X-Dev-Subject: alice" "$@"; }

ORGANIZATION=$(dev "$RESEARCH_API/me" | jq --raw-output '.roles[0].organization_id')
WORKSPACE=$(dev "$RESEARCH_API/workspaces" | jq --raw-output '.items[0].id')
RESEARCH_API_TOKEN=$(
  jq --null-input --arg organization "$ORGANIZATION" --arg workspace "$WORKSPACE" \
    '{organization_id: $organization, workspace_id: $workspace, name: "trying it out",
      scopes: ["read", "write_library"], expires_in_days: 1}' |
    dev --json @- "$RESEARCH_API/api-tokens" | jq --raw-output .secret
)
export RESEARCH_API RESEARCH_API_TOKEN
```

Every block on this page was run against a local server on 2026-12-24, in the order: section 4, curl, Python.
