"""Canonical PostgreSQL tables (docs/research/scientific-ontology.md §8).

Importing this package registers every table on the shared metadata.
"""

from app.infrastructure.postgres.metadata import metadata
from app.infrastructure.postgres.tables import (
    access,
    ai,
    analysis,
    entities,
    evidence,
    experiments,
    extraction,
    governance,
    graphrag,
    identity,
    lifecycle,
    projections,
    publications,
)

__all__ = [
    "access",
    "ai",
    "analysis",
    "entities",
    "evidence",
    "experiments",
    "extraction",
    "governance",
    "graphrag",
    "identity",
    "lifecycle",
    "metadata",
    "projections",
    "publications",
]
