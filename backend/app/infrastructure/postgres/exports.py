"""Reads the records of an export in one consistent view (ADR-031).

A workspace export holds every row of the workspace in the exported tables. A project export
needs a selection, because a project shares its papers with the whole workspace:

* everything the project itself owns;
* the papers selected into it, all their versions, and what was extracted from them;
* what the project's records cite, also from a paper that was removed from the project since:
  the cited span, claim or result and the paper's bibliographic record, but not its file.

Claims, notes, reviews and conditions that belong to another project are never part of it, even
when they are about the same paper. An identifier in a record can therefore name a record that
is not in the export; the format documentation says so.
"""

# The statements are put together from constants of this module and the schema's own names; every
# value is bound.
# ruff: noqa: S608

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, bindparam, text

from app.domain.lifecycle.models import DataExport, ExportedFile
from app.infrastructure.postgres.lifecycle_catalog import ALWAYS_OMITTED, CATALOG, ExportRule
from app.infrastructure.postgres.tables import metadata

_PAGE = 500


def _ids(table: str, where: str, column: str = "id") -> str:
    # Every part is a constant of this module; values are always bound.
    return f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL AND ({where})"


def _any(column: str, *selections: str) -> str:
    return " OR ".join(f"{column} IN ({selection})" for selection in selections)


_OWN = "project_id = :project"
_OWN_OR_SHARED = "(project_id IS NULL OR project_id = :project)"

# --------------------------------------------------------- the papers of the project
_PAPERS_IN = _ids("project_papers", _OWN, "paper_id")
_VERSIONS_IN = _ids("paper_versions", _any("paper_id", _PAPERS_IN))
_PARSES_IN = _ids("parse_runs", _any("paper_version_id", _VERSIONS_IN))
_SPANS_IN = _ids("source_spans", _any("paper_version_id", _VERSIONS_IN))


# ------------------------------------------------- what the project's own records name
def _sides(kind: str) -> tuple[str, str]:
    return (
        _ids("conflict_assessments", f"{_OWN} AND side_a_type = '{kind}'", "side_a_id"),
        _ids("conflict_assessments", f"{_OWN} AND side_b_type = '{kind}'", "side_b_id"),
    )


_CLAIMS = (
    f"{_OWN} OR (project_id IS NULL AND ("
    + _any("paper_version_id", _VERSIONS_IN)
    + " OR "
    + _any("id", _ids("hypothesis_evidence", _OWN, "claim_id"), *_sides("claim"))
    + "))"
)
_RESULTS = (
    _any("paper_version_id", _VERSIONS_IN)
    + " OR "
    + _any(
        "id",
        _ids("hypothesis_evidence", _OWN, "result_id"),
        _ids("experiment_baselines", _OWN, "reported_result_id"),
        *_sides("result"),
    )
)
_EXPERIMENTS = (
    _any("paper_version_id", _VERSIONS_IN)
    + " OR "
    + _any("id", _ids("results", _RESULTS, "experiment_id"))
)
_CONDITION_SETS = (
    f"{_OWN} OR (project_id IS NULL AND ("
    + _any(
        "id",
        _ids("claims", _CLAIMS, "condition_set_id"),
        _ids("experiments", _EXPERIMENTS, "condition_set_id"),
        _ids("results", _RESULTS, "condition_overrides_id"),
    )
    + "))"
)
_CLAIM_IDS = _ids("claims", _CLAIMS)
_RESULT_IDS = _ids("results", _RESULTS)
_EXPERIMENT_IDS = _ids("experiments", _EXPERIMENTS)
_CONDITION_SET_IDS = _ids("condition_sets", _CONDITION_SETS)

# Records that belong to a project and that others name by type and identifier.
_PROJECT_TYPES = {
    "claim": "claims",
    "conflict_assessment": "conflict_assessments",
    "hypothesis": "hypotheses",
    "experiment_proposal": "experiment_proposals",
}


