"""Ingestion: fetch -> validate -> upsert (commit) -> embed (separate transaction).

Run states:
  completed     full snapshot fetched; the only state that may count listings as absent
  partial       valid records were saved, but the snapshot cannot be trusted for absences
  rejected      the snapshot was refused; no job rows were touched
  failed        nothing could be fetched or saved
  rate_limited  our request budget for the source is used up
  skipped       another run for the same source holds the lock (not recorded)
  replayed      rebuilt offline from stored responses
"""
from __future__ import annotations

import json
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.app.core.config import settings
from backend.app.database.db import IngestionRun, IngestionSchedule, Job, QuarantinedRecord, utcnow
from backend.app.ingestion import capture, history, reconcile
from backend.app.ingestion.locks import source_lock
from backend.app.ingestion.ratelimit import acquire, block
from backend.app.ingestion.registry import ADAPTERS
from backend.app.ingestion.sources import HASHED_FIELDS, FetchResult, SourceAdapter
from backend.app.ingestion.validation import sanitize, validate
from backend.app.retrieval.embeddings import embed_texts, embedding_hash, embedding_text
from backend.app.transform import pipeline

logger = logging.getLogger(__name__)

COUNTERS = ("fetched", "inserted", "updated", "unchanged", "rejected", "deactivated", "embedding_failed")
METRICS = ("valid", "duplicate", "unique", "proposed", "request", "request_failure")
RESUME_DELAY_SECONDS = 1800


@dataclass
class Outcome:
    status: str = "failed"
    error: str | None = None
    counts: Counter = field(default_factory=Counter)
    rejections: Counter = field(default_factory=Counter)
    verified: bool = False


def _summary(source_name: str, outcome: Outcome) -> dict:
    return {"source": source_name, "status": outcome.status, "error": outcome.error and outcome.error[:300],
            **{name: outcome.counts[name] for name in (*COUNTERS, *METRICS)}}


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


def apply_snapshot(db: Session, source_name: str, adapter: SourceAdapter, fetched: FetchResult, run_id: int | None = None) -> Outcome:
    """Validate and upsert one snapshot. The caller commits."""
    outcome = Outcome()
    outcome.counts["fetched"] = len(fetched.records)
    seen: set[str] = set()
    valid: dict[str, dict] = {}
    unidentified = 0

    def quarantine(raw, identity, reason):
        outcome.rejections[reason] += 1
        if run_id:
            db.add(QuarantinedRecord(run_id=run_id, source_name=source_name, source_job_id=identity or None,
                                     reason=reason[:200], record=json.dumps(raw, default=str)))

    for raw in fetched.records:
        identity = sanitize(adapter.identity(raw)) if isinstance(raw, dict) else ""
        if not identity:
            unidentified += 1
            quarantine(raw, "", "missing identity")
            continue
        if identity in seen:
            outcome.counts["duplicate"] += 1
        # A listing that is present but malformed still exists at the source.
        seen.add(identity)
        try:
            item, reason = validate(adapter.normalize(raw))
        except Exception as exc:
            item, reason = None, f"unreadable record ({type(exc).__name__})"
        if item:
            valid.setdefault(identity, item)
        else:
            quarantine(raw, identity, reason)
    outcome.counts["rejected"] = sum(outcome.rejections.values())
    outcome.counts["valid"] = len(valid)
    outcome.counts["unique"] = len(seen)

    if not fetched.records:
        # Deliberately conservative: an empty answer never counts as "every listing is gone".
        outcome.status = "rejected" if fetched.complete else "failed"
        outcome.error = fetched.error or "empty snapshot"
        return outcome
    if outcome.counts["rejected"] * 2 > len(fetched.records):
        outcome.status, outcome.error = "rejected", "more than half of the records are invalid"
        return outcome

    existing = {job.source_job_id: job for job in db.scalars(select(Job).where(Job.source_name == source_name))}
    active_before = sum(1 for job in existing.values() if job.active)
    now = utcnow()
    inserted: list[Job] = []
    for identity, item in valid.items():
        job = existing.get(identity)
        if job is None:
            job = new_job(item, now)
            db.add(job)
            inserted.append(job)
            outcome.counts["inserted"] += 1
            continue
        if item["publication_date"] is None:
            item = {**item, "publication_date": job.publication_date}
        if (job.content_hash != item["content_hash"] or not job.active
                or history.extra_changes(job, item.get("source_extra"))):
            _change(db, job, item, run_id)
            outcome.counts["updated"] += 1
        else:
            outcome.counts["unchanged"] += 1
            _record_extra(job, item.get("source_extra"))
            flag_modified(job, "updated_at")  # keep updated_at: only last_seen_at moves
        job.active = True
        job.last_seen_at = now
        reconcile.present(job)
    db.flush()
    for job in inserted:
        history.record(db, job, "created", run_id)
    # Present but rejected records must not age towards deactivation.
    for identity in seen - valid.keys():
        if identity in existing:
            reconcile.present(existing[identity])

    if fetched.resumed and fetched.complete:
        outcome.status, outcome.error = "partial", "resumed snapshot; absences are not counted"
    elif not fetched.complete:
        outcome.status, outcome.error = "partial", fetched.error or "incomplete snapshot"
    elif unidentified:
        outcome.status, outcome.error = "partial", "records without identity; absences are not counted"
    else:
        outcome.verified = True
        previous = reconcile.recent_sizes(db, source_name, run_id)
        if previous and len(seen) < max(previous) * settings.ingestion_min_snapshot_ratio:
            outcome.status = "partial"
            outcome.error = (f"snapshot has {len(seen)} listings against {max(previous)} in a recent verified one; "
                             "absences are not counted until it repeats")
        else:
            outcome.status = "completed"
            # Without an earlier verified snapshot there is nothing to compare this one with.
            if previous:
                unseen = [job for identity, job in existing.items() if job.active and identity not in seen]
                outcome.counts["deactivated"], outcome.counts["proposed"] = reconcile.reconcile(
                    db, source_name, run_id, unseen, active_before)
    return outcome


