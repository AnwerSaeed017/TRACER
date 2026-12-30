from dataclasses import asdict
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.memory.adapters.persistence.models import EpisodeRecord
from tracer.modules.memory.domain.episode import Episode, Promise
from tracer.shared.identifiers import DisruptionCaseId, TenantId


class SqlAlchemyEpisodeStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def save(self, episode: Episode) -> None:
        values = asdict(episode) | {
            "case_id": episode.case_id.value,
            "tenant_id": episode.tenant_id.value,
            "entity_ids": sorted(episode.entity_ids),
            "actions": sorted(episode.actions),
            "promises": [
                [p.order_id, p.label, p.expected_at.isoformat()] for p in episode.promises
            ],
        }
        async with self._sessions.begin() as session:
            await session.execute(
                insert(EpisodeRecord)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=[EpisodeRecord.case_id],
                    set_={k: v for k, v in values.items() if k not in ("case_id", "tenant_id")},
                    where=EpisodeRecord.tenant_id == episode.tenant_id.value,
                )
            )

    async def latest(self, tenant_id: TenantId, limit: int) -> list[Episode]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(EpisodeRecord)
                .where(EpisodeRecord.tenant_id == tenant_id.value)
                .order_by(EpisodeRecord.happened_at.desc(), EpisodeRecord.case_id)
                .limit(limit)
            )
            return [
                Episode(
                    case_id=DisruptionCaseId(r.case_id),
                    tenant_id=TenantId(r.tenant_id),
                    kind=r.kind,
                    cause=r.cause,
                    entity_ids=frozenset(r.entity_ids),
                    actions=frozenset(r.actions),
                    strategy=r.strategy,
                    succeeded=r.succeeded,
                    predicted_cost=r.predicted_cost,
                    predicted_late_orders=r.predicted_late_orders,
                    late_orders_if_nothing=r.late_orders_if_nothing,
                    currency=r.currency,
                    summary=r.summary,
                    happened_at=r.happened_at,
                    promises=tuple(
                        Promise(order, label, datetime.fromisoformat(at))
                        for order, label, at in r.promises
                    ),
                )
                for r in rows
            ]
