"""The GraphRAG community index in PostgreSQL (ADR-013)."""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, delete, func, insert, or_, select, tuple_, update

from app.domain.graphrag.models import (
    Community,
    CommunityMember,
    GraphRagIndex,
    NodeKey,
    NodeType,
)
from app.domain.vocabulary import IndexBuildStatus
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.graphrag import (
    graphrag_communities,
    graphrag_community_members,
    graphrag_indexes,
)

_BATCH = 500
_ACTIVE = (IndexBuildStatus.REQUESTED.value, IndexBuildStatus.BUILDING.value)
# Mutable columns of a build; the rest is fixed when it is requested.
_BUILD_COLUMNS = (
    "status", "projection_version_id", "input_fingerprint", "counts", "usage", "error",
    "started_at", "finished_at", "stale_since", "versions",
)  # fmt: skip


def _index(row: Any) -> GraphRagIndex:
    return to_model(GraphRagIndex, row)


def _community(row: Any) -> Community:
    return to_model(Community, row)


def _member(row: Any) -> CommunityMember:
    return to_model(CommunityMember, row)


class PostgresGraphRagRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # ------------------------------------------------------------------------ builds
    def lock(self, workspace_id: UUID) -> None:
        self._connection.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"graphrag:{workspace_id}", 0)))
        )

    def next_version(self, workspace_id: UUID) -> int:
        latest = self._connection.execute(
            select(func.max(graphrag_indexes.c.version)).where(
                graphrag_indexes.c.workspace_id == workspace_id
            )
        ).scalar()
        return int(latest or 0) + 1

    def add_index(self, index: GraphRagIndex) -> None:
        self._connection.execute(
            insert(graphrag_indexes).values(to_values(index, graphrag_indexes))
        )

    def update_index(self, index: GraphRagIndex) -> GraphRagIndex:
        values = to_values(index, graphrag_indexes)
        row = self._connection.execute(
            update(graphrag_indexes)
            .where(graphrag_indexes.c.id == index.id)
            .values({name: values[name] for name in _BUILD_COLUMNS})
            .returning(graphrag_indexes)
        ).one()
        return _index(row)

    def get_index(self, workspace_id: UUID, index_id: UUID) -> GraphRagIndex | None:
        row = self._connection.execute(
            select(graphrag_indexes).where(
                graphrag_indexes.c.workspace_id == workspace_id, graphrag_indexes.c.id == index_id
            )
        ).first()
        return _index(row) if row else None

    def current_index(self, workspace_id: UUID) -> GraphRagIndex | None:
        row = self._connection.execute(
            select(graphrag_indexes).where(
                graphrag_indexes.c.workspace_id == workspace_id,
                graphrag_indexes.c.status == IndexBuildStatus.CURRENT.value,
            )
        ).first()
        return _index(row) if row else None

    def active_build(self, workspace_id: UUID) -> GraphRagIndex | None:
        row = self._connection.execute(
            select(graphrag_indexes).where(
                graphrag_indexes.c.workspace_id == workspace_id,
                graphrag_indexes.c.status.in_(_ACTIVE),
            )
        ).first()
        return _index(row) if row else None

    def list_indexes(self, workspace_id: UUID, limit: int) -> list[GraphRagIndex]:
        rows = self._connection.execute(
            select(graphrag_indexes)
            .where(graphrag_indexes.c.workspace_id == workspace_id)
            .order_by(graphrag_indexes.c.version.desc())
            .limit(limit)
        )
        return [_index(row) for row in rows]

    def mark_stale(self, workspace_id: UUID, since: datetime) -> int:
        return self._connection.execute(
            update(graphrag_indexes)
            .where(
                graphrag_indexes.c.workspace_id == workspace_id,
                graphrag_indexes.c.status == IndexBuildStatus.CURRENT.value,
                graphrag_indexes.c.stale_since.is_(None),
            )
            .values(stale_since=since)
        ).rowcount

    def builds_with_communities(self, workspace_id: UUID) -> list[UUID]:
        """Builds that still hold communities, newest first."""
        rows = self._connection.execute(
            select(graphrag_indexes.c.id)
            .where(
                graphrag_indexes.c.workspace_id == workspace_id,
                select(graphrag_communities.c.id)
                .where(graphrag_communities.c.index_id == graphrag_indexes.c.id)
                .exists(),
            )
            .order_by(graphrag_indexes.c.version.desc())
        )
        return [value for (value,) in rows]

    # ------------------------------------------------------------------- communities
    def add_communities(
        self, communities: Sequence[Community], members: Sequence[CommunityMember]
    ) -> None:
        # Parents are written before their children: levels are in order.
        ordered = sorted(communities, key=lambda c: (c.level, c.ordinal))
        for start in range(0, len(ordered), _BATCH):
            self._connection.execute(
                insert(graphrag_communities),
                [to_values(c, graphrag_communities) for c in ordered[start : start + _BATCH]],
            )
        for start in range(0, len(members), _BATCH):
            self._connection.execute(
                insert(graphrag_community_members),
                [to_values(m, graphrag_community_members) for m in members[start : start + _BATCH]],
            )

    def delete_communities(self, index_id: UUID) -> int:
        self._connection.execute(
            delete(graphrag_community_members).where(
                graphrag_community_members.c.index_id == index_id
            )
        )
        # Children first: a community's parent is in the same build.
        deleted = 0
        while True:
            parents = (
                select(graphrag_communities.c.parent_id)
                .where(
                    graphrag_communities.c.index_id == index_id,
                    graphrag_communities.c.parent_id.is_not(None),
                )
                .scalar_subquery()
            )
            count = self._connection.execute(
                delete(graphrag_communities).where(
                    graphrag_communities.c.index_id == index_id,
                    graphrag_communities.c.id.not_in(parents),
                )
            ).rowcount
            deleted += count
            if count == 0:
                return deleted

    def list_communities(
        self,
        index_id: UUID,
        *,
        level: int | None,
        parent_id: UUID | None,
        text: str | None,
        limit: int,
        offset: int,
    ) -> list[Community]:
        query = select(graphrag_communities).where(graphrag_communities.c.index_id == index_id)
        if level is not None:
            query = query.where(graphrag_communities.c.level == level)
        if parent_id is not None:
            query = query.where(graphrag_communities.c.parent_id == parent_id)
        if text:
            escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            query = query.where(
                or_(
                    graphrag_communities.c.title.ilike(pattern, escape="\\"),
                    graphrag_communities.c.summary.ilike(pattern, escape="\\"),
                )
            )
        rows = self._connection.execute(
            query.order_by(graphrag_communities.c.level, graphrag_communities.c.ordinal)
            .limit(limit)
            .offset(offset)
        )
        return [_community(row) for row in rows]

    def get_community(self, workspace_id: UUID, community_id: UUID) -> Community | None:
        row = self._connection.execute(
            select(graphrag_communities).where(
                graphrag_communities.c.workspace_id == workspace_id,
                graphrag_communities.c.id == community_id,
            )
        ).first()
        return _community(row) if row else None

    def communities_by_id(
        self, workspace_id: UUID, community_ids: Collection[UUID]
    ) -> dict[UUID, Community]:
        if not community_ids:
            return {}
        rows = self._connection.execute(
            select(graphrag_communities).where(
                graphrag_communities.c.workspace_id == workspace_id,
                graphrag_communities.c.id.in_(list(community_ids)),
            )
        )
        return {row.id: _community(row) for row in rows}

    def all_communities(self, index_id: UUID) -> list[Community]:
        rows = self._connection.execute(
            select(graphrag_communities)
            .where(graphrag_communities.c.index_id == index_id)
            .order_by(graphrag_communities.c.level, graphrag_communities.c.ordinal)
        )
        return [_community(row) for row in rows]

    def levels(self, index_id: UUID) -> dict[int, int]:
        rows = self._connection.execute(
            select(graphrag_communities.c.level, func.count())
            .where(graphrag_communities.c.index_id == index_id)
            .group_by(graphrag_communities.c.level)
            .order_by(graphrag_communities.c.level)
        )
        return {int(level): int(count) for level, count in rows}

    def members_of(self, community_ids: Collection[UUID]) -> dict[UUID, list[CommunityMember]]:
        if not community_ids:
            return {}
        rows = self._connection.execute(
            select(graphrag_community_members)
            .where(graphrag_community_members.c.community_id.in_(list(community_ids)))
            .order_by(
                graphrag_community_members.c.community_id,
                graphrag_community_members.c.weight.desc(),
                graphrag_community_members.c.label,
            )
        )
        grouped: dict[UUID, list[CommunityMember]] = {}
        for row in rows:
            member = _member(row)
            grouped.setdefault(member.community_id, []).append(member)
        return grouped

    def communities_holding(
        self, index_id: UUID, keys: Collection[NodeKey]
    ) -> dict[UUID, set[NodeKey]]:
        """Communities of the build that hold any of the nodes, with the nodes they hold."""
        if not keys:
            return {}
        wanted = [(key.node_type.value, key.canonical_id) for key in keys]
        rows = self._connection.execute(
            select(
                graphrag_community_members.c.community_id,
                graphrag_community_members.c.node_type,
                graphrag_community_members.c.canonical_id,
            ).where(
                graphrag_community_members.c.index_id == index_id,
                tuple_(
                    graphrag_community_members.c.node_type,
                    graphrag_community_members.c.canonical_id,
                ).in_(wanted),
            )
        )
        found: dict[UUID, set[NodeKey]] = {}
        for community_id, node_type, canonical_id in rows:
            found.setdefault(community_id, set()).add(NodeKey(NodeType(node_type), canonical_id))
        return found
