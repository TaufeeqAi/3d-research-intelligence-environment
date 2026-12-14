"""Conflict assessments, gap analyses and hypotheses become workflows.

The tables of research analysis exist since 0002. This revision adds what their workflows need
and makes the database enforce the rules a reviewer relies on:

* ``conflict_assessments`` gains the pair key (one current assessment per pair), the origin
  (a researcher or the detection rules), the proposed type next to the reviewer's decision,
  the analysis the rules produced, and ``is_current`` for the history: a revision is a new row
  that supersedes the old one, never an edit. Status moves candidate → under_review →
  assessed | dismissed (a candidate may also be dismissed at once); a new assessment starts as
  a candidate; a decided assessment is final; sides, origin and history never change; nothing
  is deleted. A dismissal needs a reason.
* ``conflict_assessment_evidence`` and ``coverage_records`` are written once.
* ``hypotheses`` gains ``basis`` (what a draft was drafted from). Status moves draft →
  proposed → under_review → accepted | rejected, back to proposed when a reviewer asks for
  changes, and to archived from any settled state. Content can change only while the
  hypothesis is a draft or proposed, and the same holds for its evidence links, falsification
  criteria and experiment proposals. A new hypothesis starts as a draft or proposed. An
  accepted hypothesis needs a prediction (requirement E1) and a person's approving review
  (requirement E4: a drafted hypothesis stays proposed until a person accepts it). Hypotheses
  are archived, never deleted.

The new rules are triggers that act on changes, so records written before this revision keep
their state.
* ``research_runs`` records its workflow: an answer, a gap analysis or a hypothesis draft.
* ``conditions`` accepts the value source ``planned``, for the planned conditions of an
  experiment proposal; such a condition belongs to a project's condition set.

Like 0002, this revision keeps its own frozen lists and never imports application code.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0007'
down_revision: str | Sequence[str] | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONFLICT_TYPES = (
    "direct_empirical", "conditional", "methodological", "terminological", "different_scope",
    "statistical_uncertainty", "extraction_artifact", "insufficient_evidence", "no_conflict",
)
VALUE_SOURCES = ("stated", "stated_elsewhere", "inferred", "not_reported")
WORKFLOWS = ("answer", "gap_analysis", "hypothesis_draft")
WRITTEN_ONCE = ("conflict_assessment_evidence", "coverage_records")
# (table, how a row reaches its hypothesis)
HYPOTHESIS_PARTS = (
    ("hypothesis_evidence", "hypothesis_id"),
    ("falsification_criteria", "hypothesis_id"),
    ("experiment_proposals", "hypothesis_id"),
    ("experiment_baselines", "experiment_proposal_id"),
)

_SIDE_A = "(side_a_type || ':' || side_a_id::text) COLLATE \"C\""
_SIDE_B = "(side_b_type || ':' || side_b_id::text) COLLATE \"C\""
PAIR_KEY = f"LEAST({_SIDE_A}, {_SIDE_B}) || '|' || GREATEST({_SIDE_A}, {_SIDE_B})"


def _run(sql: str) -> None:
    """Execute SQL exactly as written."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def _values(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


