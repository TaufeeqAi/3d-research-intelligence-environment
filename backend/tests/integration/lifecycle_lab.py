"""A tenant with something in every place research data can be: used by the tests of export,
deletion and retention (ADR-031).

Two projects share the papers of a workspace. Everything is made through the API and the worker,
as in production; what no feature writes yet is added by :func:`fill_unused_tables`, so that a
deletion is tested against a row in every tenant-owned table.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, text

from app.core.config import Settings
from app.infrastructure.postgres.lifecycle_catalog import CATALOG
from app.main import create_app
from tests.integration.conftest import Lab, TestDatabaseSettings, _lab
from tests.integration.test_retrieval import Shelf, run_worker, stock
from tests.support.limits import OUT_OF_THE_WAY
from tests.support.pdf import sample_paper, second_paper

# With the lab's own name they occur nowhere else, so a search of the whole database for them
# finds leftovers.
SECRET_IDEA = "Zanzibar-quantized rollouts"
OTHER_IDEA = "Honolulu-pruned decoders"
# The label of a stored provider key: no export may contain it.
SEALED_LABEL = "Key of the Reykjavik account"


def lifecycle_client(
    test_database: TestDatabaseSettings, object_root: Path, **changes: Any
) -> Iterator[TestClient]:
    """The API with settings of its own; by default a deletion may run at once."""
    assert test_database.app_database_url is not None
    values: dict[str, Any] = {
        "database_url": test_database.app_database_url,
        "storage_backend": "filesystem",
        "storage_path": str(object_root),
        "vector_backend": "memory",
        "deletion_grace_days": 0,
        "deletion_settle_seconds": 0,
        **OUT_OF_THE_WAY,
        **changes,
    }
    settings = Settings(_env_file=None, environment="test", log_level="CRITICAL", **values)
    with TestClient(create_app(settings)) as client:
        yield client


def work(client: TestClient, worker_id: str = "lifecycle-worker") -> int:
    """Let a worker do all lifecycle work that is due; how many pieces there were."""
    worker = client.app.state.lifecycle_worker  # type: ignore[attr-defined]
    done = 0
    while worker.run_one(worker_id):
        done += 1
        assert done < 200, "the lifecycle worker does not come to an end"
    return done


@dataclass(frozen=True)
class FullLab:
    shelf: Shelf
    other_project: str

    @property
    def lab(self) -> Lab:
        return self.shelf.lab

    @property
    def project(self) -> str:
        return self.shelf.project_id

    @property
    def idea(self) -> str:
        """Words that only the records of the project contain, in the whole database."""
        return f"{SECRET_IDEA} {self.lab.slug}"

    @property
    def other_idea(self) -> str:
        return f"{OTHER_IDEA} {self.lab.slug}"


def _project_work(lab: Lab, project: str, idea: str, span_id: str) -> None:
    """Records only this project owns: claims, a reviewed hypothesis, a conflict, answers."""
    base = f"{lab.base}/projects/{project}"
    claims = [
        lab.researcher.post(
            f"{lab.base}/claims",
            {
                "claim_type": "empirical_finding",
                "epistemic_status": "human_asserted",
                "project_id": project,
                "proposition": f"{idea} {what} FVD on Kinetics-600.",
                "evidence": [{"evidence_span_id": span_id}],
            },
        )
        for what in ("improve", "do not improve")
    ]
    lab.reviewer.post(
        f"{lab.base}/claims/{claims[0]['id']}/evidence/{claims[0]['evidence'][0]['id']}/decision",
        {"confirmed": True},
        200,
    )
    lab.reviewer.post(
        f"{lab.base}/claims/{claims[0]['id']}/reviews", {"to_status": "human_verified"}, 200
    )
    conflict = lab.researcher.post(
        f"{base}/conflicts",
        {
            "side_a": {"type": "claim", "id": claims[0]["id"]},
            "side_b": {"type": "claim", "id": claims[1]["id"]},
        },
    )
    lab.reviewer.post(f"{base}/conflicts/{conflict['id']}/start-review", {}, 200)
    lab.reviewer.post(
        f"{base}/conflicts/{conflict['id']}/assess",
        {"conflict_type": "conditional", "decision": f"{idea} differ in setting.",
         "rationale": "Read both."},
        200,
    )  # fmt: skip
    lab.researcher.post(f"{base}/conflicts/{conflict['id']}/revise", {})

    result = lab.viewer.get(f"{base}/results")["items"][0]
    created = lab.researcher.post(
        f"{base}/hypotheses",
        {"statement": f"{idea} reach an FVD below 50 on Kinetics-600.",
         "null_hypothesis": f"{idea} reach 50 or more.",
         "predicted_observation": "An FVD below 50."},
    )  # fmt: skip
    one = f"{base}/hypotheses/{created['id']}"
    lab.researcher.post(f"{one}/propose", {}, 200)
    for target in ({"claim_id": claims[0]["id"]}, {"result_id": result["id"]}):
        lab.researcher.post(f"{one}/evidence", {"evidence_role": "support", **target}, 200)
    lab.researcher.post(
        f"{one}/criteria",
        {"observable_outcome": "FVD on Kinetics-600", "decision_rule": "Rejected at 50 or more."},
        200,
    )
    lab.researcher.post(
        f"{one}/proposals",
        {
            "design_summary": f"Evaluate {idea}.",
            "planned_conditions": [{"key": "dataset", "value_text": "Kinetics-600"}],
            "baselines": [
                {"entity_id": result["metric"]["id"], "reported_result_id": result["id"]}
            ],
        },
        200,
    )
    lab.researcher.post(f"{one}/counterevidence-search", {}, 200)
    lab.researcher.post(f"{one}/submit", {}, 200)
    accepted = lab.reviewer.post(f"{one}/review", {"decision": "approved"}, 200)
    assert accepted["status"] == "accepted"

    lab.viewer.post(f"{base}/search", {"query": f"FVD of {idea}"}, 200)
    lab.researcher.post(f"{base}/research-runs", {"question": "What FVD does WorldSim reach?"})
    lab.viewer.post(f"{base}/gap-analyses", {})


def full_lab(
    client: TestClient,
    owner_engine: Engine,
    app_engine: Engine,
    object_root: Path,
    name: str = "lifecycle",
) -> FullLab:
    lab = _lab(client, owner_engine, name)

    def drain() -> None:
        run_worker(client, app_engine, object_root)

    shelf = stock(
        lab, {"worldsim": sample_paper(), "dreamflow": second_paper()},
        ["worldsim", "dreamflow"], drain,
    )  # fmt: skip
    other = lab.researcher.post(f"{lab.base}/projects", {"name": "Other models"})
    lab.researcher.put(
        f"{lab.base}/projects/{other['id']}/papers/{shelf.uploads['worldsim']['paper_id']}"
    )
    with owner_engine.connect() as connection:
        span = connection.execute(
            text(
                "SELECT id FROM source_spans WHERE paper_version_id = :version "
                "AND span_kind = 'text' ORDER BY id LIMIT 1"
            ),
            {"version": shelf.version_id("worldsim")},
        ).scalar_one()
    made = FullLab(shelf, str(other["id"]))
    _project_work(lab, made.project, made.idea, str(span))
    _project_work(lab, made.other_project, made.other_idea, str(span))
    lab.admin.post(f"{lab.base}/graphrag/builds", {}, 202)
    drain()
    with owner_engine.begin() as connection:
        fill_unused_tables(connection, made)
    empty = {table for table, count in rows_of(owner_engine, lab.tenant_id).items() if not count}
    # A table nothing writes to would be deleted without a test: add a row for it below.
    assert empty <= {"deletion_requests", "data_exports"}, empty
    return made


def rows_of(engine: Engine, tenant_id: UUID, column: str = "tenant_id") -> dict[str, int]:
    """Rows of a tenant (or of a workspace, by another column) in every table of the
    catalogue that has the column."""
    counts: dict[str, int] = {}
    with engine.connect() as connection:
        with_column = connection.execute(
            text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = :column"
            ),
            {"column": column},
        ).scalars()
        for table in sorted(set(with_column) & set(CATALOG)):
            counts[table] = connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE {column} = :id"),  # noqa: S608
                {"id": tenant_id},
            ).scalar_one()
    return counts


def owned_records(engine: Engine, project: str) -> list[str]:
    """Identifiers of the records of a project that others name without a foreign key."""
    tables = ("claims", "conflict_assessments", "hypotheses", "experiment_proposals")
    with engine.connect() as connection:
        found = [
            str(identifier)
            for table in tables
            for identifier in connection.execute(
                text(f"SELECT id FROM {table} WHERE project_id = :project"),  # noqa: S608
                {"project": project},
            ).scalars()
        ]
    assert len(found) > len(tables)
    return found


def tables_mentioning(engine: Engine, *needles: str) -> dict[str, int]:
    """Every table of the database, tenant-owned or not, with a row that contains one of these
    texts anywhere."""
    found: dict[str, int] = {}
    with engine.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
            )
        ).scalars()
        for table in sorted(tables):
            count = connection.execute(
                text(
                    f"SELECT count(*) FROM {table} t WHERE EXISTS ("  # noqa: S608
                    "SELECT 1 FROM unnest(CAST(:needles AS text[])) AS needle "
                    "WHERE position(lower(needle) IN lower(t::text)) > 0)"
                ),
                {"needles": list(needles)},
            ).scalar_one()
            if count:
                found[table] = count
    return found


def fill_unused_tables(connection: Connection, made: FullLab) -> None:
    """One row in every table that no feature writes to yet."""
    lab = made.lab
    known: dict[str, Any] = {"tenant_id": lab.tenant_id, "workspace_id": lab.workspace_id}

    def first(table: str, condition: str = "true") -> Any:
        return connection.execute(
            text(
                f"SELECT id FROM {table} WHERE tenant_id = :tenant_id "  # noqa: S608
                f"AND {condition} ORDER BY id LIMIT 1"
            ),
            known,
        ).scalar_one()

    def add(table: str, *, scoped: bool = True, **values: Any) -> Any:
        row = {"tenant_id": lab.tenant_id, **values}
        if scoped:
            row["workspace_id"] = lab.workspace_id
        names = ", ".join(row)
        marks = ", ".join(f":{name}" for name in row)
        return connection.execute(
            text(f"INSERT INTO {table} ({names}) VALUES ({marks}) RETURNING id"),  # noqa: S608
            row,
        ).scalar_one()

    paper, span = first("papers"), first("source_spans")
    entities = [first("entities"), first("entities", f"id <> '{first('entities')}'")]
    author = add("paper_authors", paper_id=paper, ordinal=1, name_text="A. Researcher")
    add("paper_institutions", paper_id=paper, paper_author_id=author, name_text="An Institute")
    add("paper_identifiers", paper_id=paper, scheme="other", value=f"other:{uuid4()}")
    add("entity_identifiers", entity_id=entities[0], scheme="other", value=f"other:{uuid4()}")
    add("entity_merge_events", source_entity_id=entities[0], target_entity_id=entities[1],
        reason="Two names of one thing.")  # fmt: skip
    dataset, metric = (first("entities", f"entity_type = '{t}'") for t in ("dataset", "metric"))
    add("dataset_versions", dataset_entity_id=dataset, version_label="v1")
    add("evaluation_protocols", metric_entity_id=metric, name="Standard")
    add("document_figures", parse_run_id=first("parse_runs"))
    add("paper_citation_mentions", citation_id=first("paper_citations"), evidence_span_id=span)
    add("result_uncertainties", result_id=first("results"), kind="not_reported")
    add("experiment_evidence", experiment_id=first("experiments"), evidence_span_id=span,
        evidence_role="context")  # fmt: skip
    relationship = first("relationships")
    viewer = first("users", f"external_subject = '{lab.slug}-viewer'")
    projects = ((made.project, made.idea), (made.other_project, made.other_idea))
    version = made.shelf.version_id("worldsim")
    for project, idea in projects:
        # The API gives a claim about a paper to the library, but the database would take one
        # that a project owns; both projects have this paper.
        add("claims", project_id=project, paper_version_id=version, origin="human_created",
            claim_type="empirical_finding", epistemic_status="measured",
            proposition=f"The paper measures {idea}.")  # fmt: skip
        claim = first("claims", f"project_id = '{project}'")
        add("claim_relationships", claim_id=claim, relationship_id=relationship)
        # A review that says what it is about, but not the project.
        add("human_reviews", object_type="claim", object_id=claim, reviewer_id=viewer,
            decision="approved")  # fmt: skip
        add("evidence_annotations", evidence_span_id=span, project_id=project, note=idea)
        add("project_members", project_id=project, user_id=viewer, role="viewer")
        add("access_policies", project_id=project, subject_user_id=viewer,
            permission="read")  # fmt: skip
        add("evaluation_runs", scoped=False, suite="retrieval",
            inputs=json.dumps({"project_id": project, "query": idea}))  # fmt: skip
    add("evidence_annotations", evidence_span_id=span, note="A note of the workspace.")
    add("evaluation_runs", scoped=False, suite="retrieval",
        inputs=json.dumps({"workspace_id": str(lab.workspace_id)}))  # fmt: skip
    credential = add("provider_credentials", scoped=False, organization_id=lab.organization_id,
                     provider="ollama", label=SEALED_LABEL)  # fmt: skip
    add("task_model_assignments", organization_id=lab.organization_id, task="answer_drafting",
        kind="model", credential_id=credential, model="some-model")  # fmt: skip
    owner = connection.execute(
        text("SELECT user_id FROM memberships WHERE tenant_id = :tenant ORDER BY id LIMIT 1"),
        {"tenant": lab.tenant_id},
    ).scalar_one()
    add("api_tokens", user_id=owner, organization_id=lab.organization_id, name="nightly import",
        lookup_id=uuid4().hex[:16], secret_hash="a" * 64, scopes=["read"],
        secret_created_at=datetime.now(UTC), expires_at=datetime.now(UTC) + timedelta(days=1),
    )  # fmt: skip
    add("api_token_settings", scoped=False, organization_id=lab.organization_id,
        tokens_enabled=True)  # fmt: skip
