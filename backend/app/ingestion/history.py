"""Job versions: one row per real change, none for unchanged listings."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from backend.app.database.db import Job, JobVersion
from backend.app.ingestion.sources import HASHED_FIELDS


def snapshot(job: Job) -> dict:
    values = {name: getattr(job, name) for name in HASHED_FIELDS}
    # Versions track what the source said, not how we normalized it.
    values.update((job.source_fields or {}).get("observed") or {})
    extra = (job.source_fields or {}).get("extra")
    if extra:
        values["source_extra"] = extra
    date: datetime | None = values["publication_date"]
    if date is not None:
        values["publication_date"] = (date if date.tzinfo else date.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    return values


def extra_changes(job: Job, extra: dict | None) -> list[str]:
    """Changes in source details that the content hash does not cover (pay, workplace, job types).

    Only values seen before are compared: the first time a detail is recorded is not a change.
    """
    old = (job.source_fields or {}).get("extra")
    if old is None or extra is None:
        return []

    def comparable(value):
        return sorted(value, key=str) if isinstance(value, list) else value  # order carries no meaning

    return [f"source.{key}" for key in sorted(extra) if key in old and comparable(old[key]) != comparable(extra[key])]


def ensure_baseline(db: Session, job: Job) -> None:
    """Jobs stored before versioning get their prior state recorded before their first change."""
    if not db.scalar(select(exists().where(JobVersion.job_id == job.id))):
        db.add(JobVersion(job_id=job.id, change="baseline", content_hash=job.content_hash or "", changed_fields=[], snapshot=snapshot(job)))


def record(db: Session, job: Job, change: str, run_id: int | None, changed: list[str] | None = None) -> None:
    db.add(JobVersion(job_id=job.id, run_id=run_id, change=change, content_hash=job.content_hash or "",
                      changed_fields=changed or [], snapshot=snapshot(job)))
