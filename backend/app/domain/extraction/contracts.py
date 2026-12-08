"""What extractors and support verifiers promise, independent of the model behind them."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from app.domain.extraction.schema import SCHEMA_NAME, SCHEMA_VERSION, PaperExtraction


@dataclass(frozen=True, slots=True)
class ExtractorIdentity:
    """Everything that decides an extractor's output. Two runs with the same identity over the
    same parse run are interchangeable, so the second is not executed (ADR-018)."""

    provider: str
    model_name: str
    model_version: str | None
    prompt_name: str
    prompt_version: str
    prompt_template: str
    settings: Mapping[str, Any] = field(default_factory=dict)
    schema_name: str = SCHEMA_NAME
    schema_version: str = SCHEMA_VERSION

    @property
    def prompt_hash(self) -> str:
        return hashlib.sha256(self.prompt_template.encode("utf-8")).hexdigest()

    @property
    def config_hash(self) -> str:
        identity = {
            "provider": self.provider,
            "model": [self.model_name, self.model_version],
            "prompt": [self.prompt_name, self.prompt_version, self.prompt_hash],
            "schema": [self.schema_name, self.schema_version],
            "settings": dict(self.settings),
        }
        canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ExtractionOutcome:
    extraction: PaperExtraction
    input_tokens: int = 0
    output_tokens: int = 0
    cost_estimate_usd: Decimal | None = None
    notes: Mapping[str, Any] = field(default_factory=dict)

    def usage(self) -> dict[str, int]:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens}


@dataclass(frozen=True, slots=True)
class SupportQuestion:
    """One proposition and the evidence cited for it, seen in isolation (policy V3)."""

    key: str
    proposition: str
    evidence: str
    context: str
    section: str | None = None


Verdict = Literal["supported", "not_supported", "partially_supported"]


@dataclass(frozen=True, slots=True)
class SupportVerdict:
    key: str
    verdict: Verdict
    reason: str

    @property
    def supported(self) -> bool:
        return self.verdict == "supported"


@dataclass(frozen=True, slots=True)
class VerifierIdentity:
    verifier_id: str
    version: str
