"""What one piece of work may spend on models (SEC-PR-4).

A paper, an answer, a search for counter-evidence and a build of the theme reports each get one
budget, and every model call they make draws on it. The call is refused before it is made when
the rest of the budget cannot cover it at its longest, so a document that makes a model write
without end, or that is split into more and more questions, ends as ``budget_exceeded`` with the
numbers in the message instead of as a bill.
"""

from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass

# Rough characters per token for English scientific text.
CHARACTERS_PER_TOKEN = 3.5


class TokenBudget:
    """Tokens of input and output, over all calls of one piece of work."""

    def __init__(self, limit: int, purpose: str, *, spent: int = 0) -> None:
        """``purpose`` starts the message of a refusal, such as "the extraction"."""
        self._limit = limit
        self._purpose = purpose
        self._spent = spent

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def spent(self) -> int:
        return self._spent

    def reserve(self, characters: int, max_output_tokens: int) -> int:
        """Refuse a call that the rest of the budget cannot cover. Returns its estimate."""
        estimate = int(characters / CHARACTERS_PER_TOKEN) + max_output_tokens
        if self._spent + estimate > self._limit:
            already = f"has used {self._spent} tokens and " if self._spent else ""
            raise IngestionFailure(
                FailureClass.BUDGET_EXCEEDED,
                f"{self._purpose} {already}would need about {estimate} tokens for the next step; "
                f"the budget is {self._limit}",
            )
        return estimate

    def spend(self, tokens: int) -> None:
        self._spent += max(tokens, 0)

    def check(self) -> None:
        """Refuse to go on when a call cost more than was reserved for it."""
        if self._spent > self._limit:
            raise IngestionFailure(
                FailureClass.BUDGET_EXCEEDED,
                f"{self._purpose} used {self._spent} tokens; the budget is {self._limit}",
            )
