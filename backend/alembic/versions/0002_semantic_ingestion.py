"""Add FastEmbed vectors and durable ingestion schedules.

Revision ID: 0002_semantic_ingestion
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0002_semantic_ingestion"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if context.is_offline_mode() and bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS embedding_vector vector(384)")
        op.execute("CREATE INDEX IF NOT EXISTS ix_jobs_embedding_vector_hnsw ON jobs USING hnsw (embedding_vector vector_cosine_ops)")
        op.execute("CREATE TABLE IF NOT EXISTS ingestion_schedules (id INTEGER PRIMARY KEY, source_name VARCHAR(50) NOT NULL UNIQUE, next_run_at TIMESTAMP WITH TIME ZONE NOT NULL, last_attempt_at TIMESTAMP WITH TIME ZONE, last_success_at TIMESTAMP WITH TIME ZONE, failure_count INTEGER NOT NULL DEFAULT 0)")
        op.execute("CREATE INDEX IF NOT EXISTS ix_ingestion_schedules_source_name ON ingestion_schedules (source_name)")
        return
    inspector = sa.inspect(bind)
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS embedding_vector vector(384)")
        op.execute("CREATE INDEX IF NOT EXISTS ix_jobs_embedding_vector_hnsw ON jobs USING hnsw (embedding_vector vector_cosine_ops)")
    elif "embedding_vector" not in {column["name"] for column in inspector.get_columns("jobs")}:
        op.add_column("jobs", sa.Column("embedding_vector", sa.JSON(), nullable=True))
    if "ingestion_schedules" not in inspector.get_table_names():
        op.create_table(
            "ingestion_schedules",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("source_name", sa.String(length=50), nullable=False),
            sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
            sa.UniqueConstraint("source_name"),
        )
        op.create_index("ix_ingestion_schedules_source_name", "ingestion_schedules", ["source_name"], unique=False)


def downgrade():
    op.drop_index("ix_ingestion_schedules_source_name", table_name="ingestion_schedules")
    op.drop_table("ingestion_schedules")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_jobs_embedding_vector_hnsw")
        op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS embedding_vector")
    else:
        op.drop_column("jobs", "embedding_vector")
