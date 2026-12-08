from decimal import Decimal

import pytest

from app.domain.common.numbers import check_numbers, extract_numbers, first_number


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("an FVD of 94.1 on Kinetics-600", [Decimal("94.1"), Decimal(600)]),
        ("improves from 24.1 to 26.3", [Decimal("24.1"), Decimal("26.3")]),
        ("a loss of −0.5", [Decimal("-0.5")]),
        ("1,024 frames", [Decimal(1024)]),
        ("3.2 × 10^4 steps", [Decimal(32000)]),
        ("1e-3 learning rate", [Decimal("0.001")]),
    ],
)
def test_numbers_are_read_as_printed(text: str, values: list[Decimal]) -> None:
    assert [number.value for number in extract_numbers(text)] == values


def test_uncertainty_and_percent_are_kept() -> None:
    [number] = extract_numbers("12.3 ± 0.4")
    assert number.value == Decimal("12.3")
    assert number.uncertainty == Decimal("0.4")
    [share] = extract_numbers("a success rate of 45.2%")
    assert share.value == Decimal("45.2")
    assert share.percent


def test_the_numeric_check_needs_every_number_of_the_item_in_the_evidence() -> None:
    passed = check_numbers("WorldSim reaches an FVD of 94.1", "reaches an FVD of 94.1 on K-600")
    assert passed.applicable
    assert passed.passed

    failed = check_numbers("WorldSim reaches an FVD of 49.1", "reaches an FVD of 94.1")
    assert failed.applicable
    assert not failed.passed
    assert failed.missing


def test_the_numeric_check_does_not_apply_without_numbers() -> None:
    result = check_numbers("WorldSim is a world model", "WorldSim is a world model")
    assert not result.applicable


def test_first_number() -> None:
    assert first_number("FVD 94.1 (lower is better)") == Decimal("94.1")
    assert first_number("not reported") is None
