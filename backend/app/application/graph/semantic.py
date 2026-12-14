"""Three coordinates per paper from the vectors of its chunks (the semantic map, ADR-028).

The vectors are reduced by principal component analysis, so the three axes are the directions
in which the papers' vectors differ most. Nearness on the map is nearness of those vectors and
nothing more: with the built-in hashing embedder it means shared wording, and with any embedder
it is a projection that drops most of the variance. The view says which, and never presents
nearness as a finding.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

import numpy as np

DIMENSIONS = 3
# Relative singular value below which an axis is taken to carry no variance.
_FLAT = 1e-9


@dataclass(frozen=True, slots=True)
class SemanticPoint:
    paper_id: UUID
    x: float
    y: float
    z: float


@dataclass(frozen=True, slots=True)
class Projection:
    points: list[SemanticPoint]
    # The fraction of the variance each axis keeps.
    explained_variance: list[float]


def project(vectors: Mapping[UUID, Sequence[float]]) -> Projection:
    """Principal components of the L2-normalised vectors, each axis scaled to [-1, 1].

    Deterministic: papers are ordered by identifier, and each axis is turned so that its
    largest loading is positive. Needs at least as many papers as axes.
    """
    if len(vectors) < DIMENSIONS:
        raise ValueError(f"a projection needs at least {DIMENSIONS} papers")
    papers = sorted(vectors)
    matrix = np.asarray([list(vectors[paper]) for paper in papers], dtype=np.float64)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix = matrix / np.where(norms > 0, norms, 1.0)
    centred = matrix - matrix.mean(axis=0)
    _, singular, axes = np.linalg.svd(centred, full_matrices=False)
    components = axes[:DIMENSIONS]
    for row in range(components.shape[0]):
        if components[row, int(np.argmax(np.abs(components[row])))] < 0:
            components[row] = -components[row]
    coordinates = centred @ components.T
    # An axis along which the papers do not differ stays at zero rather than scaling noise up.
    flat = singular[: components.shape[0]] <= _FLAT * (singular[0] if singular.size else 0.0)
    coordinates[:, flat] = 0.0
    if coordinates.shape[1] < DIMENSIONS:  # fewer dimensions than axes: pad with zeros
        padding = np.zeros((coordinates.shape[0], DIMENSIONS - coordinates.shape[1]))
        coordinates = np.hstack([coordinates, padding])
    spread = np.abs(coordinates).max(axis=0)
    coordinates = coordinates / np.where(spread > 0, spread, 1.0)
    variance = singular**2
    total = float(variance.sum())
    explained = [float(value / total) if total > 0 else 0.0 for value in variance[:DIMENSIONS]]
    explained += [0.0] * (DIMENSIONS - len(explained))
    return Projection(
        points=[
            SemanticPoint(paper, float(x), float(y), float(z))
            for paper, (x, y, z) in zip(papers, coordinates.tolist(), strict=True)
        ],
        explained_variance=explained,
    )
