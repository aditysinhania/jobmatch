"""Job versions: one row per real change, none for unchanged listings."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from backend.app.database.db import Job, JobVersion
from backend.app.ingestion.sources import HASHED_FIELDS


def snapshot(job: Job) -> dict:
    values = {name: getattr(job, name) for name in HASHED_FIELDS}
    date: datetime | None = values["publication_date"]
    if date is not None:
        values["publication_date"] = (date if date.tzinfo else date.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    return values


def ensure_baseline(db: Session, job: Job) -> None:
    """Jobs stored before versioning get their prior state recorded before their first change."""
    if not db.scalar(select(exists().where(JobVersion.job_id == job.id))):
        db.add(JobVersion(job_id=job.id, change="baseline", content_hash=job.content_hash or "", changed_fields=[], snapshot=snapshot(job)))


def record(db: Session, job: Job, change: str, run_id: int | None, changed: list[str] | None = None) -> None:
    db.add(JobVersion(job_id=job.id, run_id=run_id, change=change, content_hash=job.content_hash or "",
                      changed_fields=changed or [], snapshot=snapshot(job)))
