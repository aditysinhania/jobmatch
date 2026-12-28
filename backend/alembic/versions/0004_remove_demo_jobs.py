"""Remove the fictional demo jobs that application startup used to insert.

A row is removed only if its source, source id AND placeholder URL all match the old seed data.
Removed jobs and the saves that pointed at them are copied to backup tables, and downgrade
restores them.

Revision ID: 0004_remove_demo_jobs
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_remove_demo_jobs"
down_revision = "0003_ingestion_reliability"
branch_labels = None
depends_on = None

_SEEDS = {
    ("remotive", "https://remotive.com/"): ["preview-python-fastapi", "preview-react-product", "preview-java-spring",
                                            "preview-design-intern", "preview-content-strategy"],
    ("arbeitnow", "https://www.arbeitnow.com/"): ["preview-ml-starter", "preview-data-analyst", "preview-platform-devops"],
}
_WHERE = " OR ".join(
    f"(source_name = '{source}' AND application_url = '{url}' AND source_job_id IN ({', '.join(repr(i) for i in ids)}))"
    for (source, url), ids in _SEEDS.items()
)
_IDS = f"SELECT id FROM jobs WHERE {_WHERE}"


def upgrade():
    op.execute(f"CREATE TABLE demo_jobs_backup AS SELECT * FROM jobs WHERE {_WHERE}")
    op.execute(f"CREATE TABLE demo_saved_jobs_backup AS SELECT * FROM saved_jobs WHERE job_id IN ({_IDS})")
    # Explicit delete: SQLite does not enforce ON DELETE CASCADE by default.
    op.execute(f"DELETE FROM saved_jobs WHERE job_id IN ({_IDS})")
    op.execute(f"DELETE FROM jobs WHERE {_WHERE}")


def downgrade():
    inspector = sa.inspect(op.get_bind())
    for backup, table in (("demo_jobs_backup", "jobs"), ("demo_saved_jobs_backup", "saved_jobs")):
        columns = ", ".join(column["name"] for column in inspector.get_columns(backup))
        op.execute(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {backup}")
    op.drop_table("demo_saved_jobs_backup")
    op.drop_table("demo_jobs_backup")