def new_job(item: dict, seen_at) -> Job:
    item = dict(item)
    extra = item.pop("source_extra", None)
    job = Job(**item, last_seen_at=seen_at, embedding_hash="", active=True)
    pipeline.transform(job, extra)
    return job


def _change(db: Session, job: Job, item: dict, run_id: int | None) -> None:
    """Apply a new source state to a stored job, recording a version if anything really changed."""
    history.ensure_baseline(db, job)
    before, was_active = history.snapshot(job), job.active
    item = dict(item)
    extra = item.pop("source_extra", None)
    source_changes = history.extra_changes(job, extra)
    for key, value in item.items():
        setattr(job, key, value)
    job.source_fields = {"observed": {name: item[name] for name in pipeline.OBSERVED}, **({"extra": extra} if extra is not None else {})}
    job.active = True
    after = history.snapshot(job)
    changed = [name for name in HASHED_FIELDS if before[name] != after[name]] + source_changes
    if not was_active:
        history.record(db, job, "reactivated", run_id, [*changed, "active"])
    elif changed:
        history.record(db, job, "updated", run_id, changed)
    pipeline.transform(job, extra)


def _record_extra(job: Job, extra: dict | None) -> None:
    """Keep source details for an unchanged listing, so that a later change to them can be seen.

    Jobs that were never normalized are not normalized here; that is left to an explicit reprocess.
    """
    if extra is None or extra == (job.source_fields or {}).get("extra"):
        return
    job.source_fields = {**(job.source_fields or {}), "extra": extra}
    if job.transform_version:
        pipeline.transform(job, extra)


def embed_pending(db: Session, source_name: str) -> int:
    """Embed active jobs whose vector is missing or stale. Returns how many are still pending.

    Runs after job data is committed, so a model failure never loses data; the next run retries.
    """
    pending: list[tuple[int, str, str]] = []
    rows = db.execute(select(Job.id, Job.title, Job.company_name, Job.description, Job.description_text, Job.required_skills, Job.location, Job.embedding_hash)
                      .where(Job.source_name == source_name, Job.active.is_(True)))
    for row in rows:
        text = embedding_text(title=row.title, company_name=row.company_name, description=row.description_text or row.description, required_skills=row.required_skills, location=row.location)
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


def _schedule_after(schedule: IngestionSchedule, adapter: SourceAdapter, outcome: Outcome, retry_at, resumable=False) -> None:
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
        # Come back while the stored pages are still fresh enough to continue from.
        soon = timedelta(seconds=max(adapter.failure_backoff_seconds, RESUME_DELAY_SECONDS))
        schedule.next_run_at = now + (min(soon, interval) if resumable else interval)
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
    for name in (*COUNTERS, *METRICS):
        setattr(run, f"{name}_count", outcome.counts[name])
    run.snapshot_verified = outcome.verified
    started = run.started_at if run.started_at.tzinfo else run.started_at.replace(tzinfo=timezone.utc)
    run.duration_ms = int((run.completed_at - started).total_seconds() * 1000)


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
        db.commit()
        resume = capture.resume_point(db, source_name)
        run = IngestionRun(source_name=source_name, status="running", resumed_from_run_id=resume and resume[0])
        db.add(run)
        db.commit()
        run_id = run.id
        retry_at = None
        recorder = capture.Capture(bind, run_id, source_name, prior=resume[1] if resume else [])
        resumable = False
        try:
            token = capture.current.set(recorder)
            try:
                fetched = await adapter.fetch(lambda: acquire(bind, adapter.rate_key, adapter.rate_limit))
            finally:
                capture.current.reset(token)
            retry_at, resumable = fetched.retry_at, fetched.resumable
            if retry_at:
                block(bind, adapter.rate_key, retry_at)
            if retry_at and not fetched.records:
                outcome = Outcome(status="rate_limited", error=fetched.error)
            else:
                outcome = apply_snapshot(db, source_name, adapter, fetched, run_id)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.exception("ingestion failed for source=%s", source_name)
            outcome = Outcome(status="failed", error=f"{type(exc).__name__}: {exc}"[:500])
        outcome.counts["embedding_failed"] = embed_pending(db, source_name)
        outcome.counts["request"], outcome.counts["request_failure"] = recorder.requests, recorder.failures
        db.get(IngestionRun, run_id).resumable = resumable
        _record(db, run_id, outcome)
        _schedule_after(get_schedule(db, source_name), adapter, outcome, retry_at, resumable)
        db.commit()
        try:
            capture.prune(db)
        except Exception:
            db.rollback()
            logger.exception("pruning raw responses failed")
        if outcome.rejections:
            logger.warning("source=%s rejected=%s", source_name, json.dumps(outcome.rejections))
        return _summary(source_name, outcome)
