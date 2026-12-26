"""Rules the database enforces by itself, whatever the application does.

Most tests here connect as the application role and try to break a rule with plain SQL. If the
API were bypassed or had a bug, these are the guarantees that would still hold.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, Engine, Table, insert, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.domain.common.ids import new_id
from app.infrastructure.postgres.tables import metadata
from app.infrastructure.postgres.tables.analysis import (
    conflict_assessments,
    coverage_records,
    falsification_criteria,
    human_reviews,
    hypotheses,
)
from app.infrastructure.postgres.tables.entities import (
    entities,
    relationship_evidence,
    relationships,
)
from app.infrastructure.postgres.tables.experiments import experiments, results
from app.infrastructure.postgres.tables.extraction import (
    condition_sets,
    conditions,
    extraction_runs,
)
from app.infrastructure.postgres.tables.identity import projects
from tests.integration.conftest import Lab, as_tenant, sha256_of

GLOBAL_TABLES = {"alembic_version", "model_registry", "prompt_registry", "schema_registry"}


@contextmanager
def work(engine: Engine, lab: Lab) -> Iterator[Connection]:
    """One transaction as ``lab``'s tenant. Deferred checks run when the block ends."""
    with engine.begin() as connection:
        as_tenant(connection, lab.tenant_id)
        yield connection


def add(connection: Connection, table: Table, lab: Lab, **values: Any) -> UUID:
    row: dict[str, Any] = {"id": new_id(), "tenant_id": lab.tenant_id}
    if "workspace_id" in table.c:
        row["workspace_id"] = lab.workspace_id
    row.update(values)
    connection.execute(insert(table).values(row))
    return row["id"]  # type: ignore[no-any-return]


def scalar(engine: Engine, sql: str, **parameters: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), parameters).scalar()


def user_id(engine: Engine, lab: Lab, role: str) -> UUID:
    with work(engine, lab) as connection:
        return connection.execute(  # type: ignore[no-any-return]
            text("SELECT id FROM users WHERE external_subject = :subject"),
            {"subject": f"{lab.slug}-{role}"},
        ).scalar_one()


# --------------------------------------------------------------------------- shape
def test_every_tenant_owned_table_has_row_level_security(owner_engine: Engine) -> None:
    """Invariant I5. A new table with tenant_id but no policy fails here."""
    with owner_engine.connect() as connection:
        tables = connection.execute(
            text(
                """
                SELECT c.relname AS name,
                       c.relrowsecurity AS secured,
                       (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies,
                       EXISTS (SELECT 1 FROM pg_attribute a
                               WHERE a.attrelid = c.oid AND a.attname = 'tenant_id'
                                 AND NOT a.attisdropped) AS tenant_owned
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind = 'r'
                """
            )
        ).all()

    unprotected = [
        t.name
        for t in tables
        if (t.tenant_owned or t.name == "tenants") and not (t.secured and t.policies >= 1)
    ]
    assert unprotected == []
    not_tenant_owned = {t.name for t in tables if not t.tenant_owned and t.name != "tenants"}
    assert not_tenant_owned == GLOBAL_TABLES


def test_table_definitions_match_the_migrated_schema(owner_engine: Engine) -> None:
    """The migrations and the table definitions the application uses must not drift apart."""
    with owner_engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        differences = compare_metadata(context, metadata)

    assert differences == []


def test_the_application_role_cannot_bypass_row_level_security(app_engine: Engine) -> None:
    assert scalar(app_engine, "SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user") is (
        False
    )
    owns_tables = scalar(
        app_engine,
        "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user",
    )
    assert owns_tables == 0


# ----------------------------------------------------------------------- isolation
def test_without_a_tenant_the_application_role_sees_nothing(alpha: Lab, app_engine: Engine) -> None:
    alpha.accepted_claim()

    for table in ("tenants", "users", "workspaces", "papers", "source_spans", "claims"):
        assert scalar(app_engine, f"SELECT count(*) FROM {table}") == 0, table


