"""Graph identity tables: canonical nodes, their external identifiers, aliases and merge history.

Every link table references its node through ``(tenant_id, node_id)``, a composite foreign key
to ``graph_nodes (tenant_id, id)``: the database itself refuses an identifier, alias or merge
that would connect two tenants.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from tracer.platform.database.base import Base


class GraphNodeRecord(Base):
    __tablename__ = "graph_nodes"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    type_key: Mapped[str] = mapped_column(String(80))
    display_name: Mapped[str] = mapped_column(String(300))
    properties: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The tenant ontology snapshot (leaf package) that validated the current properties.
    validated_under: Mapped[UUID] = mapped_column(ForeignKey("ontology_packages.id"))
    status: Mapped[str] = mapped_column(String(16))
    merged_into: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),  # target of the composite tenant-safe foreign keys
        ForeignKeyConstraint(
            ["tenant_id", "merged_into"], ["graph_nodes.tenant_id", "graph_nodes.id"]
        ),
        CheckConstraint("status IN ('active', 'merged')", name="status_valid"),
        CheckConstraint(
            "(status = 'merged') = (merged_into IS NOT NULL)", name="merged_has_survivor"
        ),
        CheckConstraint("merged_into IS DISTINCT FROM id", name="not_merged_into_itself"),
        CheckConstraint("version >= 0", name="version_non_negative"),
        Index("ix_graph_nodes_tenant_type", "tenant_id", "type_key"),
        Index("ix_graph_nodes_merged_into", "merged_into"),
        Index("ix_graph_nodes_validated_under", "validated_under"),
    )


class GraphNodeIdentifierRecord(Base):
    """The primary key *is* the identity rule: one node per (tenant, system, type, key)."""

    __tablename__ = "graph_node_identifiers"

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    source_system: Mapped[str] = mapped_column(String(60), primary_key=True)
    type_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    external_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    node_id: Mapped[UUID]
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "node_id"], ["graph_nodes.tenant_id", "graph_nodes.id"]),
        Index("ix_graph_node_identifiers_node", "node_id"),
    )


class GraphNodeAliasRecord(Base):
    """Not unique across nodes: two suppliers may share a name. Indexed for candidate lookup."""

    __tablename__ = "graph_node_aliases"

    node_id: Mapped[UUID] = mapped_column(primary_key=True)
    alias: Mapped[str] = mapped_column(String(300), primary_key=True)
    tenant_id: Mapped[UUID]
    normalized: Mapped[str] = mapped_column(String(300))
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "node_id"], ["graph_nodes.tenant_id", "graph_nodes.id"]),
        Index("ix_graph_node_aliases_lookup", "tenant_id", "normalized"),
    )


class GraphNodeMergeRecord(Base):
    """Merge history: kept forever, reversals stamped on the same row."""

    __tablename__ = "graph_node_merges"

    node_id: Mapped[UUID] = mapped_column(primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[UUID]
    survivor_id: Mapped[UUID]
    merged_by: Mapped[UUID]
    reason: Mapped[str] = mapped_column(Text)
    evidence_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PG_UUID(as_uuid=True)))
    merged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reversed_by: Mapped[UUID | None]
    reversal_reason: Mapped[str | None] = mapped_column(Text)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "node_id"], ["graph_nodes.tenant_id", "graph_nodes.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "survivor_id"], ["graph_nodes.tenant_id", "graph_nodes.id"]
        ),
        CheckConstraint("sequence >= 1", name="sequence_positive"),
        CheckConstraint("survivor_id <> node_id", name="not_into_itself"),
        CheckConstraint(
            "(reversed_at IS NULL) = (reversed_by IS NULL) "
            "AND (reversed_at IS NULL) = (reversal_reason IS NULL)",
            name="reversal_complete",
        ),
        Index("ix_graph_node_merges_survivor", "survivor_id"),
    )
