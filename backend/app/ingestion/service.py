"""Ingestion: fetch -> validate -> upsert (commit) -> embed (separate transaction).

Run states:
  completed     full snapshot fetched; the only state allowed to deactivate listings
  partial       valid records were saved, but the snapshot cannot be trusted for deactivation
  rejected      the snapshot was refused; no job rows were touched
  failed        nothing could be fetched or saved
  rate_limited  our request budget for the source is used up
  skipped       another run for the same source holds the lock (not recorded)
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.app.core.config import settings
from backend.app.database.db import IngestionRun, IngestionSchedule, Job, utcnow
from backend.app.ingestion.locks import source_lock
from backend.app.ingestion.ratelimit import acquire, block
from backend.app.ingestion.sources import ADAPTERS, FetchResult, SourceAdapter
from backend.app.ingestion.validation import sanitize, validate
from backend.app.retrieval.embeddings import embed_texts, embedding_hash, embedding_text

logger = logging.getLogger(__name__)

COUNTERS = ("fetched", "inserted", "updated", "unchanged", "rejected", "deactivated", "embedding_failed")


@dataclass
class Outcome:
    status: str = "failed"
    error: str | None = None
    counts: Counter = field(default_factory=Counter)
    rejections: Counter = field(default_factory=Counter)


def _summary(source_name: str, outcome: Outcome) -> dict:
    return {"source": source_name, "status": outcome.status, "error": outcome.error and outcome.error[:300],
            **{name: outcome.counts[name] for name in COUNTERS}}


def get_schedule(db: Session, source_name: str) -> IngestionSchedule:
    schedule = db.scalar(select(IngestionSchedule).where(IngestionSchedule.source_name == source_name))
    if not schedule:
        schedule = IngestionSchedule(source_name=source_name, next_run_at=utcnow())
        db.add(schedule)
        db.flush()
    return schedule


def request_run(db: Session, source_name: str) -> None:
    """Ask the worker to run a source on its next poll. Rate limits still apply."""
    get_schedule(db, source_name).requested_at = utcnow()
    db.commit()


def apply_snapshot(db: Session, source_name: str, adapter: SourceAdapter, fetched: FetchResult) -> Outcome:
    """Validate and upsert one snapshot. The caller commits."""
    outcome = Outcome()
    outcome.counts["fetched"] = len(fetched.records)
    seen: set[str] = set()
    valid: dict[str, dict] = {}
    unidentified = 0
    for raw in fetched.records:
        identity = sanitize(adapter.identity(raw)) if isinstance(raw, dict) else ""
        if not identity:
            unidentified += 1
            outcome.rejections["missing identity"] += 1
            continue
        # A listing that is present but malformed still exists at the source.
        seen.add(identity)
        try:
            item, reason = validate(adapter.normalize(raw))
        except Exception as exc:
            item, reason = None, f"unreadable record ({type(exc).__name__})"
        if item:
            valid.setdefault(identity, item)
        else:
            outcome.rejections[reason] += 1
    outcome.counts["rejected"] = sum(outcome.rejections.values())

    if not fetched.records:
        outcome.status = "rejected" if fetched.complete else "failed"
        outcome.error = fetched.error or "empty snapshot"
        return outcome
    if outcome.counts["rejected"] * 2 > len(fetched.records):
        outcome.status, outcome.error = "rejected", "more than half of the records are invalid"
        return outcome

    existing = {job.source_job_id: job for job in db.scalars(select(Job).where(Job.source_name == source_name))}
    active_before = sum(1 for job in existing.values() if job.active)
    now = utcnow()
    for identity, item in valid.items():
        job = existing.get(identity)
        if job is None:
            db.add(Job(**item, last_seen_at=now, embedding_hash="", active=True))
            outcome.counts["inserted"] += 1
            continue
        if item["publication_date"] is None:
            item = {**item, "publication_date": job.publication_date}
        if job.content_hash != item["content_hash"] or not job.active:
            for key, value in item.items():
                setattr(job, key, value)
            outcome.counts["updated"] += 1
        else:
            outcome.counts["unchanged"] += 1
            flag_modified(job, "updated_at")  # keep updated_at: only last_seen_at moves
        job.active = True
        job.last_seen_at = now
        job.missed_snapshots = 0
    # Present but rejected records must not age towards deactivation.
    for identity in seen - valid.keys():
        if identity in existing:
            existing[identity].missed_snapshots = 0

    if not fetched.complete:
        outcome.status, outcome.error = "partial", fetched.error or "incomplete snapshot"
    elif unidentified:
        outcome.status, outcome.error = "partial", "records without identity; deactivation skipped"
    elif len(seen) < active_before * settings.ingestion_min_snapshot_ratio:
        outcome.status = "partial"
        outcome.error = (f"snapshot has {len(seen)} listings against {active_before} active; deactivation skipped. "
                         "If the drop is real, set INGESTION_MIN_SNAPSHOT_RATIO=0 until a run completes.")
    else:
        outcome.status = "completed"
        for identity, job in existing.items():
            if job.active and identity not in seen:
                job.missed_snapshots += 1
                flag_modified(job, "updated_at")
                if job.missed_snapshots >= settings.ingestion_missed_snapshots_before_deactivation:
                    job.active = False
                    outcome.counts["deactivated"] += 1
    return outcome


def embed_pending(db: Session, source_name: str) -> int:
    """Embed active jobs whose vector is missing or stale. Returns how many are still pending.

    Runs after job data is committed, so a model failure never loses data; the next run retries.
    """
    pending: list[tuple[int, str, str]] = []
    rows = db.execute(select(Job.id, Job.title, Job.company_name, Job.description, Job.required_skills, Job.location, Job.embedding_hash)
                      .where(Job.source_name == source_name, Job.active.is_(True)))
    for row in rows:
        text = embedding_text(title=row.title, company_name=row.company_name, description=row.description, required_skills=row.required_skills, location=row.location)
        digest = embedding_hash(text)
        if digest != row.embedding_hash:
            pending.append((row.id, text, digest))
    size = max(1, settings.ingestion_embedding_batch_size)
    for start in range(0, len(pending), size):
        batch = pending[start:start + size]
        try:
            vectors = embed_texts([text for _, text, _ in batch])
            for (job_id, _, digest), vector in zip(batch, vectors, strict=True):
                db.execute(update(Job).where(Job.id == job_id).values(embedding_vector=vector, embedding_hash=digest, updated_at=Job.updated_at))
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("embedding failed for source=%s; will retry next run", source_name)
            return len(pending) - start
    return 0


def _schedule_after(schedule: IngestionSchedule, adapter: SourceAdapter, outcome: Outcome, retry_at) -> None:
    now = utcnow()
    interval = timedelta(hours=max(settings.ingestion_interval_hours, adapter.min_interval_hours))
    schedule.last_attempt_at = now
    if retry_at:
        schedule.next_run_at = retry_at
    elif outcome.status == "completed":
        schedule.last_success_at = now
        schedule.failure_count = 0
        schedule.next_run_at = now + interval
    elif outcome.status == "partial":
        schedule.next_run_at = now + interval
    else:
        schedule.failure_count += 1
        delay = max(adapter.failure_backoff_seconds, settings.ingestion_retry_backoff_seconds * (2 ** min(schedule.failure_count, 8)))
        schedule.next_run_at = now + min(interval, timedelta(seconds=delay))


def _record(db: Session, run_id: int, outcome: Outcome) -> None:
    run = db.get(IngestionRun, run_id)
    run.status = outcome.status
    run.completed_at = utcnow()
    run.error_message = outcome.error and outcome.error[:500]
    run.rejection_summary = dict(outcome.rejections)
    for name in COUNTERS:
        setattr(run, f"{name}_count", outcome.counts[name])


async def ingest_source(db: Session, source_name: str) -> dict:
    adapter = ADAPTERS[source_name]
    bind = db.get_bind()
    with source_lock(bind, source_name) as acquired:
        if not acquired:
            return _summary(source_name, Outcome(status="skipped", error="a run for this source is already in progress"))
        # We hold the lock, so any run still marked running was interrupted.
        db.execute(update(IngestionRun).where(IngestionRun.source_name == source_name, IngestionRun.status == "running")
                   .values(status="failed", completed_at=utcnow(), error_message="interrupted"))
        get_schedule(db, source_name).requested_at = None
        run = IngestionRun(source_name=source_name, status="running")
        db.add(run)
        db.commit()
        run_id = run.id
        retry_at = None
        try:
            fetched = await adapter.fetch(lambda: acquire(bind, source_name, adapter.rate_limit))
            retry_at = fetched.retry_at
            if retry_at:
                block(bind, source_name, retry_at)
            if retry_at and not fetched.records:
                outcome = Outcome(status="rate_limited", error=fetched.error)
            else:
                outcome = apply_snapshot(db, source_name, adapter, fetched)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception("ingestion failed for source=%s", source_name)
            outcome = Outcome(status="failed", error=f"{type(exc).__name__}: {exc}"[:500])
        outcome.counts["embedding_failed"] = embed_pending(db, source_name)
        _record(db, run_id, outcome)
        _schedule_after(get_schedule(db, source_name), adapter, outcome, retry_at)
        db.commit()
        if outcome.rejections:
            logger.warning("source=%s rejected=%s", source_name, json.dumps(outcome.rejections))
        return _summary(source_name, outcome)
