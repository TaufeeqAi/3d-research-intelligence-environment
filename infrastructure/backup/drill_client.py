"""The people of the restore drill: they use the application over its API, like anybody else.

``drill.py`` runs this file in a container next to the API. Only the standard library, and the PDF
writer of the backend's tests (``pdf.py``, mounted beside it), so that every paper is synthetic.

    seed      read the tenants from standard input, fill each with papers, a project, a reviewed
              claim, an answered question, a stored provider key and a community index
    upload    upload papers and do not wait for them
    wait      wait until no job is open; print how each one ended
    describe  print what each tenant sees; the same before the backup and after the restore
    delete    delete the first tenant's other workspace, and wait until that is done
    gone      make sure that it cannot be opened any more
    provider  a stand-in for a model provider, which accepts one key

Input and output are JSON.
"""

import http.server
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

import pdf

API = os.environ.get("DRILL_API_URL", "http://api:8000") + "/api/v1"
PROVIDER_PORT = 8900
FINISHED = {"COMPLETED", "FAILED", "NEEDS_REVIEW", "CANCELLED"}
WAIT_SECONDS = 900
WITHDRAWN = "Withdrawn study"

PAPERS = {
    "sample": lambda marker: pdf.sample_paper(marker=marker),
    "second": lambda marker: pdf.second_paper(marker=marker),
    "table": lambda marker: pdf.table_paper(f"Frame Forecaster {marker}", "FrameNet-X", "Kitchen",
                                            "61.4"),
}  # fmt: skip


class ClientError(Exception):
    pass


def call(
    method: str, path: str, subject: str, body: Any = None, *, expected: tuple[int, ...] = (200,)
) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    return _send(method, path, subject, data, "application/json", expected)


