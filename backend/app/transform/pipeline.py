"""Versioned normalization of stored jobs.

Source values are never overwritten without being kept: `description`, `location`, `salary_range`
and `required_skills` stay as received, and the source's level, work mode and employment type are
preserved in `source_fields["observed"]`. Everything here is a pure function of those, so running it
again changes nothing. It never counts as seeing a listing.
"""
from __future__ import annotations

import logging

from sqlalchemy.orm.attributes import flag_modified

from backend.app.core.skills import extract_skills, split_skills
from backend.app.database.db import Job
from backend.app.services.text import to_readable_text
from backend.app.transform import classify, location, salary

logger = logging.getLogger(__name__)

# Raise when a rule changes; `reprocess` then has work to do.
TRANSFORM_VERSION = 1
OBSERVED = ("experience_level", "work_mode", "employment_type")
DERIVED = ("description_text", "country", "region", "city", "eligibility", *OBSERVED, "skills", "salary_min", "salary_max",
           "salary_currency", "salary_period", "classification", "source_fields", "transform_version")


def derive(job: Job, extra: dict | None = None) -> dict:
    """New values for DERIVED. Does not modify the job."""
    fields = job.source_fields or {}
    observed = fields.get("observed") or {name: getattr(job, name) for name in OBSERVED}
    # Keep what is already known about the source record if no fresher copy is available.
    extra = extra if extra is not None else fields.get("extra")
    known = extra or {}
    text = to_readable_text(job.description)
    title = job.title or ""
    tags = [*(known.get("job_types") or []), *([known["commitment"]] if known.get("commitment") else [])]
    level, level_basis, graduate = classify.level(title, text, tags)
    source_type = observed.get("employment_type")
    stated_type = [source_type] if source_type and source_type != "unknown" else []
    kind, type_basis = classify.employment(title, [*stated_type, *tags], level)
    mode, mode_basis = classify.work_mode(
        title, job.location or "", text, stated=known.get("workplace"), remote_flag=bool(known.get("remote")),
        remote_board=job.source_name == "remotive")
    # Without the source record, an earlier remote or hybrid label may rest on a flag we no longer have.
    if extra is None and (mode == "unknown" or mode_basis == "description") and observed.get("work_mode") in {"remote", "hybrid"}:
        mode, mode_basis = observed["work_mode"], "earlier source value"
    pay = salary.from_structured(known["salary"]) if isinstance(known.get("salary"), dict) else dict(salary.EMPTY)
    if pay["salary_min"] is None and pay["salary_max"] is None:
        pay = salary.parse(job.salary_range)
    if pay["salary_min"] is None and pay["salary_max"] is None:
        pay = salary.from_description(text)
    tag_text = ", ".join(job.required_skills or [])
    return {
        "description_text": text,
        **location.parse(job.location, is_eligibility=job.source_name == "remotive"),
        "experience_level": level, "work_mode": mode, "employment_type": kind,
        "skills": {**split_skills(text), "source_tags": extract_skills(tag_text)},
        **pay,
        "classification": {"level": level_basis, "employment": type_basis, "work_mode": mode_basis, "graduate": graduate},
        "source_fields": {"observed": observed, **({"extra": extra} if extra is not None else {})},
        "transform_version": TRANSFORM_VERSION,
    }


def changes(job: Job, values: dict) -> dict:
    return {name: values[name] for name in DERIVED if getattr(job, name) != values[name]}


def write(job: Job, changed: dict) -> None:
    for name, value in changed.items():
        setattr(job, name, value)
    if job.id is not None:
        flag_modified(job, "updated_at")  # normalization is not a source change


def transform(job: Job, extra: dict | None = None) -> None:
    """Used during ingestion: a rule failure must not lose the record."""
    try:
        write(job, changes(job, derive(job, extra)))
    except Exception:
        logger.exception("transformation failed for %s %s", job.source_name, job.source_job_id)


def restore(job: Job) -> bool:
    """Undo normalization on one job."""
    fields = job.source_fields or {}
    observed = fields.get("observed")
    if not observed:
        return False
    write(job, {**observed, **{name: None for name in DERIVED if name not in OBSERVED}, "transform_version": 0,
                # Raw pages expire, so keep what the source said beyond the stored columns.
                "source_fields": {"extra": fields["extra"]} if "extra" in fields else None})
    return True
