"""Graph tables: canonical nodes with their identifiers, aliases and merges, and the
bi-temporal assertions (edges) between them with their evidence.

Every link table references its node through ``(tenant_id, node_id)``, a composite foreign key
to ``graph_nodes (tenant_id, id)``: the database itself refuses an identifier, alias or merge
that would connect two tenants.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, ExcludeConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from tracer.modules.knowledge.domain.assertions import AssertionStatus, Stance
from tracer.platform.database.base import Base

_STATUSES = ", ".join(repr(s.value) for s in AssertionStatus)
_STANCES = ", ".join(repr(s.value) for s in Stance)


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
        Index("ix_graph_node_identifiers_key", "tenant_id", "external_key"),  # in any system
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
        # Fuzzy candidates ("Acme Componnents"): similarity needs a trigram index.
        Index(
            "ix_graph_node_aliases_trgm",
            "normalized",
            postgresql_using="gin",
            postgresql_ops={"normalized": "gin_trgm_ops"},
        ),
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


class GraphEdgeRecord(Base):
    """One version of one assertion. Only ``recorded_to`` is ever updated, once: from NULL."""

    __tablename__ = "graph_edges"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    relation_key: Mapped[str] = mapped_column(String(80))
    source_node_id: Mapped[UUID]
    target_node_id: Mapped[UUID]
    properties: Mapped[dict[str, Any]] = mapped_column(JSONB)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recorded_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    validated_under: Mapped[UUID] = mapped_column(ForeignKey("ontology_packages.id"))
    supersedes: Mapped[UUID | None] = mapped_column(ForeignKey("graph_edges.id"))
    reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "source_node_id"], ["graph_nodes.tenant_id", "graph_nodes.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "target_node_id"], ["graph_nodes.tenant_id", "graph_nodes.id"]
        ),
        CheckConstraint(f"status IN ({_STATUSES})", name="status_valid"),
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_to > valid_from", name="valid_order"
        ),
        CheckConstraint(
            "recorded_to IS NULL OR recorded_to >= recorded_from", name="recorded_order"
        ),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        # At most one current belief about a fact at any moment of valid time, whatever the
        # application does: two concurrent writers cannot both win.
        ExcludeConstraint(
            ("tenant_id", "="),
            ("source_node_id", "="),
            ("relation_key", "="),
            ("target_node_id", "="),
            (func.tstzrange(text("valid_from"), text("valid_to")), "&&"),
            name="ex_graph_edges_one_current_belief",
            using="gist",
            where=text("recorded_to IS NULL AND status <> 'retracted'"),
        ),
        # Traversal in both directions over what is believed now.
        Index(
            "ix_graph_edges_out",
            "tenant_id",
            "source_node_id",
            "relation_key",
            postgresql_where="recorded_to IS NULL",
        ),
        Index(
            "ix_graph_edges_in",
            "tenant_id",
            "target_node_id",
            "relation_key",
            postgresql_where="recorded_to IS NULL",
        ),
        # The same for "what did we believe then?" queries, which also read closed versions.
        Index("ix_graph_edges_source_history", "source_node_id", "recorded_from"),
        Index("ix_graph_edges_target_history", "target_node_id", "recorded_from"),
        Index("ix_graph_edges_validated_under", "validated_under"),
        Index("ix_graph_edges_supersedes", "supersedes"),
    )


class GraphEdgeEvidenceRecord(Base):
    """Why an assertion is believed, or doubted. ``source_id`` is a source document's id."""

    __tablename__ = "graph_edge_evidence"

    edge_id: Mapped[UUID] = mapped_column(primary_key=True)
    source_id: Mapped[UUID] = mapped_column(primary_key=True)
    stance: Mapped[str] = mapped_column(String(16), primary_key=True)
    tenant_id: Mapped[UUID]
    excerpt: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "edge_id"], ["graph_edges.tenant_id", "graph_edges.id"]),
        CheckConstraint(f"stance IN ({_STANCES})", name="stance_valid"),
        Index("ix_graph_edge_evidence_source", "tenant_id", "source_id"),
    )


class DataImportRecord(Base):
    """How old each source system's data is. One row per system, or per table of a system
    ("sap/stock"): the last complete import."""

    __tablename__ = "data_imports"

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    source_system: Mapped[str] = mapped_column(String(100), primary_key=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TableMappingRecord(Base):
    """How a company's own tables are read. Every version is kept, so that an old import can be
    explained."""

    __tablename__ = "table_mappings"

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    source_system: Mapped[str] = mapped_column(String(60), primary_key=True)
    table_key: Mapped[str] = mapped_column(String(30), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(100))

    __table_args__ = (CheckConstraint("version >= 1", name="version_positive"),)
