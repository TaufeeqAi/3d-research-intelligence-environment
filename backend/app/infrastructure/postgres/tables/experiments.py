"""Reported experiments and their results (ontology §3.6).

Datasets, metrics and tasks are entities (``entities.entity_type``); the tables here hold what is
specific to a release of a dataset or to one way of computing a metric.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    Text,
)

from app.domain.vocabulary import MetricDirection, UncertaintyKind, ValueOrigin
from app.infrastructure.postgres.schema import (
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    uq,
)
from app.infrastructure.postgres.tables.evidence import evidence_link
from app.infrastructure.postgres.tables.extraction import provenance

dataset_versions = define(
    "dataset_versions",
    Scope.WORKSPACE,
    ref("dataset_entity_id", "entities"),
    Column("version_label", Text, nullable=False),
    jsonb("split_definitions"),
    Column("resolution", Text),
    Column("source", Text),
    Column("license", Text),
    uq("dataset_entity_id", "version_label"),
    mutable=True,
)

evaluation_protocols = define(
    "evaluation_protocols",
    Scope.WORKSPACE,
    ref("metric_entity_id", "entities"),
    Column("name", Text, nullable=False),
    Column("implementation", Text),
    Column("feature_extractor", Text),
    Column("sample_count", Integer),
    Column("clip_length", Integer),
    jsonb("details", default="{}"),
    uq("metric_entity_id", "name"),
    mutable=True,
)

experiments = define(
    "experiments",
    Scope.WORKSPACE,
    ref("paper_version_id", "paper_versions"),
    Column("label", Text, nullable=False),
    Column("description", Text),
    ref("task_entity_id", "entities", nullable=True),
    ref("evaluation_protocol_id", "evaluation_protocols", nullable=True),
    ref("condition_set_id", "condition_sets", nullable=True),
    provenance(),
    uq("tenant_id", "workspace_id", "paper_version_id", "id", key="version_scope"),
    mutable=True,
)

experiment_evidence = define(
    "experiment_evidence",
    Scope.WORKSPACE,
    evidence_link("experiment_id", "experiments"),
    mutable=True,
)

results = define(
    "results",
    Scope.WORKSPACE,
    ref("experiment_id", "experiments"),
    # Repeated from the experiment so evidence can be checked against the same paper version.
    ref("paper_version_id", "paper_versions"),
    ref("subject_entity_id", "entities", nullable=True),
    ref("metric_entity_id", "entities"),
    ref("protocol_id", "evaluation_protocols", nullable=True),
    ref("dataset_version_id", "dataset_versions", nullable=True),
    # Exactly as printed, e.g. "94.1" or "12.3 ± 0.4".
    Column("value_text", Text, nullable=False),
    Column("value_numeric", Numeric),
    Column("unit", Text),
    enum_column("direction", MetricDirection),
    enum_column("value_origin", ValueOrigin),
    ref("cited_source_citation_id", "paper_citations", nullable=True),
    ref("condition_overrides_id", "condition_sets", nullable=True),
    # Invariant I10: set by the numeric verifier; NULL until it has run.
    Column("value_matches_evidence", Boolean),
    provenance(),
    ForeignKeyConstraint(
        ["tenant_id", "workspace_id", "paper_version_id", "experiment_id"],
        [
            "experiments.tenant_id",
            "experiments.workspace_id",
            "experiments.paper_version_id",
            "experiments.id",
        ],
        name="fk_results_experiment_of_version",
    ),
    CheckConstraint("length(btrim(value_text)) > 0", name="value_text_not_blank"),
    # Invariant I13.
    CheckConstraint(
        "value_origin <> 'copied_from_cited_work' OR cited_source_citation_id IS NOT NULL",
        name="copied_value_has_citation",
    ),
    mutable=True,
)

result_evidence = define(
    "result_evidence",
    Scope.WORKSPACE,
    evidence_link("result_id", "results"),
    mutable=True,
)

result_uncertainties = define(
    "result_uncertainties",
    Scope.WORKSPACE,
    ref("result_id", "results"),
    enum_column("kind", UncertaintyKind),
    Column("value_text", Text),
    Column("value", Numeric),
    Column("lower_bound", Numeric),
    Column("upper_bound", Numeric),
    Column("sample_count", Integer),
    ref("evidence_span_id", "source_spans", nullable=True),
    CheckConstraint("sample_count IS NULL OR sample_count > 0", name="sample_count_positive"),
)
