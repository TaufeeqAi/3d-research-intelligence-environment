"""Retrieval units and the identities of what indexes them (ADR-007).

A chunk is derived from one parse run and can always be rebuilt from it. Its identifier is a
function of the parse run, the chunker version and its position, so indexing the same parse run
twice writes the same chunks and the same index points (ADR-018).
"""

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid5

from app.domain.vocabulary import ChunkType, SectionKind

_NAMESPACE = UUID("6f1d3c52-8a0e-5b7c-9d41-2f6e8c0a7b13")


class RetrievalMode(StrEnum):
    """The three baselines of the retrieval comparison (benchmark specification §8, A to C)."""

    KEYWORD = "keyword"
    DENSE = "dense"
    HYBRID = "hybrid"


def chunk_id(parse_run_id: UUID, chunker_version: str, ordinal: int) -> UUID:
    return uuid5(_NAMESPACE, f"chunk:{parse_run_id}:{chunker_version}:{ordinal}")


def point_id(chunk: UUID, embedding_key: str) -> UUID:
    """Identifier of a chunk's point in the vector index for one embedding model."""
    return uuid5(_NAMESPACE, f"point:{chunk}:{embedding_key}")


@dataclass(frozen=True, slots=True)
class DocumentChunk:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    parse_run_id: UUID
    section_id: UUID | None
    table_id: UUID | None
    chunker_version: str
    ordinal: int
    chunk_type: ChunkType
    section_kind: SectionKind | None
    heading_text: str | None
    page_start: int
    page_end: int
    char_start: int | None
    char_end: int | None
    text: str
    content_hash: str
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class SparseVector:
    """Term weights keyed by a stable hash of the term."""

    indices: tuple[int, ...]
    values: tuple[float, ...]

    def __bool__(self) -> bool:
        return bool(self.indices)


# The built-in embedder hashes words and word pieces: its vectors measure shared wording.
HASHING_PROVIDER = "builtin"
HASHING_MODEL = "feature-hashing"


@dataclass(frozen=True, slots=True)
class EmbedderIdentity:
    """Everything that decides a vector. Vectors of different identities are never mixed in one
    search: each identity has its own collection (ADR-007)."""

    provider: str
    model: str
    version: str
    dimensions: int

    @property
    def lexical(self) -> bool:
        """Whether nearness of its vectors means shared words rather than shared meaning."""
        return self.provider == HASHING_PROVIDER and self.model == HASHING_MODEL

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.model}:{self.version}:{self.dimensions}"

    def as_json(self) -> dict[str, str | int]:
        return {
            "provider": self.provider,
            "model": self.model,
            "version": self.version,
            "dimensions": self.dimensions,
        }


def collection_name(prefix: str, embedder: EmbedderIdentity, sparse_version: str) -> str:
    """One collection per embedding model and sparse encoding."""
    digest = hashlib.sha256(f"{embedder.key}|{sparse_version}".encode()).hexdigest()[:12]
    return f"{prefix}_chunks_{digest}"


@dataclass(frozen=True, slots=True)
class IndexScope:
    """Whose points a call may touch. Always taken from the authenticated context or from the
    record being indexed, never from a request (ADR-007)."""

    tenant_id: UUID
    workspace_id: UUID


@dataclass(frozen=True, slots=True)
class IndexPoint:
    chunk_id: UUID
    paper_id: UUID
    paper_version_id: UUID
    parse_run_id: UUID
    chunk_type: ChunkType
    section_kind: SectionKind | None
    page_start: int
    page_end: int
    content_hash: str
    chunker_version: str
    projection_version: int
    dense: tuple[float, ...]
    sparse: SparseVector


@dataclass(frozen=True, slots=True)
class IndexFilter:
    """Optional narrowing inside a scope. None means no restriction on that field."""

    paper_ids: frozenset[UUID] | None = None
    paper_version_ids: frozenset[UUID] | None = None
    chunk_types: frozenset[ChunkType] | None = None
    section_kinds: frozenset[SectionKind] | None = None


@dataclass(frozen=True, slots=True)
class IndexQuery:
    mode: RetrievalMode
    limit: int
    dense: tuple[float, ...] | None = None
    sparse: SparseVector | None = None
    where: IndexFilter = field(default_factory=IndexFilter)
    # How many candidates each of the dense and sparse searches contributes before fusion.
    candidates: int = 50


@dataclass(frozen=True, slots=True)
class IndexHit:
    chunk_id: UUID
    score: float
