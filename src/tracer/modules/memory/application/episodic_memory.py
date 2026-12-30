from datetime import datetime
from typing import Final, Protocol

from tracer.modules.memory.domain.episode import Episode, Recollection, recall
from tracer.shared.identifiers import TenantId

# Recall ranks the latest episodes in memory: exact, explainable and one indexed query.
MAX_EPISODES: Final = 1000


class EpisodeStore(Protocol):
    async def save(self, episode: Episode) -> None:
        """One episode per case: saving again replaces it."""
        ...

    async def latest(self, tenant_id: TenantId, limit: int) -> list[Episode]: ...


class EpisodicMemory:
    def __init__(self, store: EpisodeStore) -> None:
        self._store = store

    async def remember(self, episode: Episode) -> None:
        await self._store.save(episode)

    async def episodes(self, tenant_id: TenantId) -> list[Episode]:
        return await self._store.latest(tenant_id, MAX_EPISODES)

    async def similar(
        self,
        tenant_id: TenantId,
        *,
        kind: str,
        cause: str,
        entity_ids: frozenset[str],
        now: datetime,
        limit: int = 3,
    ) -> tuple[Recollection, ...]:
        episodes = await self.episodes(tenant_id)
        return recall(episodes, kind=kind, cause=cause, entity_ids=entity_ids, now=now, limit=limit)
