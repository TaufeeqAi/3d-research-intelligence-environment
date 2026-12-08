"""Canonical PostgreSQL tables (docs/research/scientific-ontology.md §8).

Importing this package registers every table on the shared metadata.
"""

from app.infrastructure.postgres.metadata import metadata
from app.infrastructure.postgres.tables import (
    analysis,
    entities,
    evidence,
    experiments,
    extraction,
    governance,
    identity,
    projections,
    publications,
)

__all__ = [
    "analysis",
    "entities",
    "evidence",
    "experiments",
    "extraction",
    "governance",
    "identity",
    "metadata",
    "projections",
    "publications",
]
