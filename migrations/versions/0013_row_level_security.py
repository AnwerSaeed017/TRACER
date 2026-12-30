"""Row-level security: PostgreSQL hides other tenants' rows from the role tenants work under.

``tracer_tenant`` cannot log in. The application's login takes it for each transaction
(``platform/database/tenancy.py``), so the login running this migration must be allowed to create
roles. If the application logs in as somebody else: GRANT tracer_tenant TO <that login>.

Revision ID: 0013
Revises: 0012
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

ROLE = "tracer_tenant"
CURRENT = "nullif(current_setting('tracer.tenant_id', true), '')::uuid"

TENANT_TABLES = (
    "api_tokens", "case_analyses", "data_imports", "disruption_cases", "episodes",
    "execution_attempts", "graph_edge_evidence", "graph_edges", "graph_node_aliases",
    "graph_node_identifiers", "graph_node_merges", "graph_nodes", "inbox_messages", "model_calls",
    "outbox_events", "passages", "recovery_plans", "source_documents", "supply_holds",
    "tenant_policies", "workflow_runs", "workflow_steps",
)  # fmt: skip
# The core ontology belongs to nobody and is read by everybody.
POLICIES = {
    **{table: (f"tenant_id = {CURRENT}", None) for table in TENANT_TABLES},
    "tenants": (f"id = {CURRENT}", None),
    "ontology_packages": (
        f"tenant_id IS NULL OR tenant_id = {CURRENT}",
        f"tenant_id = {CURRENT}",
    ),
    # The subquery sees only the packages the role may see.
    "ontology_entity_types": ("package_id IN (SELECT id FROM ontology_packages)", None),
    "ontology_relation_types": ("package_id IN (SELECT id FROM ontology_packages)", None),
}


def upgrade() -> None:
    # Roles belong to the whole server: another database may have created it, even just now.
    op.execute(f"""
        DO $$ BEGIN
            CREATE ROLE {ROLE} NOLOGIN;
        EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
        END $$
    """)
    op.execute(f"""
        DO $$ BEGIN
            IF NOT pg_has_role(current_user, '{ROLE}', 'MEMBER') THEN
                EXECUTE format('GRANT {ROLE} TO %I', current_user);
            END IF;
        END $$
    """)
    tables = ", ".join([*POLICIES, "processed_events"])  # event ids only, nothing of a tenant
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tables} TO {ROLE}")
    for table, (visible, writable) in POLICIES.items():
        check = f" WITH CHECK ({writable})" if writable else ""
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant ON {table} TO {ROLE} USING ({visible}){check}")


def downgrade() -> None:
    for table in reversed(POLICIES):
        op.execute(f"DROP POLICY tenant ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    # The role stays: other databases on this server may use it.
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {ROLE}")
