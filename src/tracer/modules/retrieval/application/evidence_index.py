"""Index documents as passages, and find the ones that matter for a question.

Three independent rankings, fused by rank:
    words        PostgreSQL full-text search (any of the terms, more matches first)
    similarity   trigram word similarity: codes, misspellings, other inflections
    graph        documents that evidence facts near the disruption, nearest first
Embeddings are left out until a measured benchmark shows these three miss something.
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from tracer.modules.retrieval.domain.passages import Passage, fuse, passage_id, split
from tracer.shared.identifiers import EvidenceId, TenantId

LANE_DEPTH: Final = 40


class DocumentLike(Protocol):
    @property
    def source_name(self) -> str: ...
    @property
    def title(self) -> str: ...
    @property
    def text(self) -> str: ...
    @property
    def received_at(self) -> datetime: ...


class ReadDocument(Protocol):
    async def __call__(
        self, tenant_id: TenantId, document_id: EvidenceId
    ) -> DocumentLike | None: ...


class PassageStore(Protocol):
    async def save(self, tenant_id: TenantId, passages: Sequence[Passage]) -> None:
        """Idempotent: a passage that is already stored is left as it is."""
        ...

    async def by_words(self, tenant_id: TenantId, query: str, limit: int) -> list[Passage]: ...

    async def by_similarity(self, tenant_id: TenantId, query: str, limit: int) -> list[Passage]: ...

    async def of_documents(
        self, tenant_id: TenantId, documents: Collection[EvidenceId], limit: int
    ) -> list[Passage]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class Question:
    text: str
    # Documents already connected to the question through the graph -> distance in edges.
    # Distance 0 is the case's own evidence: always returned, before anything else.
    near: Mapping[EvidenceId, int]


class EvidenceIndex:
    def __init__(self, store: Callable[[], PassageStore], read_document: ReadDocument) -> None:
        self._store = store
        self._read_document = read_document

    async def index(self, tenant_id: TenantId, document_id: EvidenceId) -> int:
        document = await self._read_document(tenant_id, document_id)
        if document is None:
            return 0
        passages = [
            Passage(
                id=passage_id(document_id, i),
                document_id=document_id,
                ordinal=i,
                source_name=document.source_name,
                title=document.title,
                text=piece,
                received_at=document.received_at,
            )
            for i, piece in enumerate(split(f"{document.title}\n{document.text}"))
        ]
        await self._store().save(tenant_id, passages)
        return len(passages)

    async def search(
        self, tenant_id: TenantId, question: Question, *, limit: int
    ) -> tuple[Passage, ...]:
        store = self._store()
        connected = await store.of_documents(tenant_id, question.near.keys(), LANE_DEPTH)
        connected.sort(key=lambda p: (question.near[p.document_id], p.ordinal))
        own = [p for p in connected if question.near[p.document_id] == 0]
        found = {p.id: p for p in connected}
        rankings = [[p.id for p in connected]]
        for lane in (store.by_words, store.by_similarity):
            hits = await lane(tenant_id, question.text, LANE_DEPTH)
            found |= {p.id: p for p in hits}
            rankings.append([p.id for p in hits])
        ordered = dict.fromkeys([*(p.id for p in own), *fuse(rankings)])
        return tuple(found[i] for i in ordered)[:limit]
