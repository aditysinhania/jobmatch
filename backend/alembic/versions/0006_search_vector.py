"""Stored full-text vector with a GIN index, so multi-term keyword search stays fast.

Revision ID: 0006_search_vector
"""
from alembic import op

revision = "0006_search_vector"
down_revision = "0005_session_grace_period"
branch_labels = None
depends_on = None

_SQL = ("to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(company_name, '') || ' ' || "
        "coalesce(location, '') || ' ' || coalesce(required_skills::text, '') || ' ' || coalesce(description, ''))")


def upgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"ALTER TABLE jobs ADD COLUMN IF NOT EXISTS search_vector tsvector GENERATED ALWAYS AS ({_SQL}) STORED")
    op.execute("CREATE INDEX IF NOT EXISTS ix_jobs_search_vector ON jobs USING gin (search_vector)")


def downgrade():
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("DROP INDEX IF EXISTS ix_jobs_search_vector")
    op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS search_vector")