def test_the_application_role_sees_only_the_current_tenant(
    alpha: Lab, beta: Lab, app_engine: Engine
) -> None:
    alpha.accepted_claim()
    beta.paper("Beta's paper")

    with work(app_engine, beta) as connection:
        tenants = connection.execute(text("SELECT id FROM tenants")).scalars().all()
        titles = connection.execute(text("SELECT title FROM papers")).scalars().all()
        claims = connection.execute(text("SELECT count(*) FROM claims")).scalar()
        # Naming the other tenant in the query changes nothing.
        named = connection.execute(
            text("SELECT count(*) FROM papers WHERE tenant_id = :tenant"),
            {"tenant": alpha.tenant_id},
        ).scalar()

    assert tenants == [beta.tenant_id]
    assert titles == ["Beta's paper"]
    assert (claims, named) == (0, 0)


def test_the_application_role_cannot_write_into_another_tenant(
    alpha: Lab, beta: Lab, app_engine: Engine
) -> None:
    alpha.paper("Alpha's paper")

    with pytest.raises(ProgrammingError, match="row-level security"), work(app_engine, beta) as c:
        add(c, projects, alpha, name="Planted")

    with work(app_engine, beta) as connection:
        changed = connection.execute(text("UPDATE papers SET title = 'defaced'")).rowcount
        deleted = connection.execute(text("DELETE FROM paper_identifiers")).rowcount
    assert (changed, deleted) == (0, 0)


def test_the_application_role_cannot_create_tenants(alpha: Lab, app_engine: Engine) -> None:
    statement = text("INSERT INTO tenants (name, slug) VALUES ('Rogue', 'rogue')")

    # Refused by privilege since migration 0011, before the policy is even asked.
    with pytest.raises(ProgrammingError, match="permission denied"), app_engine.begin() as c:
        c.execute(statement)
    with pytest.raises(ProgrammingError, match="permission denied"), work(app_engine, alpha) as c:
        c.execute(statement)


def test_a_reference_cannot_point_into_another_tenant(
    alpha: Lab, beta: Lab, owner_engine: Engine
) -> None:
    """Composite foreign keys hold even for the schema owner, who is exempt from policies."""
    alpha_claim, _ = alpha.evidenced_claim()
    _, beta_span = beta.evidenced_claim()

    with pytest.raises(IntegrityError, match="fk_claim_evidence_evidence_span_id"):
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO claim_evidence "
                    "(tenant_id, workspace_id, claim_id, evidence_span_id, evidence_role) "
                    "VALUES (:tenant, :workspace, :claim, :span, 'support')"
                ),
                {
                    "tenant": alpha.tenant_id,
                    "workspace": alpha.workspace_id,
                    "claim": alpha_claim["id"],
                    "span": beta_span["id"],
                },
            )


def test_an_identity_can_be_resolved_before_the_tenant_is_known(
    alpha: Lab, app_engine: Engine
) -> None:
    with app_engine.connect() as connection:
        found = connection.execute(
            text("SELECT tenant_id, user_status FROM resolve_principal('dev', :subject)"),
            {"subject": f"{alpha.slug}-reviewer"},
        ).one()
        unknown = connection.execute(
            text("SELECT count(*) FROM resolve_principal('dev', 'nobody')")
        ).scalar()

    assert (found.tenant_id, found.user_status) == (alpha.tenant_id, "active")
    assert unknown == 0


# --------------------------------------------------------------------- immutability
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE source_spans SET exact_text = 'reaches an FVD of 78.5'",
        "UPDATE source_spans SET page_start = 1, page_end = 1",
        "DELETE FROM source_spans",
        "UPDATE document_assets SET byte_size = 1",
        "DELETE FROM document_assets",
        "UPDATE parse_runs SET parser_version = '2.0'",
        "UPDATE claim_reviews SET reason = 'rewritten'",
        "DELETE FROM claim_reviews",
        "UPDATE claim_versions SET snapshot = '{}'",
        "UPDATE audit_events SET action = 'nothing.happened'",
        "DELETE FROM audit_events",
    ],
)
def test_evidence_and_history_cannot_be_changed_or_deleted(
    alpha: Lab, owner_engine: Engine, statement: str
) -> None:
    """Invariant I2, checked as the schema owner: nobody edits these rows."""
    alpha.accepted_claim()

    with pytest.raises(IntegrityError, match="invariant I2"), owner_engine.begin() as connection:
        connection.execute(text(statement))