def _not_of_another_project(type_column: str, id_column: str) -> str:
    kinds = ", ".join(f"'{kind}'" for kind in _PROJECT_TYPES)
    allowed = " OR ".join(
        f"({type_column} = '{kind}' AND {id_column} IN ({_ids(table, _OWN_OR_SHARED)}))"
        for kind, table in _PROJECT_TYPES.items()
        if kind == "claim"
    )
    owned = " OR ".join(
        f"({type_column} = '{kind}' AND {id_column} IN ({_ids(table, _OWN)}))"
        for kind, table in _PROJECT_TYPES.items()
        if kind != "claim"
    )
    return f"({type_column} NOT IN ({kinds}) OR {allowed} OR {owned})"


_RELATIONSHIPS = (
    "("
    + _any("paper_version_id", _VERSIONS_IN)
    + " OR "
    + _any(
        "id",
        _ids("claim_relationships", _any("claim_id", _CLAIM_IDS), "relationship_id"),
        _ids("relationship_evidence", _any("evidence_span_id", _SPANS_IN), "relationship_id"),
    )
    + ") AND "
    + _not_of_another_project("subject_type", "subject_id")
    + " AND "
    + _not_of_another_project("object_type", "object_id")
)
_RELATIONSHIP_IDS = _ids("relationships", _RELATIONSHIPS)

_SPAN = "evidence_span_id"
_SPANS_CITED = (
    _ids("claim_evidence", _any("claim_id", _CLAIM_IDS), _SPAN),
    _ids("result_evidence", _any("result_id", _RESULT_IDS), _SPAN),
    _ids("experiment_evidence", _any("experiment_id", _EXPERIMENT_IDS), _SPAN),
    _ids("relationship_evidence", _any("relationship_id", _RELATIONSHIP_IDS), _SPAN),
    _ids("conditions", _any("condition_set_id", _CONDITION_SET_IDS), _SPAN),
    _ids("conflict_assessment_evidence", _OWN, _SPAN),
    _ids("hypothesis_evidence", _OWN, _SPAN),
    _ids("research_run_citations", _OWN, _SPAN),
    _ids("evidence_annotations", _OWN, _SPAN),
)
_SPANS = _any("paper_version_id", _VERSIONS_IN) + " OR " + _any("id", *_SPANS_CITED)
_VERSIONS = (
    _any("paper_id", _PAPERS_IN)
    + " OR "
    + _any(
        "id",
        _ids("source_spans", _any("id", *_SPANS_CITED), "paper_version_id"),
        _ids("claims", _CLAIMS, "paper_version_id"),
        _ids("results", _RESULTS, "paper_version_id"),
    )
)
_VERSION_IDS = _ids("paper_versions", _VERSIONS)
_PAPERS = _any("id", _PAPERS_IN, _ids("paper_versions", _VERSIONS, "paper_id"))
_PAPER_IDS = _ids("papers", _PAPERS)
_CITATIONS = (
    _any("citing_paper_version_id", _VERSIONS_IN)
    + " OR "
    + _any("id", _ids("results", _RESULTS, "cited_source_citation_id"))
)
_PROTOCOLS = _any(
    "id",
    _ids("results", _RESULTS, "protocol_id"),
    _ids("experiments", _EXPERIMENTS, "evaluation_protocol_id"),
)
_DATASET_VERSIONS = _any("id", _ids("results", _RESULTS, "dataset_version_id"))
_ENTITIES_NAMED = (
    _ids("claim_entities", _any("claim_id", _CLAIM_IDS), "entity_id"),
    _ids("results", _RESULTS, "subject_entity_id"),
    _ids("results", _RESULTS, "metric_entity_id"),
    _ids("experiments", _EXPERIMENTS, "task_entity_id"),
    _ids("entity_mentions", _any(_SPAN, _SPANS_IN), "entity_id"),
    _ids("experiment_baselines", _OWN, "baseline_entity_id"),
    _ids("paper_authors", _any("paper_id", _PAPER_IDS), "researcher_entity_id"),
    _ids("paper_institutions", _any("paper_id", _PAPER_IDS), "institution_entity_id"),
    _ids("evaluation_protocols", _PROTOCOLS, "metric_entity_id"),
    _ids("dataset_versions", _DATASET_VERSIONS, "dataset_entity_id"),
    _ids("relationships", f"subject_type = 'entity' AND ({_RELATIONSHIPS})", "subject_id"),
    _ids("relationships", f"object_type = 'entity' AND ({_RELATIONSHIPS})", "object_id"),
)
# The entities named, and those they were merged into, however long the chain.
_ENTITY_IDS = (
    "WITH RECURSIVE named(id, merged_into_id) AS ("
    f"SELECT id, merged_into_id FROM entities WHERE {_any('id', *_ENTITIES_NAMED)} "
    "UNION SELECT e.id, e.merged_into_id FROM entities e JOIN named n ON e.id = n.merged_into_id"
    ") SELECT id FROM named"
)

