"""Retiring listings that left a source's feed, with an audit trail.

Absence does not prove a job is closed. A listing is only retired after repeated verified
observations; large batches wait for approval; every batch can be reverted.
"""
from __future__ import annotations

from datetime import timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.app.core.config import settings
from backend.app.database.db import IngestionRun, Job, ReconciliationBatch, ReconciliationItem, utcnow
from backend.app.ingestion import history
from backend.app.ingestion.locks import source_lock


def recent_sizes(db: Session, source_name: str, run_id: int | None) -> list[int]:
    """Listing counts of the previous verified snapshots."""
    stmt = select(IngestionRun.unique_count).where(
        IngestionRun.source_name == source_name, IngestionRun.snapshot_verified.is_(True), IngestionRun.unique_count.is_not(None))
    if run_id:
        stmt = stmt.where(IngestionRun.id != run_id)
    window = max(1, settings.ingestion_missed_snapshots_before_deactivation - 1)
    return list(db.scalars(stmt.order_by(IngestionRun.id.desc()).limit(window)))


def present(job: Job) -> None:
    """The source still lists it: any absence streak is over."""
    job.missed_snapshots = 0
    job.missing_since = None


def _overruled(db: Session, jobs: list[Job]) -> bool:
    """Did an operator reject or revert retiring any of these since it was last seen?"""
    decided = dict(db.execute(
        select(ReconciliationItem.job_id, func.max(ReconciliationBatch.decided_at))
        .join(ReconciliationBatch, ReconciliationBatch.id == ReconciliationItem.batch_id)
        .where(ReconciliationBatch.status.in_(["rejected", "reverted"]), ReconciliationItem.job_id.in_([j.id for j in jobs]))
        .group_by(ReconciliationItem.job_id)).all())
    return any(job.id in decided and _aware(decided[job.id]) > _aware(job.last_seen_at) for job in jobs)


def _aware(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def reconcile(db: Session, source_name: str, run_id: int | None, unseen: list[Job], active_before: int) -> tuple[int, int]:
    """Count one absence for each unseen job. Returns (deactivated, proposed)."""
    now = utcnow()
    min_age = timedelta(hours=settings.ingestion_min_absence_hours)
    eligible = []
    for job in unseen:
        job.missed_snapshots += 1
        flag_modified(job, "updated_at")  # an absence is not a content change
        job.missing_since = job.missing_since or now
        # Both enough observations and enough time between the first and this one.
        if job.missed_snapshots >= settings.ingestion_missed_snapshots_before_deactivation and now - _aware(job.missing_since) >= min_age:
            eligible.append(job)
    # A newer proposal replaces any that is still waiting.
    db.execute(update(ReconciliationBatch).where(ReconciliationBatch.source_name == source_name, ReconciliationBatch.status == "pending")
               .values(status="superseded", decided_at=now))
    if not eligible:
        return 0, 0
    limit = max(settings.ingestion_approval_min_jobs, active_before * settings.ingestion_approval_fraction)
    automatic = len(eligible) <= limit and not _overruled(db, eligible)
    batch = ReconciliationBatch(run_id=run_id or 0, source_name=source_name, status="applied" if automatic else "pending",
                                automatic=automatic, job_count=len(eligible), active_before=active_before,
                                decided_at=now if automatic else None)
    db.add(batch)
    db.flush()
    for job in eligible:
        db.add(ReconciliationItem(batch_id=batch.id, job_id=job.id, missed_snapshots=job.missed_snapshots,
                                  last_seen_at=job.last_seen_at, deactivated=automatic))
        if automatic:
            _set_active(db, job, False, run_id)
    return (len(eligible), 0) if automatic else (0, len(eligible))


def _set_active(db: Session, job: Job, active: bool, run_id: int | None) -> None:
    history.ensure_baseline(db, job)
    job.active = active
    history.record(db, job, "reactivated" if active else "deactivated", run_id, ["active"])


def decide(db: Session, batch_id: int, action: str) -> int:
    """apply or reject a pending batch, or revert an applied one. Returns the jobs affected."""
    batch = db.get(ReconciliationBatch, batch_id)
    if batch is None:
        raise ValueError(f"no batch {batch_id}")
    required = "applied" if action == "revert" else "pending"
    with source_lock(db.get_bind(), batch.source_name) as acquired:
        if not acquired:
            raise ValueError("an ingestion run for this source is in progress; try again shortly")
        db.refresh(batch)
        if action not in {"apply", "reject", "revert"} or batch.status != required:
            raise ValueError(f"cannot {action} a batch that is {batch.status}")
        rows = db.execute(select(ReconciliationItem, Job).join(Job, Job.id == ReconciliationItem.job_id)
                          .where(ReconciliationItem.batch_id == batch_id)).all()
        affected = 0
        for item, job in rows:
            if action == "apply":
                # Skip anything seen again since the proposal (its absence count was reset).
                if job.active and job.missed_snapshots >= item.missed_snapshots:
                    _set_active(db, job, False, batch.run_id)
                    item.deactivated = True
                    affected += 1
                continue
            present(job)
            if action == "revert" and item.deactivated and not job.active:
                _set_active(db, job, True, batch.run_id)
                affected += 1
        batch.status = {"apply": "applied", "reject": "rejected", "revert": "reverted"}[action]
        batch.decided_at = utcnow()
        db.commit()
    return affected
