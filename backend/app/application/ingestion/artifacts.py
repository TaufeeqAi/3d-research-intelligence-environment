"""Object keys and formats of the artifacts that ingestion stages hand to one another.

Every artifact is written once and never changed. Its key is derived from the tenant, the
workspace and the record it belongs to, so it can be found again from the database alone.
"""

import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from app.domain.extraction.contracts import SupportVerdict
from app.domain.extraction.verification import VerificationPlan


def workspace_prefix(tenant_id: UUID, workspace_id: UUID) -> str:
    """What every key of a workspace starts with. The final slash is part of it: without one,
    a name that merely begins the same way would match too."""
    return f"tenants/{tenant_id}/workspaces/{workspace_id}/"


def parse_output_key(tenant_id: UUID, workspace_id: UUID, parse_run_id: UUID) -> str:
    return f"{workspace_prefix(tenant_id, workspace_id)}parse-runs/{parse_run_id}/document.json.gz"


def extraction_output_key(tenant_id: UUID, workspace_id: UUID, run_id: UUID) -> str:
    return f"{workspace_prefix(tenant_id, workspace_id)}extraction-runs/{run_id}/output.json"


def verification_key(tenant_id: UUID, workspace_id: UUID, run_id: UUID) -> str:
    return f"{workspace_prefix(tenant_id, workspace_id)}extraction-runs/{run_id}/verification.json"


def dump(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")


def load(blob: bytes) -> dict[str, Any]:
    data = json.loads(blob)
    if not isinstance(data, dict):
        raise ValueError("artifact is not a JSON object")
    return data


def verification_record(
    plan: VerificationPlan,
    verdicts: Mapping[str, SupportVerdict],
    verifier: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Everything PERSISTING needs, frozen at verification time.

    Persisting reads this record instead of verifying again, so what a reviewer approved in
    NEEDS_REVIEW is exactly what gets stored.
    """
    items: list[dict[str, Any]] = []
    for item in plan.items:
        checks: list[dict[str, Any]] = []
        for check in item.checks:
            evidence = check.evidence
            key = f"{item.kind}:{item.index}:{evidence.key}"
            verdict = verdicts.get(key)
            checks.append(
                {
                    "key": evidence.key,
                    "span_kind": evidence.span_kind.value,
                    "text": evidence.text,
                    "page_start": evidence.page_start,
                    "page_end": evidence.page_end,
                    "char_start": evidence.match.char_start if evidence.match else None,
                    "char_end": evidence.match.char_end if evidence.match else None,
                    "boxes": [b.as_json() for b in evidence.match.bounding_boxes]
                    if evidence.match
                    else [],
                    "table_ordinal": evidence.table_ordinal,
                    "cell": {"row": evidence.cell.row, "column": evidence.cell.column}
                    if evidence.cell
                    else None,
                    "cell_box": list(evidence.cell.box)
                    if evidence.cell and evidence.cell.box
                    else None,
                    "rules": list(evidence.rules),
                    "V1": {"outcome": "passed", "rules": list(evidence.rules)},
                    "V2": check.numeric.as_json(),
                    "V3": {
                        "outcome": "passed" if verdict.supported else "failed",
                        "verdict": verdict.verdict,
                        "reason": verdict.reason,
                    }
                    if verdict is not None
                    else None,
                }
            )
        items.append(
            {
                "kind": item.kind,
                "index": item.index,
                "statement": item.statement,
                "checks": checks,
                "unlocated": item.unlocated,
            }
        )
    return {"summary": plan.summary(), "items": items, "verifier": dict(verifier or {})}