# What a project export selects from each exported table.
PROJECT_SELECTION: dict[str, str] = {
    "workspaces": "id = :workspace",
    "projects": "id = :project",
    "project_papers": _OWN,
    "papers": _PAPERS,
    "paper_identifiers": _any("paper_id", _PAPER_IDS),
    "paper_authors": _any("paper_id", _PAPER_IDS),
    "paper_institutions": _any("paper_id", _PAPER_IDS),
    "paper_versions": _VERSIONS,
    "document_assets": _any("paper_version_id", _VERSION_IDS),
    "parse_runs": _any("paper_version_id", _VERSIONS_IN)
    + " OR "
    + _any("id", _ids("source_spans", _any("id", *_SPANS_CITED), "parse_run_id")),
    "document_sections": _any("parse_run_id", _PARSES_IN),
    "document_tables": _any("parse_run_id", _PARSES_IN),
    "document_figures": _any("parse_run_id", _PARSES_IN),
    "source_spans": _SPANS,
    "evidence_annotations": f"{_OWN} OR (project_id IS NULL AND {_any(_SPAN, _SPANS_IN)})",
    "paper_citations": _CITATIONS,
    "paper_citation_mentions": _any("citation_id", _ids("paper_citations", _CITATIONS)),
    "extraction_runs": _any("parse_run_id", _PARSES_IN)
    + " OR "
    + _any(
        "id",
        _ids("claims", _CLAIMS, "extraction_run_id"),
        _ids("results", _RESULTS, "extraction_run_id"),
    ),
    "claims": _CLAIMS,
    "claim_versions": _any("claim_id", _CLAIM_IDS),
    "claim_evidence": _any("claim_id", _CLAIM_IDS),
    "claim_entities": _any("claim_id", _CLAIM_IDS),
    "claim_relationships": _any("claim_id", _CLAIM_IDS),
    "claim_reviews": _any("claim_id", _CLAIM_IDS),
    "condition_sets": _CONDITION_SETS,
    "conditions": _any("condition_set_id", _CONDITION_SET_IDS),
    "research_questions": _any("paper_version_id", _VERSIONS_IN),
    "research_question_evidence": _any(
        "research_question_id",
        _ids("research_questions", _any("paper_version_id", _VERSIONS_IN)),
    ),
    "experiments": _EXPERIMENTS,
    "experiment_evidence": _any("experiment_id", _EXPERIMENT_IDS),
    "results": _RESULTS,
    "result_evidence": _any("result_id", _RESULT_IDS),
    "result_uncertainties": _any("result_id", _RESULT_IDS),
    "dataset_versions": _DATASET_VERSIONS,
    "evaluation_protocols": _PROTOCOLS,
    "entities": _any("id", _ENTITY_IDS),
    "entity_aliases": _any("entity_id", _ENTITY_IDS),
    "entity_identifiers": _any("entity_id", _ENTITY_IDS),
    "entity_mentions": _any(_SPAN, _SPANS_IN),
    "entity_merge_events": f"source_entity_id IN ({_ENTITY_IDS}) "
    f"AND target_entity_id IN ({_ENTITY_IDS})",
    "relationships": _RELATIONSHIPS,
    "relationship_evidence": _any("relationship_id", _RELATIONSHIP_IDS),
    "conflict_assessments": _OWN,
    "conflict_assessment_evidence": _OWN,
    "coverage_records": _OWN,
    "hypotheses": _OWN,
    "hypothesis_evidence": _OWN,
    "experiment_proposals": _OWN,
    "experiment_baselines": _OWN,
    "falsification_criteria": _OWN,
    "human_reviews": f"{_OWN} OR (project_id IS NULL AND ("
    f"(object_type = 'claim' AND object_id IN ({_CLAIM_IDS}))"
    f" OR (object_type = 'result' AND object_id IN ({_RESULT_IDS}))"
    f" OR (object_type = 'relationship' AND object_id IN ({_RELATIONSHIP_IDS}))"
    " OR (object_type = 'research_question' AND object_id IN ("
    + _ids("research_questions", _any("paper_version_id", _VERSIONS_IN))
    + "))))",
    "research_runs": _OWN,
    "research_run_citations": _OWN,
    "retrieval_runs": _OWN,
}

