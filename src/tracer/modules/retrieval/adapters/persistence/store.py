import re
from collections.abc import Collection, Sequence
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.retrieval.adapters.persistence.models import PassageRecord
from tracer.modules.retrieval.domain.passages import Passage
from tracer.shared.identifiers import EvidenceId, TenantId

MAX_TERMS: Final = 40
_TERM: Final = re.compile(r"[^\W_]+(?:-[^\W_]+)*")


class SqlAlchemyPassageStore:
    """Each call is its own short transaction: these are reads and one idempotent write."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def save(self, tenant_id: TenantId, passages: Sequence[Passage]) -> None:
        if not passages:
            return
        async with self._sessions.begin() as session:
            await session.execute(
                insert(PassageRecord)
                .values(
                    [
                        {
                            "id": p.id,
                            "tenant_id": tenant_id.value,
                            "document_id": p.document_id.value,
                            "ordinal": p.ordinal,
                            "source_name": p.source_name,
                            "title": p.title,
                            "text": p.text,
                            "received_at": p.received_at,
                        }
                        for p in passages
                    ]
                )
                .on_conflict_do_nothing()
            )

    async def by_words(self, tenant_id: TenantId, query: str, limit: int) -> list[Passage]:
        # Any term may match (a question is not a phrase); more and rarer matches rank higher.
        terms = list(dict.fromkeys(t.lower() for t in _TERM.findall(query)))[:MAX_TERMS]
        if not terms:
            return []
        wanted = func.websearch_to_tsquery("english", " or ".join(f'"{t}"' for t in terms))
        async with self._sessions() as session:
            rows = await session.scalars(
                select(PassageRecord)
                .where(
                    PassageRecord.tenant_id == tenant_id.value,
                    PassageRecord.search.op("@@")(wanted),
                )
                .order_by(func.ts_rank_cd(PassageRecord.search, wanted, 1).desc(), PassageRecord.id)
                .limit(limit)
            )
            return [_to_domain(r) for r in rows]

    async def by_similarity(self, tenant_id: TenantId, query: str, limit: int) -> list[Passage]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(PassageRecord)
                .where(
                    PassageRecord.tenant_id == tenant_id.value,
                    PassageRecord.text.op("%>")(query),  # word similarity, trigram-indexed
                )
                .order_by(func.word_similarity(query, PassageRecord.text).desc(), PassageRecord.id)
                .limit(limit)
            )
            return [_to_domain(r) for r in rows]

    async def of_documents(
        self, tenant_id: TenantId, documents: Collection[EvidenceId], limit: int
    ) -> list[Passage]:
        if not documents:
            return []
        async with self._sessions() as session:
            rows = await session.scalars(
                select(PassageRecord)
                .where(
                    PassageRecord.tenant_id == tenant_id.value,
                    PassageRecord.document_id.in_([d.value for d in documents]),
                )
                .order_by(PassageRecord.received_at.desc(), PassageRecord.ordinal)
                .limit(limit)
            )
            return [_to_domain(r) for r in rows]


def _to_domain(row: PassageRecord) -> Passage:
    return Passage(
        id=row.id,
        document_id=EvidenceId(row.document_id),
        ordinal=row.ordinal,
        source_name=row.source_name,
        title=row.title,
        text=row.text,
        received_at=row.received_at,
    )
