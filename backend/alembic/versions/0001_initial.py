"""Initial JobMatch schema.

Revision ID: 0001_initial
"""
from alembic import context, op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # Databases created by the application's old create_all() startup already have these tables.
    if not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table("jobs"):
        return
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_name", sa.String(50), nullable=False),
        sa.Column("source_job_id", sa.String(160), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("company_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("required_skills", sa.JSON(), nullable=True),
        sa.Column("preferred_skills", sa.JSON(), nullable=True),
        sa.Column("location", sa.String(160), nullable=True),
        sa.Column("work_mode", sa.String(30), nullable=False, server_default="unknown"),
        sa.Column("employment_type", sa.String(50), nullable=False, server_default="unknown"),
        sa.Column("experience_level", sa.String(80), nullable=False, server_default="unknown"),
        sa.Column("salary_range", sa.String(160), nullable=True),
        sa.Column("application_url", sa.String(600), nullable=False),
        sa.Column("company_website", sa.String(600), nullable=True),
        sa.Column("publication_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("embedding_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("inferred_fields", sa.JSON(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_name", "source_job_id", name="uq_job_source_identity"),
    )
    op.create_index("ix_jobs_source_name", "jobs", ["source_name"], unique=False)
    op.create_index("ix_jobs_title", "jobs", ["title"], unique=False)
    op.create_index("ix_jobs_company_name", "jobs", ["company_name"], unique=False)
    op.create_index("ix_jobs_active", "jobs", ["active"], unique=False)

    op.create_table(
        "candidate_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.String(120), nullable=False),
        sa.Column("full_name", sa.String(180), nullable=False, server_default="Your profile"),
        sa.Column("email", sa.String(240), nullable=True),
        sa.Column("education", sa.Text(), nullable=False, server_default=""),
        sa.Column("degree", sa.String(160), nullable=False, server_default=""),
        sa.Column("graduation_year", sa.Integer(), nullable=True),
        sa.Column("work_experience", sa.Text(), nullable=False, server_default=""),
        sa.Column("technical_skills", sa.JSON(), nullable=True),
        sa.Column("soft_skills", sa.JSON(), nullable=True),
        sa.Column("preferred_roles", sa.JSON(), nullable=True),
        sa.Column("preferred_locations", sa.JSON(), nullable=True),
        sa.Column("preferred_employment_types", sa.JSON(), nullable=True),
        sa.Column("preferred_experience_levels", sa.JSON(), nullable=True),
        sa.Column("remote_preference", sa.String(30), nullable=False, server_default="any"),
        sa.Column("career_interests", sa.Text(), nullable=False, server_default=""),
        sa.Column("resume_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("session_id"),
    )
    op.create_index("ix_candidate_profiles_session_id", "candidate_profiles", ["session_id"], unique=False)

    op.create_table(
        "saved_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.String(120), nullable=False),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("session_id", "job_id", name="uq_saved_session_job"),
    )
    op.create_index("ix_saved_jobs_session_id", "saved_jobs", ["session_id"], unique=False)

    op.create_table(
        "sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.String(120), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("session_id"),
    )
    op.create_index("ix_sessions_session_id", "sessions", ["session_id"], unique=False)

    op.create_table(
        "conversations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("session_id", sa.String(120), nullable=False),
        sa.Column("title", sa.String(240), nullable=False, server_default="New search"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_conversations_session_id", "conversations", ["session_id"], unique=False)

    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("job_ids", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_conversation_messages_conversation_id", "conversation_messages", ["conversation_id"], unique=False)

    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_name", sa.String(50), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("inserted_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deactivated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
    )
    op.create_index("ix_ingestion_runs_source_name", "ingestion_runs", ["source_name"], unique=False)

    op.create_table(
        "source_rate_limits",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_name", sa.String(50), nullable=False),
        sa.Column("next_allowed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("request_count", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("source_name"),
    )


def downgrade():
    op.drop_table("source_rate_limits")
    op.drop_index("ix_ingestion_runs_source_name", table_name="ingestion_runs")
    op.drop_table("ingestion_runs")
    op.drop_index("ix_conversation_messages_conversation_id", table_name="conversation_messages")
    op.drop_table("conversation_messages")
    op.drop_index("ix_conversations_session_id", table_name="conversations")
    op.drop_table("conversations")
    op.drop_index("ix_sessions_session_id", table_name="sessions")
    op.drop_table("sessions")
    op.drop_index("ix_saved_jobs_session_id", table_name="saved_jobs")
    op.drop_table("saved_jobs")
    op.drop_index("ix_candidate_profiles_session_id", table_name="candidate_profiles")
    op.drop_table("candidate_profiles")
    op.drop_index("ix_jobs_active", table_name="jobs")
    op.drop_index("ix_jobs_company_name", table_name="jobs")
    op.drop_index("ix_jobs_title", table_name="jobs")
    op.drop_index("ix_jobs_source_name", table_name="jobs")
    op.drop_table("jobs")