EXPORTED_TABLES = tuple(
    name for name, rule in CATALOG.items() if rule.export is ExportRule.INCLUDED
)


def exported_columns(table: str) -> list[str]:
    omitted = CATALOG[table].omit | ALWAYS_OMITTED
    return [column.name for column in metadata.tables[table].c if column.name not in omitted]


class PostgresExportReader:
    def __init__(self, connection: Connection, export: DataExport) -> None:
        self._connection = connection
        self._project = export.project_id is not None
        self._values = {
            "tenant": export.tenant_id,
            "workspace": export.workspace_id,
            "project": export.project_id,
        }

    def _where(self, table: str) -> str:
        """The rows of a table that belong to the export. The tenant and the workspace are part
        of every selection, whatever the project's selection says."""
        owner = "id" if table == "workspaces" else "workspace_id"
        where = f"tenant_id = :tenant AND {owner} = :workspace"
        return f"{where} AND ({PROJECT_SELECTION[table]})" if self._project else where

    def _rows(self, statement: str, **values: Any) -> Iterator[Mapping[str, Any]]:
        bound = {
            name: value
            for name, value in {**self._values, **values}.items()
            if f":{name}" in statement
        }
        # Read in pages through a server-side cursor, so memory does not grow with the table.
        result = self._connection.execution_options(yield_per=_PAGE).execute(text(statement), bound)
        for row in result.mappings():
            yield dict(row)

    def records(self) -> Iterator[tuple[str, Iterator[Mapping[str, Any]]]]:
        for table in EXPORTED_TABLES:
            columns = ", ".join(f'"{column}"' for column in exported_columns(table))
            statement = f"SELECT {columns} FROM {table} WHERE {self._where(table)} ORDER BY id"
            yield table, self._rows(statement)

    def people(self, user_ids: Collection[UUID]) -> Iterator[Mapping[str, Any]]:
        if not user_ids:
            return
        result = self._connection.execute(
            text(
                "SELECT id, display_name FROM users "
                "WHERE tenant_id = :tenant AND id IN :ids ORDER BY id"
            ).bindparams(bindparam("ids", expanding=True)),
            {"tenant": self._values["tenant"], "ids": sorted(user_ids)},
        )
        for row in result.mappings():
            yield dict(row)

    def files(self) -> Sequence[ExportedFile]:
        """The original files: of every paper of the workspace, or of the project's papers."""
        scope = f" AND ({_any('v.paper_id', _PAPERS_IN)})" if self._project else ""
        rows = self._rows(
            "SELECT a.id AS asset_id, a.paper_version_id, p.title, a.storage_key, a.sha256, "
            "a.byte_size FROM document_assets a "
            "JOIN paper_versions v ON v.id = a.paper_version_id JOIN papers p ON p.id = v.paper_id "
            f"WHERE a.tenant_id = :tenant AND a.workspace_id = :workspace{scope} ORDER BY a.id"
        )
        return [ExportedFile(**row) for row in rows]


class PostgresExportSource:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def open(self, export: DataExport) -> Iterator[PostgresExportReader]:
        with (
            self._engine.connect().execution_options(
                isolation_level="REPEATABLE READ"
            ) as connection,
            connection.begin(),
        ):
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(
                text("SELECT set_config('app.tenant_id', :tenant, true)"),
                {"tenant": str(export.tenant_id)},
            )
            yield PostgresExportReader(connection, export)
