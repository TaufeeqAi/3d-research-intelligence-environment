"""The contradiction evaluation (Metric Definitions §8) over a project and gold pairs (set C4).

A run loads the project's current claims and results exactly as conflict discovery does,
runs the same detection rules, analyses every gold pair as opening an assessment would, and
scores both against the adjudicated labels. Nothing is written to the project: discovery and
assessments stay a person's actions. The result is stored as an evaluation run with the
version of the rules that produced it.

Gold sides are found by the content hash of their paper version and, within it, by metric and
value (results) or by the quoted sentence (claims). A side that cannot be found, or that names
more than one item, is reported and its pair counts as missed.
"""

from collections.abc import Sequence
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.analysis.sides import claim_sides, project_scope, result_sides
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.analysis.conflicts import CONFLICT_RULES_VERSION
from app.domain.common.errors import InvalidInputError
from app.domain.common.ids import new_id
from app.domain.evaluation.conflict_metrics import Names, report, score_pairs
from app.domain.evaluation.conflict_pairs import GoldConflictPair
from app.domain.evaluation.retrieval_metrics import RESAMPLES
from app.domain.extraction.verification import name_key
from app.domain.graph.models import final_entity
from app.domain.retrieval.records import EvaluationRun
from app.domain.vocabulary import RunStatus

SUITE = "conflict-detection"


def entity_names(uow: UnitOfWork, workspace_id: UUID) -> Names:
    """Every active entity's names, gathered under the entity it was merged into."""
    merged = uow.graph.merged_entities(workspace_id)
    keys: dict[UUID, set[str]] = {}
    for entity, aliases in uow.graph.entity_names(workspace_id):
        found = keys.setdefault(final_entity(entity.id, merged), set())
        found.update(name_key(name) for name in (entity.canonical_name, *aliases) if name)
    return Names({entity_id: frozenset(names) for entity_id, names in keys.items()})


class ConflictEvaluation:
    def __init__(
        self, uow: UnitOfWorkFactory, *, clock: Clock = utc_now, resamples: int = RESAMPLES
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._resamples = resamples

    def run(
        self,
        tenant_id: UUID,
        workspace_id: UUID,
        project_id: UUID,
        pairs: Sequence[GoldConflictPair],
        *,
        benchmark: str,
        split: str | None = None,
        created_by: UUID | None = None,
    ) -> EvaluationRun:
        chosen = [
            pair
            for pair in pairs
            if pair.split != "retired" and (split is None or pair.split == split)
        ]
        identifiers = [pair.pair_id for pair in chosen]
        if len(set(identifiers)) != len(identifiers):
            raise InvalidInputError("pair identifiers must be unique within a run")
        if not chosen:
            raise InvalidInputError("no gold pair to score")

        started = self._clock()
        with self._uow.begin(tenant_id) as uow:
            scope = project_scope(uow, workspace_id, project_id)
            results = result_sides(uow, workspace_id, scope)
            claims = claim_sides(uow, workspace_id, project_id, scope)
            names = entity_names(uow, workspace_id)
        versions = {version.content_hash: version.id for version in scope.versions.values()}
        scoring = score_pairs(chosen, versions, results, claims, names)
        outputs = report(scoring, resamples=self._resamples)
        outputs["papers"] = len(scope.papers)
        now = self._clock()
        run = EvaluationRun(
            id=new_id(),
            tenant_id=tenant_id,
            suite=SUITE,
            status=RunStatus.SUCCEEDED,
            configuration={
                "detection": "conflict rules over the project's current claims and results",
                "assessment": "the analysis an assessment opened on the pair would propose",
                "bootstrap_resamples": self._resamples,
            },
            inputs={
                "benchmark": benchmark,
                "benchmark_versions": sorted({pair.benchmark_version for pair in chosen}),
                "split": split,
                "workspace_id": str(workspace_id),
                "project_id": str(project_id),
                "pair_ids": identifiers,
            },
            outputs=outputs,
            versions={"conflict_rules": CONFLICT_RULES_VERSION},
            error=None,
            started_at=started,
            finished_at=now,
            created_at=now,
            created_by=created_by,
        )
        with self._uow.begin(tenant_id) as uow:
            uow.retrieval.add_evaluation_run(run)
        return run
