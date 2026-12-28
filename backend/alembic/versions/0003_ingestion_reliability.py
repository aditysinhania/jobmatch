"""Ingestion run counters, deactivation safety and rate-limit state.

Revision ID: 0003_ingestion_reliability
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0003_ingestion_reliability"
down_revision = "0002_semantic_ingestion"
branch_labels = None
depends_on = None


def _counter(name):
    return sa.Column(name, sa.Integer(), nullable=False, server_default="0")


def _columns():
    return {
        "jobs": [_counter("missed_snapshots")],
        "ingestion_runs": [_counter("unchanged_count"), _counter("rejected_count"), _counter("embedding_failed_count"),
                           sa.Column("rejection_summary", sa.JSON(), nullable=True)],
        "source_rate_limits": [sa.Column("recent_requests", sa.JSON(), nullable=True)],
        "ingestion_schedules": [sa.Column("requested_at", sa.DateTime(timezone=True), nullable=True)],
    }


def upgrade():
    inspector = None if context.is_offline_mode() else sa.inspect(op.get_bind())
    for table, columns in _columns().items():
        present = {column["name"] for column in inspector.get_columns(table)} if inspector else set()
        for column in columns:
            if column.name not in present:
                op.add_column(table, column)


def downgrade():
    for table, columns in _columns().items():
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.drop_column(column.name)
