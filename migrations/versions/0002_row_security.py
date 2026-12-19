"""Enforce tenant checks on knowledge and history tables."""

from alembic import op

revision = "0002"
down_revision = "0001"
tables = ("chunks", "docs", "turns", "audit", "tickets")


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("CREATE INDEX ix_vector_hnsw ON chunks USING hnsw (embedding vector_cosine_ops)")
    for table in tables:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY tenant ON {table}
            USING (org = current_setting('atlas.org', true))
            WITH CHECK (org = current_setting('atlas.org', true))""")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in tables:
        op.execute(f"DROP POLICY tenant ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP INDEX ix_vector_hnsw")
