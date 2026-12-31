"""Normalized job fields, duplicate links and a transformation audit. Additive only.

Revision ID: 0008_normalized_fields
"""
import sqlalchemy as sa
from alembic import op

revision = "0008_normalized_fields"
down_revision = "0007_ingestion_audit"
branch_labels = None
depends_on = None


def _columns():
    return [sa.Column("description_text", sa.Text()), sa.Column("country", sa.String(2)), sa.Column("region", sa.String(60)),
            sa.Column("city", sa.String(80)), sa.Column("eligibility", sa.JSON()), sa.Column("skills", sa.JSON()),
            sa.Column("salary_min", sa.Float()), sa.Column("salary_max", sa.Float()), sa.Column("salary_currency", sa.String(3)),
            sa.Column("salary_period", sa.String(10)), sa.Column("classification", sa.JSON()), sa.Column("source_fields", sa.JSON()),
            sa.Column("transform_version", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("canonical_job_id", sa.Integer()), sa.Column("duplicate_basis", sa.String(30))]


def upgrade():
    inspector = None if op.get_context().as_sql else sa.inspect(op.get_bind())
    existing = {c["name"] for c in inspector.get_columns("jobs")} if inspector else set()
    added = [column for column in _columns() if column.name not in existing]
    for column in added:
        op.add_column("jobs", column)
    if any(column.name == "canonical_job_id" for column in added) and op.get_bind().dialect.name == "postgresql":
        op.create_foreign_key("fk_jobs_canonical_job", "jobs", "jobs", ["canonical_job_id"], ["id"], ondelete="SET NULL")
        op.create_index("ix_jobs_city", "jobs", ["city"])
        op.create_index("ix_jobs_country", "jobs", ["country"])
    if inspector is None or "job_transforms" not in inspector.get_table_names():
        op.create_table("job_transforms", sa.Column("id", sa.Integer(), primary_key=True),
                        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
                        sa.Column("version", sa.Integer(), nullable=False), sa.Column("changes", sa.JSON(), nullable=False),
                        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False))
        op.create_index("ix_job_transforms_job_id", "job_transforms", ["job_id"])


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        # Put the source's own values back before the record of them is dropped.
        op.execute("""UPDATE jobs SET experience_level = coalesce(source_fields->'observed'->>'experience_level', experience_level),
                      work_mode = coalesce(source_fields->'observed'->>'work_mode', work_mode),
                      employment_type = coalesce(source_fields->'observed'->>'employment_type', employment_type)
                      WHERE transform_version > 0""")
    op.drop_table("job_transforms")
    for column in reversed(_columns()):
        op.drop_column("jobs", column.name)