@pytest.mark.parametrize(
    "statement",
    [
        # Invariant I3.
        f"UPDATE paper_versions SET content_hash = '{sha256_of('other')}'",
        "UPDATE paper_versions SET primary_asset_id = NULL",
        # Decision OQ-4: content is corrected by a new version, never edited.
        "UPDATE claims SET proposition = 'reaches an FVD of 78.5'",
        "UPDATE claims SET epistemic_status = 'author_interpreted'",
        "UPDATE claims SET paper_version_id = NULL, epistemic_status = 'system_inferred'",
        "UPDATE claim_evidence SET evidence_role = 'context'",
    ],
)
def test_the_content_of_a_record_cannot_be_edited_in_place(
    alpha: Lab, app_engine: Engine, statement: str
) -> None:
    alpha.accepted_claim()

    with pytest.raises(IntegrityError, match="invariant I2"), work(app_engine, alpha) as connection:
        connection.execute(text(statement))


def test_a_span_must_carry_the_hash_of_its_own_text(alpha: Lab, owner_engine: Engine) -> None:
    _, span = alpha.evidenced_claim()
    copy = (
        "INSERT INTO source_spans (tenant_id, workspace_id, paper_version_id, asset_id, "
        "parse_run_id, span_kind, page_start, page_end, char_start, char_end, exact_text, "
        "normalized_text, content_hash) "
        "SELECT tenant_id, workspace_id, paper_version_id, asset_id, parse_run_id, span_kind, "
        "page_start, page_end, char_start, char_end, exact_text, {text}, content_hash "
        "FROM source_spans WHERE id = :span"
    )

    with owner_engine.begin() as connection:
        connection.execute(text(copy.format(text="normalized_text")), {"span": span["id"]})
    with pytest.raises(IntegrityError, match="content_hash_matches_text"):
        with owner_engine.begin() as connection:
            connection.execute(text(copy.format(text="'tampered'")), {"span": span["id"]})


def test_a_span_cannot_mix_two_paper_versions(alpha: Lab, owner_engine: Engine) -> None:
    """Locator rule R2: the parse run belongs to the asset, and the asset to the version."""
    _, span = alpha.evidenced_claim()
    other = alpha.version(alpha.paper("Another paper")["id"])

    with pytest.raises(IntegrityError, match="fk_source_spans_locator"):
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO source_spans (tenant_id, workspace_id, paper_version_id, "
                    "asset_id, parse_run_id, span_kind, page_start, page_end, char_start, "
                    "char_end, exact_text, normalized_text, content_hash) "
                    "SELECT tenant_id, workspace_id, :version, asset_id, parse_run_id, "
                    "span_kind, page_start, page_end, char_start, char_end, exact_text, "
                    "normalized_text, content_hash FROM source_spans WHERE id = :span"
                ),
                {"span": span["id"], "version": other["id"]},
            )


def test_a_paper_version_is_defined_by_its_primary_asset(alpha: Lab, app_engine: Engine) -> None:
    paper = alpha.paper()
    version = {
        "id": new_id(),
        "tenant": alpha.tenant_id,
        "workspace": alpha.workspace_id,
        "paper": paper["id"],
        "hash": sha256_of("claimed bytes"),
    }
    insert_version = text(
        "INSERT INTO paper_versions (id, tenant_id, workspace_id, paper_id, version_label, "
        "source, content_hash) VALUES (:id, :tenant, :workspace, :paper, 'v1', 'arxiv', :hash)"
    )

    with pytest.raises(IntegrityError, match="invariant I3"), work(app_engine, alpha) as connection:
        connection.execute(insert_version, version)

    with pytest.raises(IntegrityError, match="invariant I3"), work(app_engine, alpha) as connection:
        connection.execute(insert_version, version)
        asset_id = new_id()
        connection.execute(
            text(
                "INSERT INTO document_assets (id, tenant_id, workspace_id, paper_version_id, "
                "asset_kind, storage_key, sha256, byte_size, media_type) VALUES (:asset, :tenant, "
                ":workspace, :id, 'primary_pdf', 'k', :other, 1, 'application/pdf')"
            ),
            {**version, "asset": asset_id, "other": sha256_of("different bytes")},
        )
        connection.execute(
            text("UPDATE paper_versions SET primary_asset_id = :asset WHERE id = :id"),
            {"asset": asset_id, "id": version["id"]},
        )


