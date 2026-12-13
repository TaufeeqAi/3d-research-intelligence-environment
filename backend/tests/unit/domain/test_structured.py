"""Choosing reported results for a question, comparing them, and linking statements to them."""

from decimal import Decimal
from uuid import UUID, uuid4

from app.domain.analysis.comparability import ReportedResult, StatedCondition
from app.domain.research.structured import (
    ConditionValue,
    NamedSetting,
    ResultRow,
    results_stated,
    select,
)
from app.domain.vocabulary import (
    ComparabilityLevel,
    ConditionValueSource,
    MetricDirection,
    ReviewStatus,
    ValueOrigin,
)

FVD, PSNR = uuid4(), uuid4()
STATED = ConditionValueSource.STATED


def row(
    paper: str,
    value: str,
    *,
    metric: UUID = FVD,
    name: str = "FVD",
    dataset: str = "Kinetics-600",
    resolution: str = "64x64",
    paper_id: UUID | None = None,
    subject: UUID | None = None,
    chunks: frozenset[UUID] = frozenset(),
) -> ResultRow:
    conditions = (
        ConditionValue("dataset", dataset, None, STATED),
        ConditionValue("resolution", resolution, None, STATED),
    )
    direction = (
        MetricDirection.LOWER_IS_BETTER if name == "FVD" else MetricDirection.HIGHER_IS_BETTER
    )
    return ResultRow(
        result_id=uuid4(), paper_id=paper_id or uuid4(), paper_title=paper,
        paper_version_id=uuid4(), version_label="v1", metric_id=metric, metric_name=name,
        subject_id=subject, subject_name=None, value_text=value,
        value_numeric=Decimal(value.split()[0]), unit=None, direction=direction,
        review_status=ReviewStatus.PROPOSED, conditions=conditions,
        evidence_span_ids=(uuid4(),),
        reported=ReportedResult(
            metric, name, ValueOrigin.OWN_MEASUREMENT,
            {c.key: StatedCondition(c.value_text, c.unit, c.value_source) for c in conditions},
            conditions_accepted=True,
        ),
        chunk_ids=chunks,
    )  # fmt: skip


def test_a_named_metric_selects_its_rows_best_first_compared_with_the_best() -> None:
    rows = [
        row("DreamFlow", "142.7", resolution="128x128"),
        row("WorldSim", "94.1"),
        row("PixelLeap", "120.0"),
        row("WorldSim", "31.2", metric=PSNR, name="PSNR"),
    ]

    selection = select(rows, metric_ids=[FVD])

    (comparison,) = selection.comparisons
    assert [r.paper_title for r in comparison.rows] == ["WorldSim", "PixelLeap", "DreamFlow"]
    best, pixelleap, dreamflow = comparison.rows
    assert comparison.reference_result_id == best.result_id
    assert best.comparability is None
    assert dreamflow.comparability is not None
    assert dreamflow.comparability.level is ComparabilityLevel.NOT_COMPARABLE
    assert dreamflow.comparability.differing == ("resolution",)
    assert pixelleap.comparability is not None
    assert pixelleap.comparability.level is not ComparabilityLevel.NOT_COMPARABLE
    stored = selection.as_json()
    assert stored["version"] == "structured-1"
    assert stored["comparisons"][0]["rows"][0]["reference"] is True
    assert stored["comparisons"][0]["rows"][2]["comparability"]["differing"] == ["resolution"]


def test_named_papers_and_datasets_narrow_the_rows() -> None:
    worldsim, dreamflow = uuid4(), uuid4()
    rows = [
        row("WorldSim", "94.1", paper_id=worldsim),
        row("WorldSim", "40.3", paper_id=worldsim, dataset="BAIR Robot Pushing"),
        row("DreamFlow", "142.7", paper_id=dreamflow),
        row("PixelLeap", "120.0"),
    ]

    by_papers = select(rows, metric_ids=[FVD], paper_ids={worldsim, dreamflow})
    assert {r.paper_title for r in by_papers.rows} == {"WorldSim", "DreamFlow"}

    on_bair = select(rows, settings=[NamedSetting("BAIR Robot Pushing", ("BAIR",))])
    assert [r.value_text for r in on_bair.rows] == ["40.3"]

    by_alias = select(rows, metric_ids=[FVD], settings=[NamedSetting("Kinetics 600", ("K600",))])
    assert {r.value_text for r in by_alias.rows} == {"94.1", "142.7", "120.0"}

    unknown = select(rows, metric_ids=[FVD], settings=[NamedSetting("Ego4D")])
    assert len(unknown.rows) == 4
    assert unknown.notes["settings_not_recorded"] == ["Ego4D"]


def test_a_question_that_names_no_metric_or_setting_selects_nothing() -> None:
    rows = [row("WorldSim", "94.1")]
    assert select(rows).comparisons == ()
    assert select(rows).notes["skipped"] == "no_metric_or_setting_named"
    assert select(rows, metric_ids=[PSNR]).notes["skipped"] == "named_metric_not_reported"
    assert select([], metric_ids=[FVD]).notes["skipped"] == "named_metric_not_reported"


def test_a_statement_is_linked_to_a_row_it_states_and_cites() -> None:
    table = uuid4()
    worldsim = row("WorldSim", "94.1", chunks=frozenset({table}))
    elsewhere = row("PixelLeap", "94.1", chunks=frozenset({uuid4()}))

    found = results_stated("WorldSim reaches an FVD of 94.1.", {table}, [worldsim, elsewhere])
    assert found == (worldsim.result_id,)
    assert results_stated("WorldSim reaches an FVD of 95.0.", {table}, [worldsim]) == ()
    assert results_stated("WorldSim is the best model.", {table}, [worldsim]) == ()
    assert results_stated("WorldSim reaches 94.1.", {uuid4()}, [worldsim]) == ()
