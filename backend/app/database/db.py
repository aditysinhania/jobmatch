from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

from sqlalchemy import Boolean, DDL, DateTime, Float, event, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.types import JSON
from pgvector.sqlalchemy import Vector

from backend.app.core.config import settings


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


_utcnow = utcnow
IS_POSTGRES = settings.database_url.startswith(("postgresql", "postgres"))


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
if settings.database_url.startswith("sqlite:///./"):
    Path(".").mkdir(parents=True, exist_ok=True)
engine = create_engine(settings.database_url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("source_name", "source_job_id", name="uq_job_source_identity"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_name: Mapped[str] = mapped_column(String(50), index=True)
    source_job_id: Mapped[str] = mapped_column(String(160))
    title: Mapped[str] = mapped_column(String(240), index=True)
    company_name: Mapped[str] = mapped_column(String(200), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    required_skills: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    preferred_skills: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    location: Mapped[str | None] = mapped_column(String(160), nullable=True)
    work_mode: Mapped[str] = mapped_column(String(30), default="unknown")
    employment_type: Mapped[str] = mapped_column(String(50), default="unknown")
    experience_level: Mapped[str] = mapped_column(String(80), default="unknown")
    salary_range: Mapped[str | None] = mapped_column(String(160), nullable=True)
    application_url: Mapped[str] = mapped_column(String(600))
    company_website: Mapped[str | None] = mapped_column(String(600), nullable=True)
    publication_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    embedding_hash: Mapped[str] = mapped_column(String(64), default="")
    embedding_vector: Mapped[list | None] = mapped_column(Vector(settings.embedding_dimensions) if IS_POSTGRES else JSON, nullable=True)
    inferred_fields: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    missed_snapshots: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # First counted absence of the current streak.
    missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)
    # Normalized values, written by backend.app.transform. transform_version 0 means never transformed.
    description_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    region: Mapped[str | None] = mapped_column(String(60), nullable=True)
    city: Mapped[str | None] = mapped_column(String(80), nullable=True)
    eligibility: Mapped[list | None] = mapped_column(JSON, nullable=True)
    skills: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    salary_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    salary_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    salary_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    salary_period: Mapped[str | None] = mapped_column(String(10), nullable=True)
    classification: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The source's own level, mode and type, plus details only the raw record has.
    source_fields: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    transform_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Set when another source lists the same opening. The row itself is kept.
    canonical_job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL", name="fk_jobs_canonical_job"), nullable=True)
    duplicate_basis: Mapped[str | None] = mapped_column(String(30), nullable=True)


class JobTransform(Base):
    """What reprocessing changed. Source changes are recorded in job_versions instead."""
    __tablename__ = "job_transforms"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    changes: Mapped[dict] = mapped_column(JSON)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


if IS_POSTGRES:
    Index("ix_jobs_city", Job.city)
    Index("ix_jobs_country", Job.country)


SEARCH_VECTOR_SQL = ("to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(company_name, '') || ' ' || "
                     "coalesce(location, '') || ' ' || coalesce(required_skills::text, '') || ' ' || coalesce(description, ''))")

# The generated full-text column is deliberately not mapped, so SQLite never has to render it.
for _statement in (f"ALTER TABLE jobs ADD COLUMN search_vector tsvector GENERATED ALWAYS AS ({SEARCH_VECTOR_SQL}) STORED",
                   "CREATE INDEX ix_jobs_search_vector ON jobs USING gin (search_vector)"):
    event.listen(Job.__table__, "after_create", DDL(_statement).execute_if(dialect="postgresql"))

if IS_POSTGRES:
    Index("ix_jobs_embedding_vector_hnsw", Job.embedding_vector, postgresql_using="hnsw", postgresql_ops={"embedding_vector": "vector_cosine_ops"})


class CandidateProfile(Base):
    __tablename__ = "candidate_profiles"
    __table_args__ = (UniqueConstraint("session_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(120), index=True)
    full_name: Mapped[str] = mapped_column(String(180), default="Your profile")
    email: Mapped[str | None] = mapped_column(String(240), nullable=True)
    education: Mapped[str] = mapped_column(Text, default="")
    degree: Mapped[str] = mapped_column(String(160), default="")
    graduation_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    work_experience: Mapped[str] = mapped_column(Text, default="")
    technical_skills: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    soft_skills: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    preferred_roles: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    preferred_locations: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    preferred_employment_types: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    preferred_experience_levels: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    remote_preference: Mapped[str] = mapped_column(String(30), default="any")
    career_interests: Mapped[str] = mapped_column(Text, default="")
    resume_text: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class SavedJob(Base):
    __tablename__ = "saved_jobs"
    __table_args__ = (UniqueConstraint("session_id", "job_id", name="uq_saved_session_job"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(120), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    job: Mapped[Job] = relationship()


class UserSession(Base):
    __tablename__ = "sessions"
    __table_args__ = (UniqueConstraint("session_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(120), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(120), index=True)
    title: Mapped[str] = mapped_column(String(240), default="New search")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    job_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_name: Mapped[str] = mapped_column(String(50), index=True)
    status: Mapped[str] = mapped_column(String(30))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_count: Mapped[int] = mapped_column(Integer, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    deactivated_count: Mapped[int] = mapped_column(Integer, default=0)
    unchanged_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rejected_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    embedding_failed_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rejection_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Data quality metrics. Null for runs made before migration 0007.
    valid_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duplicate_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unique_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    proposed_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_failure_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The fetch reached the source's end in one pass: only such runs may count absences.
    snapshot_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # The fetch stopped on an error that a later run can continue from.
    resumable: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    resumed_from_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    replay_of_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class RawPayload(Base):
    """One distinct response body, gzip-compressed. `body` is cleared after the retention period."""
    __tablename__ = "raw_payloads"
    checksum: Mapped[str] = mapped_column(String(64), primary_key=True)
    body: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    byte_size: Mapped[int] = mapped_column(Integer)
    last_referenced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class RawPage(Base):
    __tablename__ = "raw_pages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id", ondelete="CASCADE"), index=True)
    source_name: Mapped[str] = mapped_column(String(50), index=True)
    page_number: Mapped[int] = mapped_column(Integer)
    url: Mapped[str] = mapped_column(Text)
    http_status: Mapped[int] = mapped_column(Integer)
    checksum: Mapped[str] = mapped_column(String(64))
    item_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class QuarantinedRecord(Base):
    __tablename__ = "quarantined_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id", ondelete="CASCADE"), index=True)
    source_name: Mapped[str] = mapped_column(String(50))
    source_job_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str] = mapped_column(String(200))
    record: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class JobVersion(Base):
    __tablename__ = "job_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    change: Mapped[str] = mapped_column(String(20))
    content_hash: Mapped[str] = mapped_column(String(64))
    changed_fields: Mapped[list] = mapped_column(JSON, default=list)
    snapshot: Mapped[dict] = mapped_column(JSON)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class ReconciliationBatch(Base):
    """Listings that left a source's feed. status: pending, applied, rejected, superseded, reverted."""
    __tablename__ = "reconciliation_batches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(Integer)
    source_name: Mapped[str] = mapped_column(String(50), index=True)
    status: Mapped[str] = mapped_column(String(20))
    automatic: Mapped[bool] = mapped_column(Boolean, default=False)
    job_count: Mapped[int] = mapped_column(Integer)
    active_before: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReconciliationItem(Base):
    __tablename__ = "reconciliation_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("reconciliation_batches.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    missed_snapshots: Mapped[int] = mapped_column(Integer)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deactivated: Mapped[bool] = mapped_column(Boolean, default=False)


class SourceRateLimit(Base):
    __tablename__ = "source_rate_limits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_name: Mapped[str] = mapped_column(String(50), unique=True)
    next_allowed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    request_count: Mapped[int] = mapped_column(Integer, default=0)
    recent_requests: Mapped[list | None] = mapped_column(JSON, nullable=True)


class IngestionSchedule(Base):
    __tablename__ = "ingestion_schedules"
    __table_args__ = (UniqueConstraint("source_name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_name: Mapped[str] = mapped_column(String(50), index=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def get_db() -> Generator:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """PostgreSQL schema is owned by Alembic. SQLite development databases are created directly."""
    if not IS_POSTGRES:
        Base.metadata.create_all(bind=engine)
