"""graph assertions

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-30 20:48:29.455481
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Both are trusted extensions: the database owner may create them, no superuser needed.
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")  # "=" inside an exclusion constraint
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")  # similar names
    op.create_table(
        "graph_edges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("relation_key", sa.String(length=80), nullable=False),
        sa.Column("source_node_id", sa.Uuid(), nullable=False),
        sa.Column("target_node_id", sa.Uuid(), nullable=False),
        sa.Column("properties", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("validated_under", sa.Uuid(), nullable=False),
        sa.Column("supersedes", sa.Uuid(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        postgresql.ExcludeConstraint(
            (sa.column("tenant_id"), "="),
            (sa.column("source_node_id"), "="),
            (sa.column("relation_key"), "="),
            (sa.column("target_node_id"), "="),
            (sa.text("tstzrange(valid_from, valid_to)"), "&&"),
            where=sa.text("recorded_to IS NULL AND status <> 'retracted'"),
            using="gist",
            name="ex_graph_edges_one_current_belief",
        ),
        sa.CheckConstraint(
            "status IN ('inferred', 'observed', 'verified', 'disputed', 'retracted')",
            name=op.f("ck_graph_edges_status_valid"),
        ),
        sa.CheckConstraint(
            "confidence BETWEEN 0 AND 1", name=op.f("ck_graph_edges_confidence_range")
        ),
        sa.CheckConstraint(
            "recorded_to IS NULL OR recorded_to >= recorded_from",
            name=op.f("ck_graph_edges_recorded_order"),
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_to > valid_from",
            name=op.f("ck_graph_edges_valid_order"),
        ),
        sa.ForeignKeyConstraint(
            ["supersedes"], ["graph_edges.id"], name=op.f("fk_graph_edges_supersedes_graph_edges")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_node_id"],
            ["graph_nodes.tenant_id", "graph_nodes.id"],
            name=op.f("fk_graph_edges_tenant_id_source_node_id_graph_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "target_node_id"],
            ["graph_nodes.tenant_id", "graph_nodes.id"],
            name=op.f("fk_graph_edges_tenant_id_target_node_id_graph_nodes"),
        ),
        sa.ForeignKeyConstraint(
            ["validated_under"],
            ["ontology_packages.id"],
            name=op.f("fk_graph_edges_validated_under_ontology_packages"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_graph_edges")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_graph_edges_tenant_id_id")),
    )
    op.create_index(
        "ix_graph_edges_in",
        "graph_edges",
        ["tenant_id", "target_node_id", "relation_key"],
        unique=False,
        postgresql_where="recorded_to IS NULL",
    )
    op.create_index(
        "ix_graph_edges_out",
        "graph_edges",
        ["tenant_id", "source_node_id", "relation_key"],
        unique=False,
        postgresql_where="recorded_to IS NULL",
    )
    op.create_index(
        "ix_graph_edges_source_history",
        "graph_edges",
        ["source_node_id", "recorded_from"],
        unique=False,
    )
    op.create_index("ix_graph_edges_supersedes", "graph_edges", ["supersedes"], unique=False)
    op.create_index(
        "ix_graph_edges_target_history",
        "graph_edges",
        ["target_node_id", "recorded_from"],
        unique=False,
    )
    op.create_index(
        "ix_graph_edges_validated_under", "graph_edges", ["validated_under"], unique=False
    )
    op.create_table(
        "graph_edge_evidence",
        sa.Column("edge_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("stance", sa.String(length=16), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "stance IN ('supports', 'contradicts')",
            name=op.f("ck_graph_edge_evidence_stance_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "edge_id"],
            ["graph_edges.tenant_id", "graph_edges.id"],
            name=op.f("fk_graph_edge_evidence_tenant_id_edge_id_graph_edges"),
        ),
        sa.PrimaryKeyConstraint(
            "edge_id", "source_id", "stance", name=op.f("pk_graph_edge_evidence")
        ),
    )
    op.create_index(
        "ix_graph_edge_evidence_source",
        "graph_edge_evidence",
        ["tenant_id", "source_id"],
        unique=False,
    )
    op.create_index(
        "ix_graph_node_aliases_trgm",
        "graph_node_aliases",
        ["normalized"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"normalized": "gin_trgm_ops"},
    )
    # History cannot be rewritten: the only change a version ever sees is belief in it ending.
    op.execute("""
        CREATE FUNCTION graph_edges_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD.recorded_to IS NULL AND NEW.recorded_to IS NOT NULL
               AND to_jsonb(NEW) - 'recorded_to' = to_jsonb(OLD) - 'recorded_to' THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'graph_edges is append-only: insert a new version instead';
        END $$
    """)
    op.execute("""
        CREATE TRIGGER trg_graph_edges_append_only BEFORE UPDATE OR DELETE ON graph_edges
        FOR EACH ROW EXECUTE FUNCTION graph_edges_append_only()
    """)


def downgrade() -> None:
    op.drop_index(
        "ix_graph_node_aliases_trgm",
        table_name="graph_node_aliases",
        postgresql_using="gin",
        postgresql_ops={"normalized": "gin_trgm_ops"},
    )
    op.drop_index("ix_graph_edge_evidence_source", table_name="graph_edge_evidence")
    op.drop_table("graph_edge_evidence")
    op.drop_index("ix_graph_edges_validated_under", table_name="graph_edges")
    op.drop_index("ix_graph_edges_target_history", table_name="graph_edges")
    op.drop_index("ix_graph_edges_supersedes", table_name="graph_edges")
    op.drop_index("ix_graph_edges_source_history", table_name="graph_edges")
    op.drop_index(
        "ix_graph_edges_out", table_name="graph_edges", postgresql_where="recorded_to IS NULL"
    )
    op.drop_index(
        "ix_graph_edges_in", table_name="graph_edges", postgresql_where="recorded_to IS NULL"
    )
    op.drop_table("graph_edges")
    op.execute("DROP FUNCTION graph_edges_append_only()")
    # The extensions stay: something else in the database may use them.
