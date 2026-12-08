import pytest

from app.domain.common.errors import InvalidInputError
from app.domain.library.identifiers import normalize_identifier
from app.domain.vocabulary import PaperIdentifierScheme as Scheme


@pytest.mark.parametrize(
    "raw",
    [
        "10.1234/Example.5678",
        "https://doi.org/10.1234/example.5678",
        "DOI:10.1234/EXAMPLE.5678",
        "  http://dx.doi.org/10.1234/example.5678 ",
    ],
)
def test_every_spelling_of_a_doi_is_the_same_identifier(raw: str) -> None:
    assert normalize_identifier(Scheme.DOI, raw).value == "10.1234/example.5678"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2301.04104", "2301.04104"),
        ("arXiv:2301.04104v3", "2301.04104"),
        ("https://arxiv.org/abs/2301.04104v1", "2301.04104"),
        ("https://arxiv.org/pdf/2301.04104v2.pdf", "2301.04104"),
        ("cs.LG/0701001v2", "cs.lg/0701001"),
    ],
)
def test_arxiv_identifiers_name_the_paper_not_a_version(raw: str, expected: str) -> None:
    assert normalize_identifier(Scheme.ARXIV_ID, raw).value == expected


@pytest.mark.parametrize(
    ("scheme", "raw"),
    [(Scheme.DOI, "not-a-doi"), (Scheme.ARXIV_ID, "12345"), (Scheme.OPENALEX_ID, "   ")],
)
def test_malformed_identifiers_are_rejected(scheme: Scheme, raw: str) -> None:
    with pytest.raises(InvalidInputError):
        normalize_identifier(scheme, raw)