# -------------------------------------------------------------- invariant I1 and §5.2
def test_a_claim_cannot_be_accepted_without_evidence_even_with_plain_sql(
    alpha: Lab, app_engine: Engine
) -> None:
    claim, _ = alpha.evidenced_claim()
    accept = text("UPDATE claims SET review_status = 'human_verified' WHERE id = :claim")

    # The link exists but nobody has confirmed it.
    with pytest.raises(IntegrityError, match="invariant I1"), work(app_engine, alpha) as connection:
        connection.execute(accept, {"claim": claim["id"]})

    with work(app_engine, alpha) as connection:
        statuses = connection.execute(text("SELECT review_status FROM claims")).scalars().all()
    assert statuses == ["proposed"]  # nothing was committed


def test_an_accepted_claim_cannot_lose_its_evidence(alpha: Lab, app_engine: Engine) -> None:
    claim = alpha.accepted_claim()
    link = {"link": claim["evidence"][0]["id"]}

    with pytest.raises(IntegrityError, match="invariant I1"), work(app_engine, alpha) as connection:
        connection.execute(
            text(
                "UPDATE claim_evidence SET verification_status = 'human_rejected' WHERE id = :link"
            ),
            link,
        )
    with pytest.raises(IntegrityError, match="invariant I1"), work(app_engine, alpha) as connection:
        connection.execute(text("DELETE FROM claim_evidence WHERE id = :link"), link)

    # Disputing the claim in the same transaction is the legitimate way to do it.
    with work(app_engine, alpha) as connection:
        connection.execute(text("DELETE FROM claim_evidence WHERE id = :link"), link)
        connection.execute(
            text("UPDATE claims SET review_status = 'disputed' WHERE id = :claim"),
            {"claim": claim["id"]},
        )


def test_the_review_lifecycle_is_enforced_by_the_database(alpha: Lab, app_engine: Engine) -> None:
    claim, _ = alpha.evidenced_claim()

    with pytest.raises(IntegrityError, match="review lifecycle"), work(app_engine, alpha) as c:
        c.execute(text("UPDATE claims SET review_status = 'disputed'"))

    with pytest.raises(IntegrityError, match="must be inserted as proposed"):
        with work(app_engine, alpha) as connection:
            connection.execute(
                text(
                    "INSERT INTO claims (tenant_id, workspace_id, paper_version_id, claim_type, "
                    "proposition, epistemic_status, origin, review_status) VALUES (:tenant, "
                    ":workspace, :version, 'background', 'Already true.', 'author_reported', "
                    "'human_created', 'human_verified')"
                ),
                {
                    "tenant": alpha.tenant_id,
                    "workspace": alpha.workspace_id,
                    "version": claim["paper_version_id"],
                },
            )


def test_an_extracted_item_must_name_its_extraction_run(alpha: Lab, app_engine: Engine) -> None:
    """Invariant I6."""
    claim, _ = alpha.evidenced_claim()

    with pytest.raises(IntegrityError, match="extracted_has_run"), work(app_engine, alpha) as c:
        c.execute(
            text(
                "INSERT INTO claims (tenant_id, workspace_id, paper_version_id, claim_type, "
                "proposition, epistemic_status, origin) VALUES (:tenant, :workspace, :version, "
                "'background', 'From nowhere.', 'author_reported', 'extracted')"
            ),
            {
                "tenant": alpha.tenant_id,
                "workspace": alpha.workspace_id,
                "version": claim["paper_version_id"],
            },
        )


def test_a_finished_extraction_run_is_frozen(alpha: Lab, app_engine: Engine) -> None:
    version = alpha.version(alpha.paper()["id"])
    parse_run = alpha.parse_run(version["id"])
    with work(app_engine, alpha) as connection:
        run = add(
            connection,
            extraction_runs,
            alpha,
            parse_run_id=parse_run["id"],
            provider="none",
            model_name="none",
            prompt_name="claims",
            prompt_version="1",
            schema_name="claims",
            schema_version="1",
            config_hash="0" * 64,
        )
        connection.execute(
            text(
                "UPDATE extraction_runs SET status = 'succeeded', finished_at = now() WHERE id = :r"
            ),
            {"r": run},
        )

    with pytest.raises(IntegrityError, match="invariant I2"), work(app_engine, alpha) as connection:
        connection.execute(text("UPDATE extraction_runs SET cost_estimate_usd = 0"))


