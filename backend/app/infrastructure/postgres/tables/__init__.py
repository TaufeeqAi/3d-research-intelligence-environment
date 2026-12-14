"""Canonical PostgreSQL tables (docs/research/scientific-ontology.md §8).

Importing this package registers every table on the shared metadata.
"""

from app.infrastructure.postgres.metadata import metadata
from app.infrastructure.postgres.tables import (
    ai,
    analysis,
    entities,
    evidence,
    experiments,
    extraction,
    governance,
    graphrag,
    identity,
    projections,
    publications,
)

__all__ = [
    "ai",
    "analysis",
    "entities",
    "evidence",
    "experiments",
    "extraction",
    "governance",
    "graphrag",
    "identity",
    "metadata",
    "projections",
    "publications",
]
