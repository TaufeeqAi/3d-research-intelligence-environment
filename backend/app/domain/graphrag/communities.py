"""Hierarchical communities by the Louvain method (``louvain-1``).

Louvain repeats two steps until nothing changes. First every node moves to the neighbouring
community that raises modularity most, until no move helps. Then each community becomes a
single node, and the step is repeated on that smaller graph. Each repetition gives a coarser
partition; together they form a hierarchy in which every community lies inside one community
of the level above.

This implementation is deterministic: nodes are visited in sorted order, ties go to the
community with the lowest label, and labels are renumbered in order of first appearance. The
same graph therefore always gives the same communities, which lets a build be reproduced and
compared. It needs no third-party package.

Reference: Blondel, Guillaume, Lambiotte and Lefebvre, "Fast unfolding of communities in large
networks", J. Stat. Mech. (2008) P10008.
"""

from collections.abc import Hashable, Mapping, Sequence
from typing import Protocol, Self

MAX_SWEEPS = 100
MAX_PASSES = 32
_EPSILON = 1e-12


class _Sortable(Hashable, Protocol):
    def __lt__(self, other: Self, /) -> bool: ...


def _one_level(
    adjacency: list[dict[int, float]], loops: list[float], resolution: float
) -> tuple[list[int], bool]:
    """Move nodes between communities until no move raises modularity.

    Returns each node's community, renumbered from zero, and whether any node moved.
    """
    count = len(adjacency)
    degree = [sum(adjacency[i].values()) + 2 * loops[i] for i in range(count)]
    total_degree = sum(degree)  # twice the total edge weight
    community = list(range(count))
    if total_degree <= 0:
        return community, False
    totals = degree[:]  # sum of the degrees in each community
    moved_any = False
    for _ in range(MAX_SWEEPS):
        moved = False
        for node in range(count):
            own = community[node]
            k = degree[node]
            towards: dict[int, float] = {}
            for neighbour, weight in adjacency[node].items():
                label = community[neighbour]
                towards[label] = towards.get(label, 0.0) + weight
            totals[own] -= k
            best = own
            best_gain = towards.get(own, 0.0) - resolution * totals[own] * k / total_degree
            for label in sorted(towards):
                if label == own:
                    continue
                gain = towards[label] - resolution * totals[label] * k / total_degree
                if gain > best_gain + _EPSILON:
                    best, best_gain = label, gain
            totals[best] += k
            if best != own:
                community[node] = best
                moved = moved_any = True
        if not moved:
            break
    return _renumber(community), moved_any


def _renumber(labels: Sequence[int]) -> list[int]:
    seen: dict[int, int] = {}
    return [seen.setdefault(label, len(seen)) for label in labels]


def _aggregate(
    adjacency: list[dict[int, float]], loops: list[float], community: Sequence[int]
) -> tuple[list[dict[int, float]], list[float]]:
    """The graph whose nodes are the communities; internal weight becomes a self-loop."""
    size = max(community) + 1
    merged: list[dict[int, float]] = [{} for _ in range(size)]
    merged_loops = [0.0] * size
    for node, neighbours in enumerate(adjacency):
        own = community[node]
        merged_loops[own] += loops[node]
        for neighbour, weight in neighbours.items():
            other = community[neighbour]
            if other == own:
                if node < neighbour:
                    merged_loops[own] += weight
            else:
                merged[own][other] = merged[own].get(other, 0.0) + weight
    return merged, merged_loops


def hierarchy[K: _Sortable](
    nodes: Sequence[K],
    weights: Mapping[tuple[K, K], float],
    *,
    resolution: float = 1.0,
    max_levels: int = 4,
) -> list[list[frozenset[K]]]:
    """Communities at each level, the broadest level first.

    ``weights`` holds each undirected edge once, as ``(a, b)``; edges to unknown nodes and
    weights that are not positive are ignored. Every level is a partition of all nodes. With
    more levels than ``max_levels``, the finest level and the broadest ``max_levels - 1`` are
    kept, so retrieval still has the most specific communities. A graph without edges has no
    levels.
    """
    ordered = sorted(set(nodes))
    position = {node: index for index, node in enumerate(ordered)}
    adjacency: list[dict[int, float]] = [{} for _ in ordered]
    for (a, b), weight in weights.items():
        if weight <= 0 or a == b or a not in position or b not in position:
            continue
        i, j = position[a], position[b]
        adjacency[i][j] = adjacency[i].get(j, 0.0) + weight
        adjacency[j][i] = adjacency[j].get(i, 0.0) + weight
    loops = [0.0] * len(ordered)
    membership = list(range(len(ordered)))
    levels: list[list[int]] = []
    for _ in range(MAX_PASSES):
        community, moved = _one_level(adjacency, loops, resolution)
        if not moved:
            break
        membership = [community[membership[node]] for node in range(len(ordered))]
        levels.append(membership)
        adjacency, loops = _aggregate(adjacency, loops, community)
    if len(levels) > max_levels:
        levels = [levels[0], *levels[len(levels) - max_levels + 1 :]]
    return [_groups(ordered, labels) for labels in reversed(levels)]


def _groups[K: _Sortable](ordered: Sequence[K], labels: Sequence[int]) -> list[frozenset[K]]:
    grouped: dict[int, list[K]] = {}
    for node, label in zip(ordered, labels, strict=True):
        grouped.setdefault(label, []).append(node)
    return [frozenset(members) for _, members in sorted(grouped.items())]


def modularity[K: Hashable](
    communities: Sequence[frozenset[K]],
    weights: Mapping[tuple[K, K], float],
    *,
    resolution: float = 1.0,
) -> float:
    """Newman's modularity of a partition of a weighted, undirected graph."""
    label = {node: index for index, members in enumerate(communities) for node in members}
    total = sum(weight for weight in weights.values() if weight > 0)
    if total <= 0:
        return 0.0
    inside = [0.0] * len(communities)
    degree = [0.0] * len(communities)
    for (a, b), weight in weights.items():
        if weight <= 0 or a not in label or b not in label:
            continue
        degree[label[a]] += weight
        degree[label[b]] += weight
        if label[a] == label[b]:
            inside[label[a]] += weight
    return sum(
        inside[c] / total - resolution * (degree[c] / (2 * total)) ** 2
        for c in range(len(communities))
    )