# ------------------------------------------------------------- conditions and results
def test_a_stated_condition_needs_its_evidence(alpha: Lab, app_engine: Engine) -> None:
    """Invariant I14, and the difference between not reported and missing."""
    _, span = alpha.evidenced_claim()
    with work(app_engine, alpha) as connection:
        condition_set = add(connection, condition_sets, alpha, label="Table 3")
        add(
            connection,
            conditions,
            alpha,
            condition_set_id=condition_set,
            key="resolution",
            value_text="64x64",
            value_source="stated",
            evidence_span_id=span["id"],
        )
        add(
            connection,
            conditions,
            alpha,
            condition_set_id=condition_set,
            key="fvd_feature_extractor",
            value_source="not_reported",
        )

    def condition(**values: Any) -> None:
        with work(app_engine, alpha) as connection:
            add(connection, conditions, alpha, condition_set_id=condition_set, **values)

    with pytest.raises(IntegrityError, match="stated_has_evidence"):
        condition(key="context_frames", value_text="2", value_source="stated")
    with pytest.raises(IntegrityError, match="not_reported_has_no_value"):
        condition(key="seeds", value_text="3", value_source="not_reported")
    with pytest.raises(IntegrityError, match="inferred_has_basis"):
        condition(key="split", value_text="test", value_source="inferred")
    with pytest.raises(IntegrityError, match="key_format"):
        condition(key="Batch Size", value_text="16", value_source="stated_elsewhere")
    with pytest.raises(IntegrityError, match="uq_conditions_condition_set_id_key"):
        condition(key="resolution", value_text="128x128", value_source="stated_elsewhere")


def test_results_name_their_metric_and_the_source_of_copied_numbers(
    alpha: Lab, app_engine: Engine
) -> None:
    claim, _ = alpha.evidenced_claim()
    version_id = claim["paper_version_id"]
    with work(app_engine, alpha) as connection:
        metric = add(connection, entities, alpha, entity_type="metric", canonical_name="FVD")
        dataset = add(connection, entities, alpha, entity_type="dataset", canonical_name="BAIR")
        experiment = add(
            connection,
            experiments,
            alpha,
            paper_version_id=version_id,
            label="Table 3",
            origin="human_created",
        )

    def result(**values: Any) -> None:
        row = {
            "experiment_id": experiment,
            "paper_version_id": version_id,
            "metric_entity_id": metric,
            "value_text": "87.5",
            "value_numeric": 87.5,
            "direction": "lower_is_better",
            "value_origin": "own_measurement",
            "origin": "human_created",
            **values,
        }
        with work(app_engine, alpha) as connection:
            add(connection, results, alpha, **row)

    result()
    # Invariant I13.
    with pytest.raises(IntegrityError, match="copied_value_has_citation"):
        result(value_origin="copied_from_cited_work")
    with pytest.raises(IntegrityError, match="must reference an entity of type metric"):
        result(metric_entity_id=dataset)
    with pytest.raises(IntegrityError, match="uq_entities_active_name"):
        with work(app_engine, alpha) as connection:
            add(connection, entities, alpha, entity_type="metric", canonical_name="fvd")


# ---------------------------------------------------------- relationships and analysis
def test_a_relationship_needs_the_basis_it_claims(alpha: Lab, app_engine: Engine) -> None:
    """Invariant I4, and typed references that stay inside the workspace (I5)."""
    claim, span = alpha.evidenced_claim()
    with work(app_engine, alpha) as connection:
        paper = connection.execute(text("SELECT id FROM papers")).scalar_one()
        method = add(connection, entities, alpha, entity_type="method", canonical_name="EVP")

    def relationship(connection: Connection, **values: Any) -> UUID:
        return add(
            connection,
            relationships,
            alpha,
            **{
                "subject_type": "paper",
                "subject_id": paper,
                "predicate": "PROPOSES",
                "object_type": "entity",
                "object_id": method,
                "basis": "evidence",
                "origin": "human_created",
                **values,
            },
        )

    with pytest.raises(IntegrityError, match="invariant I4"), work(app_engine, alpha) as connection:
        relationship(connection)

    with work(app_engine, alpha) as connection:
        linked = relationship(connection)
        add(
            connection,
            relationship_evidence,
            alpha,
            relationship_id=linked,
            evidence_span_id=span["id"],
            evidence_role="support",
        )
    with pytest.raises(IntegrityError, match="invariant I4"), work(app_engine, alpha) as connection:
        connection.execute(text("DELETE FROM relationship_evidence"))

    with pytest.raises(IntegrityError, match="inference_has_rule_and_inputs"):
        with work(app_engine, alpha) as connection:
            relationship(connection, basis="inference")
    with pytest.raises(IntegrityError, match="human_has_reviewer"):
        with work(app_engine, alpha) as connection:
            relationship(connection, basis="human")
    with pytest.raises(IntegrityError, match="invariant I5"), work(app_engine, alpha) as connection:
        relationship(connection, object_id=new_id())
    # A claim is not an entity: the type column has to tell the truth.
    with pytest.raises(IntegrityError, match="invariant I5"), work(app_engine, alpha) as connection:
        relationship(connection, object_id=claim["id"])


