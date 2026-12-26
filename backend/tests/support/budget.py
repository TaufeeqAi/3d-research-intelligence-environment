"""A budget for tests in which the budget is not the subject."""

from app.domain.ai.budget import TokenBudget


def ample() -> TokenBudget:
    return TokenBudget(1_000_000, "the test")