FUNCTIONS = r"""
-- Conflict assessments: a fixed pair, a fixed history, a final decision.
CREATE FUNCTION enforce_conflict_assessment_rules() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'conflict assessments are kept as history and never deleted'
      USING ERRCODE = 'check_violation';
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'candidate' THEN
      RAISE EXCEPTION 'a conflict assessment starts as a candidate, not %', NEW.status
        USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;
  IF ROW(NEW.project_id, NEW.side_a_type, NEW.side_a_id, NEW.side_b_type, NEW.side_b_id,
         NEW.pair_key, NEW.origin, NEW.supersedes_id, NEW.created_at, NEW.created_by)
     IS DISTINCT FROM
     ROW(OLD.project_id, OLD.side_a_type, OLD.side_a_id, OLD.side_b_type, OLD.side_b_id,
         OLD.pair_key, OLD.origin, OLD.supersedes_id, OLD.created_at, OLD.created_by)
  THEN
    RAISE EXCEPTION 'the sides, origin and history of conflict assessment % cannot change', OLD.id
      USING ERRCODE = 'check_violation';
  END IF;
  IF NOT OLD.is_current AND NEW.is_current THEN
    RAISE EXCEPTION 'conflict assessment % was replaced and cannot become current again', OLD.id
      USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.status IN ('assessed', 'dismissed') THEN
    IF ROW(NEW.status, NEW.conflict_type, NEW.proposed_type, NEW.matching_conditions,
           NEW.differing_conditions, NEW.unknown_conditions, NEW.alternative_explanations,
           NEW.analysis, NEW.decision, NEW.decision_rationale, NEW.decided_by, NEW.decided_at)
       IS DISTINCT FROM
       ROW(OLD.status, OLD.conflict_type, OLD.proposed_type, OLD.matching_conditions,
           OLD.differing_conditions, OLD.unknown_conditions, OLD.alternative_explanations,
           OLD.analysis, OLD.decision, OLD.decision_rationale, OLD.decided_by, OLD.decided_at)
    THEN
      RAISE EXCEPTION 'conflict assessment % is %; revise it as a new assessment', OLD.id,
        OLD.status USING ERRCODE = 'check_violation';
    END IF;
  ELSIF NEW.status <> OLD.status AND (OLD.status, NEW.status) NOT IN (
      ('candidate', 'under_review'), ('candidate', 'dismissed'),
      ('under_review', 'assessed'), ('under_review', 'dismissed'))
  THEN
    RAISE EXCEPTION 'conflict assessment status cannot move from % to %', OLD.status, NEW.status
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.status = 'dismissed' AND OLD.status <> 'dismissed' AND (NEW.decision_rationale IS NULL
     OR NEW.decided_by IS NULL OR NEW.decided_at IS NULL) THEN
    RAISE EXCEPTION 'dismissing conflict assessment % needs a reason, a reviewer and a time', OLD.id
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;

-- Hypotheses: a fixed origin, the lifecycle of ontology 5.4, and no edits under review.
CREATE FUNCTION enforce_hypothesis_rules() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'hypotheses are archived, never deleted' USING ERRCODE = 'check_violation';
  END IF;
  IF TG_OP = 'INSERT' THEN
    IF NEW.status NOT IN ('draft', 'proposed') THEN
      RAISE EXCEPTION 'a hypothesis starts as a draft or proposed, not %', NEW.status
        USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;
  IF ROW(NEW.project_id, NEW.origin, NEW.generating_run_id, NEW.created_at, NEW.created_by)
     IS DISTINCT FROM
     ROW(OLD.project_id, OLD.origin, OLD.generating_run_id, OLD.created_at, OLD.created_by)
  THEN
    RAISE EXCEPTION 'the origin of hypothesis % cannot change', OLD.id
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.status <> OLD.status AND (OLD.status, NEW.status) NOT IN (
      ('draft', 'proposed'), ('draft', 'archived'), ('proposed', 'under_review'),
      ('proposed', 'archived'), ('under_review', 'accepted'), ('under_review', 'rejected'),
      ('under_review', 'proposed'), ('accepted', 'archived'), ('rejected', 'archived'))
  THEN
    RAISE EXCEPTION 'hypothesis status cannot move from % to %', OLD.status, NEW.status
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.status = 'accepted' AND OLD.status <> 'accepted' AND NEW.predicted_observation IS NULL
  THEN
    RAISE EXCEPTION 'requirement E1: hypothesis % has no predicted observation', OLD.id
      USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.status NOT IN ('draft', 'proposed') AND
     ROW(NEW.statement, NEW.motivation, NEW.null_hypothesis, NEW.null_not_applicable_reason,
         NEW.assumptions, NEW.predicted_observation, NEW.coverage_record_id,
         NEW.counterevidence_searched_at, NEW.feasibility, NEW.basis)
     IS DISTINCT FROM
     ROW(OLD.statement, OLD.motivation, OLD.null_hypothesis, OLD.null_not_applicable_reason,
         OLD.assumptions, OLD.predicted_observation, OLD.coverage_record_id,
         OLD.counterevidence_searched_at, OLD.feasibility, OLD.basis)
  THEN
    RAISE EXCEPTION 'hypothesis % is % and its content cannot change', OLD.id, OLD.status
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;

-- Requirement E4: only a person's approving review accepts a hypothesis.
CREATE FUNCTION assert_hypothesis_approved() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
BEGIN
  IF NEW.status = 'accepted' AND NOT EXISTS (
    SELECT 1 FROM human_reviews r
    WHERE r.tenant_id = NEW.tenant_id AND r.object_type = 'hypothesis'
      AND r.object_id = NEW.id AND r.decision = 'approved')
  THEN
    RAISE EXCEPTION 'requirement E4: hypothesis % is accepted without an approving review', NEW.id
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END
$$;

-- Evidence links, criteria and proposals change only while their hypothesis may change.
-- Argument: the column that leads to the hypothesis (hypothesis_id or experiment_proposal_id).
CREATE FUNCTION assert_hypothesis_editable() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  rows jsonb[];
  item jsonb;
  hypothesis uuid;
  current_status text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    rows := ARRAY[to_jsonb(NEW)];
  ELSIF TG_OP = 'DELETE' THEN
    rows := ARRAY[to_jsonb(OLD)];
  ELSE
    rows := ARRAY[to_jsonb(OLD), to_jsonb(NEW)];
  END IF;
  FOREACH item IN ARRAY rows LOOP
    IF TG_ARGV[0] = 'experiment_proposal_id' THEN
      SELECT p.hypothesis_id INTO hypothesis FROM experiment_proposals p
      WHERE p.id = (item ->> 'experiment_proposal_id')::uuid;
    ELSE
      hypothesis := (item ->> 'hypothesis_id')::uuid;
    END IF;
    SELECT h.status INTO current_status FROM hypotheses h WHERE h.id = hypothesis;
    IF current_status IS NOT NULL AND current_status NOT IN ('draft', 'proposed') THEN
      RAISE EXCEPTION 'hypothesis % is %; its % cannot change', hypothesis, current_status,
        TG_TABLE_NAME USING ERRCODE = 'check_violation';
    END IF;
  END LOOP;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END
$$;

-- A planned condition belongs to the plan of a project, never to a paper.
CREATE FUNCTION assert_planned_condition() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
BEGIN
  IF NEW.value_source = 'planned' AND NOT EXISTS (
    SELECT 1 FROM condition_sets s WHERE s.id = NEW.condition_set_id AND s.project_id IS NOT NULL)
  THEN
    RAISE EXCEPTION 'a planned condition must belong to a project''s condition set'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;
"""

