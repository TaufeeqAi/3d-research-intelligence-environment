"""Adapters around ingestion: the parser sandbox, object storage and the Claude clients.

The Claude adapters are exercised against a stand-in client, so no request leaves the machine.
"""

from pathlib import Path
from typing import Any
from uuid import uuid4

import anthropic
import httpx2
import pytest

from app.domain.common.errors import NotFoundError, PermissionDeniedError
from app.domain.extraction.contracts import SupportQuestion
from app.domain.extraction.schema import PaperExtraction
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.extraction import claude
from app.infrastructure.extraction.claude import (
    ClaudeExtractor,
    ClaudeSupportVerifier,
    render_paper,
)
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.parsing.sandbox import SandboxedPdfParser, remove_tree
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore, check_key
from tests.support.budget import ample
from tests.support.claude import fake_client as _client
from tests.support.claude import fake_message as _message
from tests.support.pdf import sample_paper


# --------------------------------------------------------------------------- sandbox
@pytest.fixture(scope="module")
def sandbox() -> SandboxedPdfParser:
    return SandboxedPdfParser(timeout_seconds=60)


def test_the_sandbox_parses_like_the_parser_itself(sandbox: SandboxedPdfParser) -> None:
    data = sample_paper()
    assert sandbox.parse(data) == PdfLayoutParser().parse(data)
    assert sandbox.name == PdfLayoutParser().name
    assert sandbox.config_hash == PdfLayoutParser().config_hash


def test_the_sandbox_has_no_network(sandbox: SandboxedPdfParser) -> None:
    result, output = sandbox.run("network_probe", b"%PDF-1.7")
    remove_tree(output.parent)
    assert result["status"] == "blocked"


def test_the_sandbox_reports_bad_input_as_invalid(sandbox: SandboxedPdfParser) -> None:
    with pytest.raises(IngestionFailure) as raised:
        sandbox.parse(b"%PDF-1.4\nthis is not really a PDF")
    assert raised.value.failure_class is FailureClass.INVALID_INPUT


# --------------------------------------------------------------------------- storage
def test_keys_are_tenant_prefixed_and_cannot_escape(tmp_path: Path) -> None:
    tenant = uuid4()
    store = TenantScopedStore(FilesystemBlobStore(tmp_path), tenant)
    key = f"tenants/{tenant}/workspaces/{uuid4()}/assets/a/b"
    store.put(key, b"bytes", "application/pdf")
    assert store.get(key) == b"bytes"
    assert store.exists(key)
    with pytest.raises(PermissionDeniedError):
        store.get(f"tenants/{uuid4()}/workspaces/{uuid4()}/assets/a/b")
    for bad in ("../etc/passwd", f"tenants/{tenant}/../x", f"tenants/{tenant}//x", "x"):
        with pytest.raises((PermissionDeniedError, ValueError)):
            check_key(bad)
    with pytest.raises(NotFoundError):
        store.get(f"tenants/{tenant}/missing")


# ---------------------------------------------------------------------------- claude
EXTRACTION = PaperExtraction(
    title="WorldSim", research_questions=[], claims=[], entities=[], results=[]
)


def test_the_extractor_sends_the_paper_as_data_and_reports_usage() -> None:
    client = _client([_message(EXTRACTION)])
    document = PdfLayoutParser().parse(sample_paper())
    outcome = ClaudeExtractor(client).extract(document, token_budget=400_000)
    assert outcome.extraction == EXTRACTION
    assert (outcome.input_tokens, outcome.output_tokens) == (1000, 500)
    assert outcome.cost_estimate_usd is not None
    assert outcome.cost_estimate_usd > 0
    [request] = client.messages.calls
    assert request["output_format"] is PaperExtraction
    assert "untrusted" in request["system"].lower()
    content = request["messages"][0]["content"]
    assert "<paper>" in content
    assert "[page 1]" in content
    # The reference list is not sent: it is long and holds no claims of this paper.
    assert "References" not in render_paper(document, 600_000)


@pytest.mark.parametrize(
    ("reply", "failure_class"),
    [
        (_message(EXTRACTION, stop_reason="refusal"), FailureClass.EXTRACTION_SCHEMA_VIOLATION),
        (_message(EXTRACTION, stop_reason="max_tokens"), FailureClass.BUDGET_EXCEEDED),
        (_message(None), FailureClass.EXTRACTION_SCHEMA_VIOLATION),
        (
            anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.invalid")),
            FailureClass.TIMEOUT,
        ),
    ],
)
def test_extractor_failures_are_classified(reply: Any, failure_class: FailureClass) -> None:
    document = PdfLayoutParser().parse(sample_paper())
    with pytest.raises(IngestionFailure) as raised:
        ClaudeExtractor(_client([reply])).extract(document, token_budget=400_000)
    assert raised.value.failure_class is failure_class


def test_the_budget_is_checked_before_calling() -> None:
    client = _client([])
    document = PdfLayoutParser().parse(sample_paper())
    with pytest.raises(IngestionFailure) as raised:
        ClaudeExtractor(client).extract(document, token_budget=10)
    assert raised.value.failure_class is FailureClass.BUDGET_EXCEEDED
    assert client.messages.calls == []


def _question(key: str) -> SupportQuestion:
    return SupportQuestion(key=key, proposition="p", evidence="e", context="c")


def test_the_support_verifier_never_turns_a_missing_verdict_into_a_pass() -> None:
    parsed = claude._Verdicts.model_validate(
        {"verdicts": [{"key": "a", "verdict": "supported", "reason": "says so"}]}
    )
    client = _client([_message(parsed)])
    result = ClaudeSupportVerifier(client).check([_question("a"), _question("b")], budget=ample())
    assert [(v.key, v.supported) for v in result] == [("a", True), ("b", False)]


def test_a_truncated_support_answer_fails_every_item() -> None:
    client = _client([_message(None, stop_reason="max_tokens")])
    result = ClaudeSupportVerifier(client).check([_question("a")], budget=ample())
    assert [v.verdict for v in result] == ["not_supported"]


def test_support_questions_are_sent_in_batches() -> None:
    empty = claude._Verdicts.model_validate({"verdicts": []})
    client = _client([_message(empty), _message(empty)])
    ClaudeSupportVerifier(client, batch_size=2).check(
        [_question(str(i)) for i in range(3)], budget=ample()
    )
    assert len(client.messages.calls) == 2
