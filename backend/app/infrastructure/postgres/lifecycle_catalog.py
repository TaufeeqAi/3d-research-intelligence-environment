"""What happens to every tenant-owned table when data is exported or deleted (ADR-031).

The database works out by itself which rows a workspace or a tenant owns: every table with the
ownership columns is purged, also one added tomorrow. This catalogue answers the questions the
columns cannot: whether a row goes with a project, what a person calls it, and whether an export
contains it. A test compares it with the schema and with the database's own list, so a new table
cannot be added without answering them.
"""

from dataclasses import dataclass, field
from enum import Enum

from app.domain.lifecycle.models import RecordGroup


class ProjectRule(Enum):
    """What the deletion of a project does to a table."""

    # Rows carry the project and are deleted with it.
    OWNED = "owned"
    # Rows hang on a row the project owns, or name one, and are deleted with it. The database
    # keeps the rule in purge_guard.extra_rules.
    PART = "part"
    # Rows belong to the workspace, which several projects share. They stay.
    SHARED = "shared"
    # The audit trail: events stay, their summaries (which may quote content) are cleared.
    TRAIL = "trail"
    # The record of the deletion itself.
    RECORD = "record"


class ExportRule(Enum):
    """Whether an export contains a table."""

    INCLUDED = "included"
    # Rebuilt from exported records and files, so an export would only repeat them.
    DERIVED = "derived"
    # Queues, leases and logs of the running system.
    OPERATIONAL = "operational"
    # Who may do what, and how the organization is set up. Not research data.
    ADMINISTRATION = "administration"
    # Sealed provider keys and API tokens. Never leaves the database in any form.
    SECRET = "secret"  # noqa: S105 - the name of a rule, not a secret


@dataclass(frozen=True, slots=True)
class TableRule:
    group: RecordGroup
    project: ProjectRule
    export: ExportRule
    # Columns an export leaves out, besides the ones it always does.
    omit: frozenset[str] = field(default_factory=frozenset)


_G = RecordGroup
_P = ProjectRule
_E = ExportRule


def _rule(group: RecordGroup, project: ProjectRule, export: ExportRule, *omit: str) -> TableRule:
    return TableRule(group, project, export, frozenset(omit))


