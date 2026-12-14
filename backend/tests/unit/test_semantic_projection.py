"""The semantic map: principal components of paper vectors, scaled to [-1, 1]."""

import math
import random
from uuid import UUID

import pytest

from app.application.graph.semantic import project


def _vectors(count: int, dimensions: int = 16, seed: int = 7) -> dict[UUID, list[float]]:
    generator = random.Random(seed)  # noqa: S311 - test data, not secrets
    return {
        UUID(int=n + 1): [generator.gauss(0, 1) for _ in range(dimensions)] for n in range(count)
    }


def test_every_paper_gets_three_coordinates_within_the_unit_cube() -> None:
    found = project(_vectors(12))

    assert [point.paper_id for point in found.points] == [UUID(int=n + 1) for n in range(12)]
    for axis in ("x", "y", "z"):
        values = [getattr(point, axis) for point in found.points]
        assert all(-1.0 <= value <= 1.0 for value in values)
        assert max(abs(value) for value in values) == pytest.approx(1.0)
    assert len(found.explained_variance) == 3
    assert found.explained_variance == sorted(found.explained_variance, reverse=True)
    assert 0 < sum(found.explained_variance) <= 1.0 + 1e-9


def test_the_projection_is_deterministic_and_ignores_vector_length() -> None:
    vectors = _vectors(8)
    scaled = {paper: [value * 5 for value in vector] for paper, vector in vectors.items()}
    shuffled = dict(reversed(list(vectors.items())))

    first, second, third = project(vectors), project(scaled), project(shuffled)
    for a, b, c in zip(first.points, second.points, third.points, strict=True):
        assert (a.x, a.y, a.z) == pytest.approx((b.x, b.y, b.z))
        assert (a.x, a.y, a.z) == (c.x, c.y, c.z)


def test_papers_with_the_same_wording_land_together() -> None:
    near = [1.0, 0.0, 0.0, 0.0]
    vectors = {
        UUID(int=1): near,
        UUID(int=2): [0.99, 0.01, 0.0, 0.0],
        UUID(int=3): [0.0, 1.0, 0.0, 0.0],
        UUID(int=4): [0.0, 0.0, 1.0, 0.0],
        UUID(int=5): [0.0, 0.0, 0.0, 1.0],
    }
    points = {point.paper_id: point for point in project(vectors).points}

    def distance(a: int, b: int) -> float:
        p, q = points[UUID(int=a)], points[UUID(int=b)]
        return math.dist((p.x, p.y, p.z), (q.x, q.y, q.z))

    assert distance(1, 2) < min(distance(1, 3), distance(1, 4), distance(1, 5))


def test_a_map_needs_three_papers() -> None:
    with pytest.raises(ValueError, match="at least 3 papers"):
        project(_vectors(2))
    found = project(_vectors(3, dimensions=2))  # fewer dimensions than axes
    assert all(point.z == 0.0 for point in found.points)
    # Three papers span a plane: the third axis carries nothing and is not blown up into noise.
    flat = project(_vectors(3))
    assert all(point.z == 0.0 for point in flat.points)
    assert flat.explained_variance[2] == pytest.approx(0.0, abs=1e-12)
    same = project({UUID(int=n): [1.0, 2.0, 3.0] for n in range(1, 5)})
    assert all((p.x, p.y, p.z) == (0.0, 0.0, 0.0) for p in same.points)
