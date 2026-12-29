"""Dashboard numbers, all computed from stored data."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.database.db import CandidateProfile, IngestionRun, IngestionSchedule, Job, SavedJob, utcnow
from backend.app.ingestion.registry import ADAPTERS
from backend.app.services.fit import skill_fit

COMPLETENESS = {"technical_skills": "Technical skills", "preferred_roles": "Preferred roles",
                "preferred_experience_levels": "Experience level", "preferred_locations": "Preferred locations",
                "degree": "Degree", "graduation_year": "Graduation year", "work_experience": "Experience",
                "career_interests": "Career interests"}


def _utc(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=timezone.utc)


def source_health(db: Session) -> list[dict]:
    sources = []
    for name, adapter in ADAPTERS.items():
        run = db.scalar(select(IngestionRun).where(IngestionRun.source_name == name, IngestionRun.status != "running",
                                                   IngestionRun.replay_of_run_id.is_(None))
                        .order_by(IngestionRun.id.desc()).limit(1))
        schedule = db.scalar(select(IngestionSchedule).where(IngestionSchedule.source_name == name))
        success = _utc(schedule.last_success_at) if schedule else None
        interval = timedelta(hours=max(settings.ingestion_interval_hours, adapter.min_interval_hours))
        if run is None:
            health = "never_run"
        elif run.status != "completed":
            health = "degraded"
        elif success is None or utcnow() - success > 2 * interval:
            health = "stale"
        else:
            health = "healthy"
        active = db.scalar(select(func.count()).select_from(Job).where(Job.source_name == name, Job.active.is_(True)))
        # Error text stays in the database and logs; it is not for end users.
        sources.append({"name": name, "health": health, "active_jobs": active, "last_status": run.status if run else None,
                        "last_run_at": _utc(run.completed_at) if run else None, "last_success_at": success})
    return sources


def profile_completeness(profile: CandidateProfile) -> dict:
    missing = [label for name, label in COMPLETENESS.items() if not getattr(profile, name)]
    return {"percent": round(100 * (1 - len(missing) / len(COMPLETENESS))), "missing": missing}


def skill_gaps(profile: CandidateProfile, jobs: list[Job]) -> list[dict]:
    counts = Counter(skill for job in jobs for skill in skill_fit(profile, job)[1])
    return [{"skill": skill, "jobs": count} for skill, count in counts.most_common(5)]


def dashboard(db: Session, profile: CandidateProfile, session_id: str, recommended: list[Job]) -> dict:
    week_ago = utcnow() - timedelta(days=7)
    count = lambda *where: db.scalar(select(func.count()).select_from(Job).where(Job.active.is_(True), *where))
    return {
        "active_jobs": count(),
        "added_last_7_days": count(Job.created_at >= week_ago),
        "saved_jobs": db.scalar(select(func.count()).select_from(SavedJob).where(SavedJob.session_id == session_id)),
        "profile": profile_completeness(profile),
        "sources": source_health(db),
        "skill_gaps": skill_gaps(profile, recommended),
        "recommendations_analysed": len(recommended),
    }