def test_a_hypothesis_is_accepted_only_when_it_can_be_falsified(
    alpha: Lab, app_engine: Engine
) -> None:
    """Invariant I8 and requirements E1 and E4, with plain SQL."""
    project = alpha.researcher.post(f"{alpha.base}/projects", {"name": "Drift"})["id"]
    with (
        pytest.raises(IntegrityError, match="starts as a draft or proposed"),
        work(app_engine, alpha) as connection,
    ):
        add(connection, hypotheses, alpha, project_id=project, origin="human",
            statement="Accepted at once.", status="accepted")  # fmt: skip
    with work(app_engine, alpha) as connection:
        hypothesis = add(
            connection,
            hypotheses,
            alpha,
            project_id=project,
            origin="human",
            statement="Latent rollouts drift more slowly than pixel rollouts.",
        )

    def update(**values: Any) -> None:
        assignments = ", ".join(f"{column} = :{column}" for column in values)
        with work(app_engine, alpha) as connection:
            connection.execute(
                text(f"UPDATE hypotheses SET {assignments} WHERE id = :id"),
                {"id": hypothesis, **values},
            )

    with pytest.raises(IntegrityError, match="null_hypothesis_addressed"):
        update(status="proposed")
    with pytest.raises(IntegrityError, match="cannot move from draft to accepted"):
        update(status="accepted", null_hypothesis="No difference in drift.")
    update(status="proposed", null_hypothesis="No difference in drift.")
    update(status="under_review")
    with pytest.raises(IntegrityError, match="content cannot change"):
        update(statement="Latent rollouts drift faster.")
    with pytest.raises(IntegrityError, match="requirement E1"):
        update(status="accepted")

    update(status="proposed")  # a reviewer asked for changes
    update(predicted_observation="Latent models keep FVD lower at 100 frames.")
    update(status="under_review")
    with pytest.raises(IntegrityError, match="accepted_has_coverage"):
        update(status="accepted")

    update(status="proposed")
    with work(app_engine, alpha) as connection:
        coverage = add(
            connection,
            coverage_records,
            alpha,
            project_id=project,
            corpus_snapshot_id="snapshot-1",
            papers_considered=43,
            limitations="Only papers in the workspace were searched.",
        )
    update(coverage_record_id=coverage, counterevidence_searched_at="2026-12-08T00:00:00+00:00")
    update(status="under_review")

    # Requirement E4: only a person's approving review accepts a hypothesis.
    with pytest.raises(IntegrityError, match="requirement E4"):
        update(status="accepted")
    reviewer = user_id(app_engine, alpha, "reviewer")
    with work(app_engine, alpha) as connection:
        add(
            connection,
            human_reviews,
            alpha,
            project_id=project,
            object_type="hypothesis",
            object_id=hypothesis,
            reviewer_id=reviewer,
            decision="approved",
        )
    with pytest.raises(IntegrityError, match="invariant I8"):
        update(status="accepted")

    # Criteria change only while the hypothesis may change.
    criterion = {
        "project_id": project,
        "hypothesis_id": hypothesis,
        "observable_outcome": "FVD at 100 frames",
        "decision_rule": "Rejected if the latent model is not at least 10% better.",
    }
    with pytest.raises(IntegrityError, match="is under_review"), work(app_engine, alpha) as c:
        add(c, falsification_criteria, alpha, **criterion)
    update(status="proposed")
    with work(app_engine, alpha) as connection:
        add(connection, falsification_criteria, alpha, **criterion)
    update(status="under_review")
    update(status="accepted")

    with pytest.raises(DBAPIError, match="is accepted"), work(app_engine, alpha) as connection:
        connection.execute(text("DELETE FROM falsification_criteria"))
    with pytest.raises(DBAPIError, match="never deleted"), work(app_engine, alpha) as connection:
        connection.execute(text("DELETE FROM hypotheses WHERE id = :id"), {"id": hypothesis})
    with pytest.raises(IntegrityError, match="cannot move from accepted to proposed"):
        update(status="proposed")
    update(status="archived")


