"""Structural rules every canonical table must follow. No database is needed."""

import re
from enum import StrEnum

import pytest
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Table
from sqlalchemy.dialects.postgresql import JSONB

from app.domain import vocabulary
from app.infrastructure.postgres.schema import MAX_IDENTIFIER_LENGTH, TABLE_SCOPES, Scope
from app.infrastructure.postgres.tables import metadata

TABLES = sorted(metadata.tables.values(), key=lambda table: table.name)
GLOBAL_TABLES = {"model_registry", "prompt_registry", "schema_registry"}
# Table names the ontology (§8) commits to. Additions are listed there with their reason.
ONTOLOGY_TABLES = {
    "tenants", "organizations", "users", "memberships", "workspaces", "projects",
    "project_members", "project_papers", "access_policies",
    "papers", "paper_versions", "paper_authors", "paper_institutions", "document_assets",
    "parse_runs", "document_sections", "document_tables", "document_figures", "paper_citations",
    "source_spans", "evidence_annotations",
    "research_questions", "claims", "claim_versions", "claim_evidence", "claim_entities",
    "claim_relationships", "claim_reviews", "condition_sets", "conditions",
    "experiments", "dataset_versions", "evaluation_protocols", "results", "result_evidence",
    "result_uncertainties",
    "entities", "entity_aliases", "entity_identifiers", "entity_mentions",
    "entity_merge_events", "relationships", "relationship_evidence",
    "conflict_assessments", "conflict_assessment_evidence", "hypotheses", "hypothesis_evidence",
    "coverage_records", "experiment_proposals", "experiment_baselines",
    "falsification_criteria", "human_reviews",
    "ingestion_jobs", "extraction_runs", "retrieval_runs", "research_runs", "evaluation_runs",
    "model_registry", "prompt_registry", "schema_registry", "audit_events", "outbox_events",
    "projection_versions", "kg_nodes", "kg_edges",
}  # fmt: skip


def test_every_table_of_the_ontology_exists() -> None:
    assert set(metadata.tables) >= ONTOLOGY_TABLES


@pytest.mark.parametrize("table", TABLES, ids=lambda table: table.name)
def test_ownership_columns_match_the_scope(table: Table) -> None:
    if table.name == "tenants":
        return
    scope = TABLE_SCOPES[table.name]
    assert (scope is Scope.GLOBAL) == (table.name in GLOBAL_TABLES)
    if scope is Scope.GLOBAL:
        assert "tenant_id" not in table.c
        return
    assert not table.c.tenant_id.nullable
    if scope in (Scope.WORKSPACE, Scope.PROJECT):
        assert not table.c.workspace_id.nullable
    if scope is Scope.PROJECT:
        assert not table.c.project_id.nullable


@pytest.mark.parametrize("table", TABLES, ids=lambda table: table.name)
def test_no_reference_can_cross_tenants(table: Table) -> None:
    """Invariant I5: every foreign key carries tenant_id on both sides."""
    for constraint in table.constraints:
        if not isinstance(constraint, ForeignKeyConstraint):
            continue
        target = constraint.elements[0].column.table.name
        if target == "tenants":
            continue
        assert constraint.column_keys[0] == "tenant_id", constraint.name
        assert constraint.elements[0].column.name == "tenant_id", constraint.name


@pytest.mark.parametrize("table", TABLES, ids=lambda table: table.name)
def test_identifiers_fit_postgresql(table: Table) -> None:
    names = [table.name, *(c.name for c in table.constraints if isinstance(c.name, str))]
    names += [index.name for index in table.indexes if index.name]
    for name in names:
        assert len(name) <= MAX_IDENTIFIER_LENGTH, name


def test_every_vocabulary_is_enforced_by_a_check_constraint() -> None:
    """A status list that no column uses is either dead or missing from the schema."""
    checks = " ".join(
        str(constraint.sqltext)
        for table in TABLES
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    )
    unused = []
    for name, member in vars(vocabulary).items():
        if not (isinstance(member, type) and issubclass(member, StrEnum) and member is not StrEnum):
            continue
        values = ", ".join(f"'{item.value}'" for item in member)
        if f"({values})" not in checks:
            unused.append(name)
    assert unused == []


def test_a_missing_json_value_is_stored_as_null() -> None:
    """None must be SQL NULL, not the JSON value null, or checks such as "resolution IS NULL"
    and "inference_inputs IS NOT NULL" would let a missing value through."""
    stored_as_json_null = [
        f"{table.name}.{column.name}"
        for table in TABLES
        for column in table.columns
        if isinstance(column.type, JSONB) and not column.type.none_as_null
    ]
    assert stored_as_json_null == []


def test_no_column_claims_to_be_a_probability_of_truth() -> None:
    """Invariant I11: model scores are named for what they measure."""
    forbidden = re.compile(r"confidence|probab|truth|likelihood")
    offenders = [
        f"{table.name}.{column.name}"
        for table in TABLES
        for column in table.columns
        if forbidden.search(column.name)
    ]
    assert offenders == []