FUNCTION_SIGNATURES = (
    "enforce_conflict_assessment_rules()",
    "enforce_hypothesis_rules()",
    "assert_hypothesis_approved()",
    "assert_hypothesis_editable()",
    "assert_planned_condition()",
)


def upgrade() -> None:
    # ------------------------------------------------------------ research runs
    op.add_column(
        'research_runs',
        sa.Column('workflow', sa.Text(), server_default=sa.text("'answer'"), nullable=False),
    )
    op.create_check_constraint(
        op.f('ck_research_runs_workflow_valid'), 'research_runs',
        f"workflow IN ({_values(WORKFLOWS)})",
    )
    op.create_index('ix_research_runs_workflow', 'research_runs', ['project_id', 'workflow'])

    # ------------------------------------------------------- conflict assessments
    op.add_column('conflict_assessments', sa.Column('pair_key', sa.Text(), nullable=True))
    _run(f"UPDATE conflict_assessments SET pair_key = {PAIR_KEY};")
    op.alter_column('conflict_assessments', 'pair_key', nullable=False)
    op.add_column(
        'conflict_assessments',
        sa.Column('origin', sa.Text(), server_default=sa.text("'human'"), nullable=False),
    )
    op.add_column('conflict_assessments', sa.Column('proposed_type', sa.Text(), nullable=True))
    op.add_column(
        'conflict_assessments',
        sa.Column(
            'analysis', postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"), nullable=False,
        ),
    )
    op.add_column(
        'conflict_assessments',
        sa.Column('is_current', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    )
    op.create_check_constraint(
        op.f('ck_conflict_assessments_origin_valid'), 'conflict_assessments',
        "origin IN ('human', 'system_detected')",
    )
    op.create_check_constraint(
        op.f('ck_conflict_assessments_proposed_type_valid'), 'conflict_assessments',
        f"proposed_type IN ({_values(CONFLICT_TYPES)})",
    )
    op.create_check_constraint(
        op.f('ck_conflict_assessments_pair_key_matches_sides'), 'conflict_assessments',
        f"pair_key = {PAIR_KEY}",
    )
    # Earlier revisions of one pair are no longer current. Of several assessments of one pair
    # that no revision replaced, the newest stays current.
    _run(
        "UPDATE conflict_assessments a SET is_current = false WHERE EXISTS "
        "(SELECT 1 FROM conflict_assessments b WHERE b.supersedes_id = a.id);"
    )
    _run(
        "UPDATE conflict_assessments a SET is_current = false FROM ("
        "SELECT id, row_number() OVER (PARTITION BY tenant_id, project_id, pair_key "
        "ORDER BY created_at DESC, id DESC) AS position FROM conflict_assessments "
        "WHERE is_current) ranked WHERE ranked.id = a.id AND ranked.position > 1;"
    )
    op.create_index(
        'uq_conflict_assessments_current_pair', 'conflict_assessments',
        ['tenant_id', 'project_id', 'pair_key'], unique=True,
        postgresql_where=sa.text('is_current'),
    )
    op.create_index(
        'uq_conflict_assessments_one_successor', 'conflict_assessments', ['supersedes_id'],
        unique=True, postgresql_where=sa.text('supersedes_id IS NOT NULL'),
    )

    # ----------------------------------------------------------------- hypotheses
    op.add_column(
        'hypotheses',
        sa.Column(
            'basis', postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"), nullable=False,
        ),
    )

    # ----------------------------------------------------------------- conditions
    op.drop_constraint(op.f('ck_conditions_value_source_valid'), 'conditions', type_='check')
    op.create_check_constraint(
        op.f('ck_conditions_value_source_valid'), 'conditions',
        f"value_source IN ({_values((*VALUE_SOURCES, 'planned'))})",
    )

    # ------------------------------------------------------------------ triggers
    _run(FUNCTIONS)
    for signature in FUNCTION_SIGNATURES:
        _run(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC;")
    _run(
        "CREATE TRIGGER conflict_assessments_rules BEFORE INSERT OR UPDATE OR DELETE ON "
        "conflict_assessments FOR EACH ROW EXECUTE FUNCTION enforce_conflict_assessment_rules();"
    )
    _run(
        "CREATE TRIGGER hypotheses_rules BEFORE INSERT OR UPDATE OR DELETE ON hypotheses "
        "FOR EACH ROW EXECUTE FUNCTION enforce_hypothesis_rules();"
    )
    _run(
        "CREATE CONSTRAINT TRIGGER hypotheses_approved AFTER INSERT OR UPDATE ON hypotheses "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION assert_hypothesis_approved();"
    )
    for table, column in HYPOTHESIS_PARTS:
        _run(
            f"CREATE TRIGGER {table}_editable BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION assert_hypothesis_editable('{column}');"
        )
    for table in WRITTEN_ONCE:
        _run(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_change();"
        )
    _run(
        "CREATE TRIGGER conditions_planned BEFORE INSERT OR UPDATE ON conditions "
        "FOR EACH ROW EXECUTE FUNCTION assert_planned_condition();"
    )


def downgrade() -> None:
    _run("DROP TRIGGER IF EXISTS conditions_planned ON conditions;")
    for table in WRITTEN_ONCE:
        _run(f"DROP TRIGGER IF EXISTS {table}_immutable ON {table};")
    for table, _ in HYPOTHESIS_PARTS:
        _run(f"DROP TRIGGER IF EXISTS {table}_editable ON {table};")
    _run("DROP TRIGGER IF EXISTS hypotheses_approved ON hypotheses;")
    _run("DROP TRIGGER IF EXISTS hypotheses_rules ON hypotheses;")
    _run("DROP TRIGGER IF EXISTS conflict_assessments_rules ON conflict_assessments;")
    for signature in FUNCTION_SIGNATURES:
        _run(f"DROP FUNCTION IF EXISTS {signature};")

    _run("DELETE FROM conditions WHERE value_source = 'planned';")
    op.drop_constraint(op.f('ck_conditions_value_source_valid'), 'conditions', type_='check')
    op.create_check_constraint(
        op.f('ck_conditions_value_source_valid'), 'conditions',
        f"value_source IN ({_values(VALUE_SOURCES)})",
    )

    op.drop_column('hypotheses', 'basis')

    op.drop_index('uq_conflict_assessments_one_successor', table_name='conflict_assessments')
    op.drop_index('uq_conflict_assessments_current_pair', table_name='conflict_assessments')
    for name in ('pair_key_matches_sides', 'proposed_type_valid', 'origin_valid'):
        op.drop_constraint(op.f(f'ck_conflict_assessments_{name}'), 'conflict_assessments',
                           type_='check')
    for column in ('is_current', 'analysis', 'proposed_type', 'origin', 'pair_key'):
        op.drop_column('conflict_assessments', column)

    op.drop_index('ix_research_runs_workflow', table_name='research_runs')
    op.drop_constraint(op.f('ck_research_runs_workflow_valid'), 'research_runs', type_='check')
    op.drop_column('research_runs', 'workflow')
