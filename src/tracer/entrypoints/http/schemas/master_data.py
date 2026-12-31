"""The master-data file format, the same for the API and the command line."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from tracer.bootstrap.composition_root import Container
from tracer.modules.knowledge.application.master_data import (
    Complete,
    EntityRow,
    ImportReport,
    RelationRow,
)
from tracer.shared.identifiers import EvidenceId, TenantId

MAX_ROWS = 20_000


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class EntityIn(_Strict):
    type: str = Field(max_length=80)
    key: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=300)
    attributes: dict[str, Any] = {}
    aliases: list[str] = Field(default=[], max_length=50)


class EndIn(_Strict):
    type: str = Field(max_length=80)
    key: str = Field(min_length=1, max_length=128)


class RelationIn(_Strict):
    type: str = Field(max_length=80)
    source: EndIn = Field(alias="from")
    target: EndIn = Field(alias="to")
    attributes: dict[str, Any] = {}
    removed: bool = False


class CompleteIn(_Strict):
    """This file is everything there is of a type: what it does not mention any more is over."""

    type: str = Field(max_length=80)
    relations: list[str] = Field(default=[], max_length=20)
    everything: bool = True  # False: only for the things the file mentions


class ImportReportOut(BaseModel):
    created: int
    updated: int
    unchanged: int
    rejected: int
    ended: int = 0
    problems: list[str]


class MasterDataIn(_Strict):
    source_system: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{1,59}$")
    entities: list[EntityIn] = Field(default=[], max_length=MAX_ROWS)
    relations: list[RelationIn] = Field(default=[], max_length=MAX_ROWS)
    complete: list[CompleteIn] = Field(default=[], max_length=20)

    async def load(self, container: Container, tenant: TenantId, content: bytes) -> ImportReport:
        """Keep the file as evidence, then import it."""
        document = await container.archive.store(
            tenant,
            source_name=self.source_system,
            media_type="application/json",
            content=content,
        )
        return await container.master_data.run(
            tenant,
            source_system=self.source_system,
            entities=[
                EntityRow(
                    type_key=e.type,
                    key=e.key,
                    name=e.name,
                    attributes=e.attributes,
                    aliases=e.aliases,
                )
                for e in self.entities
            ],
            relations=[
                RelationRow(
                    type_key=r.type,
                    source=(r.source.type, r.source.key),
                    target=(r.target.type, r.target.key),
                    attributes=r.attributes,
                    removed=r.removed,
                )
                for r in self.relations
            ],
            evidence=EvidenceId(document.value),
            complete=[
                Complete(c.type, frozenset(c.relations), everything=c.everything)
                for c in self.complete
            ],
        )
