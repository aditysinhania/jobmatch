from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.database.db import IngestionRun, IngestionSchedule, Job, utcnow
from backend.app.ingestion.sources import ADAPTERS, SourceAdapter
from backend.app.retrieval.embeddings import embed_text, embedding_hash, embedding_text


def _deduplicate(normalized: Iterable[dict]) -> list[dict]:
    by_identity: dict[tuple[str, str], dict] = {}
    for item in normalized:
        identity = (item["source_name"], item["source_job_id"])
        if not item.get("application_url") or not item.get("source_job_id"):
            continue
        by_identity.setdefault(identity, item)
    return list(by_identity.values())


def _schedule_after(schedule: IngestionSchedule, *, success: bool) -> None:
    now = utcnow()
    schedule.last_attempt_at = now
    if success:
        schedule.last_success_at = now
        schedule.failure_count = 0
        schedule.next_run_at = now + timedelta(hours=settings.ingestion_interval_hours)
    else:
        schedule.failure_count += 1
        delay = min(settings.ingestion_interval_hours * 3600, settings.ingestion_retry_backoff_seconds * (2 ** min(schedule.failure_count, 8)))
        schedule.next_run_at = now + timedelta(seconds=delay)


def _get_schedule(db: Session, source_name: str) -> IngestionSchedule:
    schedule = db.scalar(select(IngestionSchedule).where(IngestionSchedule.source_name == source_name))
    if not schedule:
        schedule = IngestionSchedule(source_name=source_name, next_run_at=utcnow())
        db.add(schedule)
        db.flush()
    return schedule


async def _fetch_with_retries(adapter: SourceAdapter) -> tuple[list[dict], bool, str | None]:
    last_error: str | None = None
    for attempt in range(settings.ingestion_max_retries):
        try:
            raw, complete = await adapter.fetch()
            return raw, complete, None
        except Exception as exc:
            last_error = str(exc)
            if attempt + 1 < settings.ingestion_max_retries:
                await asyncio.sleep(settings.ingestion_retry_backoff_seconds * (2 ** attempt))
    return [], False, last_error


def _apply_snapshot(db: Session, source_name: str, adapter: SourceAdapter, raw_jobs: list[dict], complete: bool) -> tuple[int, int, int, int]:
    normalized = _deduplicate(adapter.normalize(raw) for raw in raw_jobs if raw)
    seen_ids = {item["source_job_id"] for item in normalized}
    inserted = updated = deactivated = 0
    for item in normalized:
        text = embedding_text(title=item["title"], company_name=item["company_name"], description=item["description"], required_skills=item.get("required_skills"), location=item.get("location"))
        job = db.scalar(select(Job).where(Job.source_name == source_name, Job.source_job_id == item["source_job_id"]))
        current_embedding_hash = embedding_hash(text)
        content_changed = not job or job.content_hash != item["content_hash"] or job.embedding_hash != current_embedding_hash
        if job:
            for key, value in item.items():
                setattr(job, key, value)
            job.last_seen_at = utcnow()
            job.active = True
            if content_changed:
                job.embedding_vector = embed_text(text)
                job.embedding_hash = current_embedding_hash
            updated += 1
        else:
            job = Job(**item, last_seen_at=utcnow(), embedding_vector=embed_text(text), embedding_hash=current_embedding_hash, active=True)
            db.add(job)
            inserted += 1
    # Never deactivate on an empty or partial snapshot. A complete, non-empty snapshot
    # is the only authority for stale-source deactivation.
    if complete and seen_ids:
        active_jobs = db.scalars(select(Job).where(Job.source_name == source_name, Job.active.is_(True))).all()
        for job in active_jobs:
            if job.source_job_id not in seen_ids:
                job.active = False
                deactivated += 1
    return len(raw_jobs), inserted, updated, deactivated


async def ingest_source(db: Session, source_name: str) -> dict:
    adapter = ADAPTERS[source_name]
    schedule = _get_schedule(db, source_name)
    run = IngestionRun(source_name=source_name, status="running")
    db.add(run)
    db.commit()
    try:
        raw_jobs, complete, error = await _fetch_with_retries(adapter)
        if error:
            raise RuntimeError(error)
        counts = _apply_snapshot(db, source_name, adapter, raw_jobs, complete)
        run.status = "completed"
        run.fetched_count, run.inserted_count, run.updated_count, run.deactivated_count = counts
        run.completed_at = utcnow()
        _schedule_after(schedule, success=True)
        db.commit()
        return {"source": source_name, "status": "completed", "fetched": counts[0], "inserted": counts[1], "updated": counts[2], "deactivated": counts[3], "error": None}
    except Exception as exc:
        db.rollback()
        run = db.get(IngestionRun, run.id) or IngestionRun(source_name=source_name)
        run.status = "failed"
        run.error_message = str(exc)[:500]
        run.completed_at = utcnow()
        schedule = _get_schedule(db, source_name)
        _schedule_after(schedule, success=False)
        db.add(run)
        db.commit()
        return {"source": source_name, "status": "failed", "fetched": 0, "inserted": 0, "updated": 0, "deactivated": 0, "error": str(exc)[:200]}


async def ingest_all_sources(db: Session) -> list[dict]:
    results = []
    for source_name in ADAPTERS:
        results.append(await ingest_source(db, source_name))
    return results