CATALOG: dict[str, TableRule] = {
    # ------------------------------------------------------------ people and places
    "organizations": _rule(_G.SUPPORTING, _P.SHARED, _E.ADMINISTRATION),
    # Exports name the people who wrote exported records, by display name only (people.jsonl).
    "users": _rule(_G.PEOPLE, _P.SHARED, _E.ADMINISTRATION),
    "memberships": _rule(_G.SUPPORTING, _P.SHARED, _E.ADMINISTRATION),
    "access_policies": _rule(_G.SUPPORTING, _P.OWNED, _E.ADMINISTRATION),
    "workspaces": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED, "organization_id"),
    "projects": _rule(_G.PROJECTS, _P.OWNED, _E.INCLUDED),
    "project_members": _rule(_G.SUPPORTING, _P.OWNED, _E.ADMINISTRATION),
    "project_papers": _rule(_G.SUPPORTING, _P.OWNED, _E.INCLUDED),
    # --------------------------------------------------------------------- library
    "papers": _rule(_G.PAPERS, _P.SHARED, _E.INCLUDED),
    "paper_identifiers": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "paper_authors": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "paper_institutions": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "paper_versions": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "document_assets": _rule(_G.FILES, _P.SHARED, _E.INCLUDED, "storage_key"),
    "parse_runs": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED, "output_storage_key"),
    "document_sections": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "document_tables": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "document_figures": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "source_spans": _rule(_G.EVIDENCE, _P.SHARED, _E.INCLUDED),
    "evidence_annotations": _rule(_G.ANNOTATIONS, _P.OWNED, _E.INCLUDED),
    "paper_citations": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "paper_citation_mentions": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    # ------------------------------------------------------------------ extraction
    "extraction_runs": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED, "output_storage_key", "error"),
    "claims": _rule(_G.CLAIMS, _P.OWNED, _E.INCLUDED),
    "claim_versions": _rule(_G.SUPPORTING, _P.PART, _E.INCLUDED),
    "claim_evidence": _rule(_G.SUPPORTING, _P.PART, _E.INCLUDED),
    "claim_entities": _rule(_G.SUPPORTING, _P.PART, _E.INCLUDED),
    "claim_relationships": _rule(_G.SUPPORTING, _P.PART, _E.INCLUDED),
    "claim_reviews": _rule(_G.REVIEWS, _P.PART, _E.INCLUDED),
    "condition_sets": _rule(_G.SUPPORTING, _P.OWNED, _E.INCLUDED),
    "conditions": _rule(_G.SUPPORTING, _P.PART, _E.INCLUDED),
    "research_questions": _rule(_G.CLAIMS, _P.SHARED, _E.INCLUDED),
    "research_question_evidence": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "experiments": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "experiment_evidence": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "results": _rule(_G.RESULTS, _P.SHARED, _E.INCLUDED),
    "result_evidence": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "result_uncertainties": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "dataset_versions": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "evaluation_protocols": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    # -------------------------------------------------------------------- entities
    "entities": _rule(_G.ENTITIES, _P.SHARED, _E.INCLUDED),
    "entity_aliases": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "entity_identifiers": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "entity_mentions": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    "entity_merge_events": _rule(_G.SUPPORTING, _P.SHARED, _E.INCLUDED),
    # A relationship goes with a project only when one of its ends does.
    "relationships": _rule(_G.RELATIONSHIPS, _P.PART, _E.INCLUDED),
    "relationship_evidence": _rule(_G.SUPPORTING, _P.PART, _E.INCLUDED),
    # -------------------------------------------------------------------- analysis
    "conflict_assessments": _rule(_G.CONFLICTS, _P.OWNED, _E.INCLUDED),
    "conflict_assessment_evidence": _rule(_G.SUPPORTING, _P.OWNED, _E.INCLUDED),
    "coverage_records": _rule(_G.SUPPORTING, _P.OWNED, _E.INCLUDED),
    "hypotheses": _rule(_G.HYPOTHESES, _P.OWNED, _E.INCLUDED),
    "hypothesis_evidence": _rule(_G.SUPPORTING, _P.OWNED, _E.INCLUDED),
    "experiment_proposals": _rule(_G.HYPOTHESES, _P.OWNED, _E.INCLUDED),
    "experiment_baselines": _rule(_G.SUPPORTING, _P.OWNED, _E.INCLUDED),
    "falsification_criteria": _rule(_G.SUPPORTING, _P.OWNED, _E.INCLUDED),
    "human_reviews": _rule(_G.REVIEWS, _P.PART, _E.INCLUDED),
    # ------------------------------------------------------------------------ runs
    # Provider error messages may quote a request; they help operators, not a reader.
    "research_runs": _rule(_G.ANSWERS, _P.OWNED, _E.INCLUDED, "error"),
    "research_run_citations": _rule(_G.SUPPORTING, _P.OWNED, _E.INCLUDED),
    "retrieval_runs": _rule(_G.SEARCHES, _P.OWNED, _E.INCLUDED, "error"),
    "evaluation_runs": _rule(_G.SUPPORTING, _P.PART, _E.OPERATIONAL),
    "ingestion_jobs": _rule(_G.SUPPORTING, _P.SHARED, _E.OPERATIONAL),
    "outbox_events": _rule(_G.SUPPORTING, _P.PART, _E.OPERATIONAL),
    # ----------------------------------------------------------------- projections
    "projection_versions": _rule(_G.SUPPORTING, _P.SHARED, _E.DERIVED),
    "document_chunks": _rule(_G.SUPPORTING, _P.SHARED, _E.DERIVED),
    "kg_nodes": _rule(_G.SUPPORTING, _P.SHARED, _E.DERIVED),
    "kg_edges": _rule(_G.SUPPORTING, _P.PART, _E.DERIVED),
    "graphrag_indexes": _rule(_G.SUPPORTING, _P.SHARED, _E.DERIVED),
    "graphrag_communities": _rule(_G.SUPPORTING, _P.SHARED, _E.DERIVED),
    "graphrag_community_members": _rule(_G.SUPPORTING, _P.SHARED, _E.DERIVED),
    # -------------------------------------------------------------- administration
    "provider_credentials": _rule(_G.SUPPORTING, _P.SHARED, _E.SECRET),
    # Of a token only the hash is stored, and that stays here too.
    "api_tokens": _rule(_G.SUPPORTING, _P.SHARED, _E.SECRET),
    "api_token_settings": _rule(_G.SUPPORTING, _P.SHARED, _E.ADMINISTRATION),
    "task_model_assignments": _rule(_G.SUPPORTING, _P.SHARED, _E.ADMINISTRATION),
    "audit_events": _rule(_G.SUPPORTING, _P.TRAIL, _E.OPERATIONAL),
    "data_exports": _rule(_G.EXPORTS, _P.OWNED, _E.OPERATIONAL),
    "deletion_requests": _rule(_G.SUPPORTING, _P.RECORD, _E.OPERATIONAL),
}

# Left out of every exported record: the tenant is the same everywhere, and the row version
# belongs to the running system.
ALWAYS_OMITTED = frozenset({"tenant_id", "row_version"})


def group_counts(tables: dict[str, int]) -> dict[RecordGroup, int]:
    """Row counts per table as counts per group, without the empty ones."""
    groups: dict[RecordGroup, int] = {}
    for table, count in tables.items():
        rule = CATALOG.get(table)
        group = rule.group if rule is not None else RecordGroup.SUPPORTING
        if count:
            groups[group] = groups.get(group, 0) + count
    return groups
