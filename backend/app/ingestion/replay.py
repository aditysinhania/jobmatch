"""Rebuild jobs from stored responses. Makes no network request and never retires a listing."""
from __future__ import annotations

from datetime import timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.db import IngestionRun, Job, utcnow
from backend.app.ingestion import capture, history, service
from backend.app.ingestion.locks import source_lock
from backend.app.ingestion.registry import ADAPTERS
from backend.app.ingestion.validation import sanitize, validate


def _aware(value):
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def replay(db: Session, run_id: int, apply: bool = False) -> dict:
    """Dry run unless `apply`. A stored job seen after the replayed run is left alone."""
    original = db.get(IngestionRun, run_id)
    if original is None:
        raise ValueError(f"no run {run_id}")
    if apply and original.status in {"rejected", "replayed", "running"}:
        raise ValueError(f"a {original.status} run cannot be applied")
    adapter = ADAPTERS.get(original.source_name)
    if adapter is None:
        raise ValueError(f"source {original.source_name} is not enabled")
    pages = capture.stored_pages(db, run_id)
    if not pages:
        raise ValueError(f"run {run_id} has no stored responses")
    fetched = adapter.records_from([(page.url, page.body) for page in pages])
    with source_lock(db.get_bind(), original.source_name) as acquired:
        if not acquired:
            raise ValueError("an ingestion run for this source is in progress; try again shortly")
        result = {"run": run_id, "source": original.source_name, "pages": len(pages), "records": len(fetched.records),
                  "rejected": 0, "new": 0, "changed": 0, "unchanged": 0, "newer_in_database": 0, "applied": apply}
        existing = {job.source_job_id: job for job in db.scalars(select(Job).where(Job.source_name == original.source_name))}
        record = None
        if apply:
            record = IngestionRun(source_name=original.source_name, status="replayed", replay_of_run_id=run_id,
                                  fetched_count=len(fetched.records))
            db.add(record)
            db.flush()
        cutoff = _aware(original.completed_at) or utcnow()
        done: set[str] = set()
        for raw in fetched.records:
            identity = sanitize(adapter.identity(raw)) if isinstance(raw, dict) else ""
            if identity in done:
                continue
            try:
                item = validate(adapter.normalize(raw))[0] if identity else None
            except Exception:
                item = None
            if item is None:
                result["rejected"] += 1
                continue
            done.add(identity)
            job = existing.get(identity)
            if job is None:
                result["new"] += 1
                if apply:
                    job = service.new_job(item, _aware(original.started_at))
                    db.add(job)
                    db.flush()
                    history.record(db, job, "created", record.id)
            elif not job.active or _aware(job.last_seen_at) > cutoff:
                result["newer_in_database"] += 1
            elif job.content_hash != item["content_hash"] or history.extra_changes(job, item.get("source_extra")):
                result["changed"] += 1
                if apply:
                    if item["publication_date"] is None:
                        item["publication_date"] = job.publication_date
                    service._change(db, job, item, record.id)
            else:
                result["unchanged"] += 1
        if apply:
            record.completed_at = utcnow()
            record.inserted_count, record.updated_count = result["new"], result["changed"]
            record.unchanged_count, record.rejected_count = result["unchanged"], result["rejected"]
            db.commit()
            service.embed_pending(db, original.source_name)
    return result