def test_a_conflict_assessment_keeps_its_pair_its_decision_and_its_history(
    alpha: Lab, app_engine: Engine
) -> None:
    """Invariant I9 and requirement D4, with plain SQL."""
    project = alpha.researcher.post(f"{alpha.base}/projects", {"name": "Disagreement"})["id"]
    body = {"claim_type": "empirical_finding", "epistemic_status": "human_asserted",
            "project_id": project}  # fmt: skip
    first = alpha.researcher.post(
        f"{alpha.base}/claims", {**body, "proposition": "Attention improves long rollouts."}
    )["id"]
    second = alpha.researcher.post(
        f"{alpha.base}/claims", {**body, "proposition": "Attention does not help long rollouts."}
    )["id"]
    low, high = sorted([f"claim:{first}", f"claim:{second}"])
    pair = {
        "project_id": project,
        "side_a_type": "claim",
        "side_a_id": second,
        "side_b_type": "claim",
        "side_b_id": first,
    }
    with (
        pytest.raises(IntegrityError, match="pair_key_matches_sides"),
        work(app_engine, alpha) as c,
    ):
        add(c, conflict_assessments, alpha, **pair, pair_key=f"{high}|{low}")
    with work(app_engine, alpha) as connection:
        assessment = add(connection, conflict_assessments, alpha, **pair, pair_key=f"{low}|{high}")
    with (
        pytest.raises(IntegrityError, match="uq_conflict_assessments_current_pair"),
        work(app_engine, alpha) as connection,
    ):
        add(connection, conflict_assessments, alpha, **pair, pair_key=f"{low}|{high}")

    def update(**values: Any) -> None:
        assignments = ", ".join(f"{column} = :{column}" for column in values)
        with work(app_engine, alpha) as connection:
            connection.execute(
                text(f"UPDATE conflict_assessments SET {assignments} WHERE id = :id"),
                {"id": assessment, **values},
            )

    reviewer = user_id(app_engine, alpha, "reviewer")
    decided = {"decided_by": reviewer, "decided_at": "2026-12-15T00:00:00+00:00"}
    with pytest.raises(IntegrityError, match="cannot change"):
        update(side_b_id=second)
    with pytest.raises(IntegrityError, match="cannot move from candidate to assessed"):
        update(status="assessed", conflict_type="conditional", decision="conflict", **decided)
    with pytest.raises(IntegrityError, match="needs a reason"):
        update(status="dismissed", **decided)
    update(status="under_review")
    update(status="assessed", conflict_type="conditional", decision="conflict", **decided)
    with pytest.raises(IntegrityError, match="revise it as a new assessment"):
        update(decision="no conflict")
    with pytest.raises(DBAPIError, match="never deleted"), work(app_engine, alpha) as connection:
        connection.execute(text("DELETE FROM conflict_assessments"))

    # A revision is a new row that replaces the old one; the old one stays as history.
    with work(app_engine, alpha) as connection:
        connection.execute(
            text("UPDATE conflict_assessments SET is_current = false WHERE id = :id"),
            {"id": assessment},
        )
        add(connection, conflict_assessments, alpha, **pair, pair_key=f"{low}|{high}",
            supersedes_id=assessment)  # fmt: skip
    with pytest.raises(IntegrityError, match="cannot become current again"):
        update(is_current=True)
    with (
        pytest.raises(IntegrityError, match="uq_conflict_assessments_one_successor"),
        work(app_engine, alpha) as connection,
    ):
        add(connection, conflict_assessments, alpha, **pair, pair_key=f"{low}|{high}",
            supersedes_id=assessment, is_current=False)  # fmt: skip