def _send(
    method: str,
    path: str,
    subject: str,
    data: bytes | None,
    content_type: str,
    expected: tuple[int, ...],
) -> Any:
    request = urllib.request.Request(  # noqa: S310 - the address of the drill's own API
        API + path,
        data=data,
        method=method,
        headers={"X-Dev-Subject": subject, "Content-Type": content_type},
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
            status, content = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, content = error.code, error.read()
    if status not in expected:
        raise ClientError(f"{method} {path}: {status} {content[:500]!r}")
    return json.loads(content) if content else None


def upload(lab: dict[str, Any], kind: str, marker: str) -> dict[str, Any]:
    boundary = uuid.uuid4().hex
    data = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="paper.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode()
    data += PAPERS[kind](marker) + f"\r\n--{boundary}--\r\n".encode()
    path = f"/workspaces/{lab['workspace']}/uploads"
    content_type = f"multipart/form-data; boundary={boundary}"
    result = _send("POST", path, lab["admin"], data, content_type, (201,))
    return {"paper": result["paper_id"], "job": result["job"]["id"]}


def jobs(lab: dict[str, Any]) -> dict[str, str]:
    found = call("GET", f"/workspaces/{lab['workspace']}/ingestion-jobs", lab["admin"])
    return {item["id"]: item["state"] for item in found["items"]}


def wait(labs: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    end = time.monotonic() + WAIT_SECONDS
    while True:
        states = {lab["name"]: jobs(lab) for lab in labs}
        if all(state in FINISHED for lab in states.values() for state in lab.values()):
            return states
        if time.monotonic() > end:
            raise ClientError(f"jobs are still open after {WAIT_SECONDS} s: {states}")
        time.sleep(1)


# --------------------------------------------------------------------------------- seeding
def seed(tenants: list[dict[str, Any]], provider_key: str) -> list[dict[str, Any]]:
    labs = []
    for number, tenant in enumerate(tenants):
        admin = tenant["admin"]
        workspace = call(
            "POST",
            "/workspaces",
            admin,
            {"organization_id": tenant["organization_id"], "name": "World models"},
            expected=(201,),
        )
        lab = {**tenant, "workspace": workspace["id"]}
        base = f"/workspaces/{lab['workspace']}"
        lab["project"] = call(
            "POST", f"{base}/projects", admin, {"name": "Video prediction"}, expected=(201,)
        )["id"]
        # The tenants own the same first paper, so a mix-up of the two would show.
        kinds = ("sample", "second", "table") if number == 0 else ("sample", "second")
        for kind in kinds:
            paper = upload(lab, kind, "drill" if kind == "sample" else f"drill-{number}")["paper"]
            call("PUT", f"{base}/projects/{lab['project']}/papers/{paper}", admin, expected=(204,))
        labs.append(lab)
    states = wait(labs)
    if any(state != "COMPLETED" for lab in states.values() for state in lab.values()):
        raise ClientError(f"the first papers were not all ingested: {states}")

    for lab in labs:
        admin, base = lab["admin"], f"/workspaces/{lab['workspace']}"
        # A version that is known by its checksum only: a record without a file, and legitimate.
        known = call("POST", f"{base}/papers", admin, {"title": "Known by its checksum",
                     "publication_type": "preprint"}, expected=(201,))  # fmt: skip
        call("POST", f"{base}/papers/{known['id']}/versions", admin,
             {"version_label": "v1", "source": "other", "sha256": "ab" * 32,
              "byte_size": 1000}, expected=(201,))  # fmt: skip
        _review_a_claim(lab)
        run = call(
            "POST",
            f"{base}/projects/{lab['project']}/research-runs",
            admin,
            {"question": "What FVD does WorldSim reach?"},
            expected=(201,),
        )
        if not run["answer"] or not run["answer"].get("statements"):
            raise ClientError(f"the question was not answered: {run['status']} {run['error']}")
        call(
            "POST",
            f"/organizations/{lab['organization_id']}/ai/credentials",
            admin,
            {
                "provider": "openai_compatible",
                "label": "Lab endpoint",
                "api_key": provider_key,
                "base_url": f"http://provider:{PROVIDER_PORT}/v1",
            },
            expected=(201,),
        )
    _build_communities(labs[0])
    labs[0]["withdrawn"] = _withdrawn_study(labs[0])
    return labs


def _withdrawn_study(lab: dict[str, Any]) -> str:
    """Another workspace with a paper of its own, which is deleted later."""
    body = {"organization_id": lab["organization_id"], "name": WITHDRAWN}
    made: str = call("POST", "/workspaces", lab["admin"], body, expected=(201,))["id"]
    study = {**lab, "workspace": made}
    upload(study, "second", "withdrawn")
    [states] = wait([study]).values()
    if set(states.values()) != {"COMPLETED"}:
        raise ClientError(f"the paper of the other workspace was not ingested: {states}")
    return made


def delete(lab: dict[str, Any]) -> None:
    path = f"/workspaces/{lab['withdrawn']}/deletion"
    asked = call("POST", path, lab["admin"], {"confirm_name": WITHDRAWN}, expected=(202,))
    end = time.monotonic() + WAIT_SECONDS
    while True:
        found = call("GET", "/deletions", lab["admin"])["items"]
        state = next(item["state"] for item in found if item["id"] == asked["id"])
        if state == "completed":
            return
        if time.monotonic() > end:
            raise ClientError(f"the deletion is still {state} after {WAIT_SECONDS} s")
        time.sleep(1)


def gone(lab: dict[str, Any]) -> None:
    call("GET", f"/workspaces/{lab['withdrawn']}", lab["admin"], expected=(403, 404))


def _review_a_claim(lab: dict[str, Any]) -> None:
    base = f"/workspaces/{lab['workspace']}/claims"
    for summary in call("GET", base, lab["admin"])["items"]:
        claim = call("GET", f"{base}/{summary['id']}", lab["admin"])
        if claim["evidence"]:
            path = f"{base}/{claim['id']}"
            link = claim["evidence"][0]["id"]
            call("POST", f"{path}/evidence/{link}/decision", lab["admin"], {"confirmed": True})
            call("POST", f"{path}/reviews", lab["admin"], {"to_status": "human_verified"})
            return
    raise ClientError("there is no claim with evidence to review")


def _build_communities(lab: dict[str, Any]) -> None:
    path = f"/workspaces/{lab['workspace']}/graphrag"
    call("POST", f"{path}/builds", lab["admin"], expected=(202,))
    end = time.monotonic() + WAIT_SECONDS
    while call("GET", path, lab["admin"])["current"] is None:
        if time.monotonic() > end:
            raise ClientError("the community index was not built")
        time.sleep(1)


# ------------------------------------------------------------------------------ describing
def describe(labs: list[dict[str, Any]], leave_out: list[str]) -> dict[str, Any]:
    """Everything a person would miss, without what a restore may change: the derived data, and
    the papers in ``leave_out``, which were still being processed."""
    result: dict[str, Any] = {}
    for lab in labs:
        admin, base = lab["admin"], f"/workspaces/{lab['workspace']}"
        papers = [
            paper
            for paper in call("GET", f"{base}/papers?limit=200", admin)["items"]
            if paper["id"] not in leave_out
        ]
        versions = {
            version["id"]: version["primary_asset"]
            for paper in papers
            for version in call("GET", f"{base}/papers/{paper['id']}/versions", admin)["items"]
        }
        claims = []
        resolved = 0
        for version in versions:
            query = f"{base}/claims?limit=200&paper_version_id={version}"
            for summary in call("GET", query, admin)["items"]:
                claim = call("GET", f"{base}/claims/{summary['id']}", admin)
                claims.append(claim)
                for link in claim["evidence"]:
                    span = call("GET", f"{base}/spans/{link['evidence_span_id']}/resolution", admin)
                    if not span["resolved"]:
                        raise ClientError(f"evidence does not resolve: {span['rules']}")
                    resolved += 1
        project = f"{base}/projects/{lab['project']}"
        others = [other for other in labs if other is not lab]
        for other in others:
            call("GET", f"/workspaces/{other['workspace']}", admin, expected=(403, 404))
        result[lab["name"]] = {
            "me": call("GET", "/me", admin),
            "papers": sorted(papers, key=lambda paper: paper["id"]),
            "files": {key: versions[key] for key in sorted(versions)},
            "claims": sorted(claims, key=lambda claim: claim["id"]),
            "evidence_resolved": resolved,
            "answers": call("GET", f"{project}/research-runs", admin)["items"],
            "provider_keys": call("GET", f"{base}/ai", admin)["credentials"],
        }
    return result


def search(labs: list[dict[str, Any]]) -> dict[str, Any]:
    """A search through the API, and the first hit with the place it cites."""
    found = {}
    for lab in labs:
        path = f"/workspaces/{lab['workspace']}/projects/{lab['project']}/search"
        hits = call("POST", path, lab["admin"], {"query": "WorldSim reaches an FVD"})["hits"]
        if not hits:
            raise ClientError("the search found nothing")
        first = hits[0]
        found[lab["name"]] = {
            key: first[key] for key in ("paper_title", "version_label", "page_start", "section")
        }
    return found


# ------------------------------------------------------------------------ a model provider
def provider(key: str) -> None:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            allowed = self.headers.get("Authorization") == f"Bearer {key}"
            body = {"data": [{"id": "drill-model", "object": "model"}]} if allowed else {}
            data = json.dumps(body).encode()
            self.send_response(200 if allowed else 401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    http.server.ThreadingHTTPServer(("0.0.0.0", PROVIDER_PORT), Handler).serve_forever()  # noqa: S104


def main() -> int:
    command = sys.argv[1]
    if command == "provider":
        provider(os.environ["DRILL_PROVIDER_KEY"])
        return 0
    given = json.load(sys.stdin)
    result: Any
    try:
        if command == "seed":
            result = seed(given["tenants"], os.environ["DRILL_PROVIDER_KEY"])
        elif command == "upload":
            result = [upload(given["lab"], kind, given["marker"]) for kind in given["kinds"]]
        elif command == "jobs":
            result = {lab["name"]: jobs(lab) for lab in given["labs"]}
        elif command == "wait":
            result = wait(given["labs"])
        elif command == "describe":
            result = describe(given["labs"], given.get("leave_out", []))
        elif command in ("delete", "gone"):
            result = {"delete": delete, "gone": gone}[command](given["lab"])
        elif command == "search":
            result = search(given["labs"])
        else:
            raise ClientError(f"unknown command {command}")
    except ClientError as failure:
        sys.stderr.write(f"{command}: {failure}\n")
        return 1
    json.dump(result, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
