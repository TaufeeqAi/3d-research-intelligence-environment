"""Numeric comparison of reported values (Evidence and Citation Policy §6.2).

A number is compared as printed: ``0.90`` equals ``0.9``, but ``90.1`` never equals ``90.12``,
and nothing is rounded to make values match. Percentages are not converted, and ``a ± b`` is a
value with an uncertainty, both of which must match.
"""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

# Marks used for best results and footnotes; removed before comparison (rule 7).
_DECORATION = re.compile(r"[*†‡§¶#]")
_MINUS = str.maketrans({"−": "-", "–": "-", "—": "-", "‐": "-"})
_NUMBER = re.compile(
    r"""
    (?<![\w.])                                    # not inside a word or another number
    (?P<sign>[-+])?
    (?P<mantissa>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)
    (?:
        \s*(?:[eE](?P<exp1>[-+]?\d+)              # 1.2e-3
        |\s*[x×]\s*10\s*\^?\s*(?P<exp2>[-+]?\d+)) # 1.2 × 10^-3
    )?
    (?P<percent>\s*%)?
    (?:\s*(?:±|\+/-|\+-)\s*(?P<pm>\d+(?:\.\d+)?|\.\d+)(?P<pm_percent>\s*%)?)?
    """,
    re.VERBOSE,
)


# "1e9999999" is not a measurement, and a decimal cannot hold it. It is not read as a number, so
# a statement that repeats it is not confirmed by it.
_MAX_EXPONENT_DIGITS = 4


@dataclass(frozen=True, slots=True)
class ReportedNumber:
    value: Decimal
    uncertainty: Decimal | None
    percent: bool
    raw: str

    def matches(self, other: ReportedNumber) -> bool:
        if self.value != other.value or self.percent != other.percent:
            return False
        # An uncertainty stated in the item must be stated, and equal, in the evidence.
        return self.uncertainty is None or self.uncertainty == other.uncertainty


def _decimal(text: str) -> Decimal | None:
    try:
        return Decimal(text)
    except InvalidOperation:  # pragma: no cover - the pattern only admits valid numbers
        return None


def extract_numbers(text: str, *, thousands_separators: bool = True) -> list[ReportedNumber]:
    """Every number in ``text`` with its sign, exponent, percent sign and ``±`` part.

    ``thousands_separators`` is False when the document uses ``,`` as its decimal separator;
    then ``1,024`` is not read as one thousand and twenty-four (rule 1).
    """
    cleaned = _DECORATION.sub("", unicodedata.normalize("NFKC", text).translate(_MINUS))
    numbers: list[ReportedNumber] = []
    for match in _NUMBER.finditer(cleaned):
        mantissa = match["mantissa"]
        if "," in mantissa:
            if not thousands_separators:
                continue
            mantissa = mantissa.replace(",", "")
        value = _decimal(mantissa)
        if value is None:  # pragma: no cover
            continue
        exponent = match["exp1"] or match["exp2"]
        if exponent is not None:
            if len(exponent) > _MAX_EXPONENT_DIGITS:
                continue
            value = value.scaleb(int(exponent))
        if match["sign"] == "-":
            value = -value
        uncertainty = _decimal(match["pm"]) if match["pm"] else None
        numbers.append(
            ReportedNumber(
                # normalize() makes 0.90 and 0.9 equal without rounding anything away.
                value=value.normalize(),
                uncertainty=uncertainty.normalize() if uncertainty is not None else None,
                percent=bool(match["percent"]),
                raw=match.group(0).strip(),
            )
        )
    return numbers


@dataclass(frozen=True, slots=True)
class NumericCheck:
    """Outcome of verification layer V2 for one item against one piece of evidence."""

    applicable: bool
    passed: bool
    missing: tuple[str, ...] = ()

    def as_json(self) -> dict[str, object]:
        return {
            "outcome": "not_applicable"
            if not self.applicable
            else ("passed" if self.passed else "failed"),
            "missing": list(self.missing),
        }


def check_numbers(item_text: str, evidence_text: str) -> NumericCheck:
    """Every number stated in the item must appear in the evidence (layer V2)."""
    stated = extract_numbers(item_text)
    if not stated:
        return NumericCheck(applicable=False, passed=True)
    available = extract_numbers(evidence_text)
    missing = tuple(
        number.raw
        for number in stated
        if not any(number.matches(candidate) for candidate in available)
    )
    return NumericCheck(applicable=True, passed=not missing, missing=missing)


def first_number(text: str) -> Decimal | None:
    numbers = extract_numbers(text)
    return numbers[0].value if numbers else None
