"""Apply the current rules to stored jobs, using stored raw responses for source-only details."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.db import IngestionRun, Job, JobTransform, RawPage
from backend.app.ingestion import capture, service
from backend.app.ingestion.locks import source_lock
from backend.app.ingestion.registry import ADAPTERS
from backend.app.ingestion.validation import sanitize, validate
from backend.app.retrieval.embeddings import embedding_hash, embedding_text
from backend.app.transform import pipeline

RUNS_SEARCHED = 10
AUDITED = tuple(name for name in pipeline.DERIVED if name not in {"description_text", "source_fields"})


def raw_extras(db: Session, source_name: str) -> dict[tuple[str, str], dict]:
    """Source-only details per (listing, content hash) from the newest accepted responses."""
    adapter = ADAPTERS.get(source_name)
    found: dict[tuple[str, str], dict] = {}
    if adapter is None:
        return found
    runs = db.scalars(select(IngestionRun.id).where(
        IngestionRun.source_name == source_name, IngestionRun.status.in_(("completed", "partial")),
        IngestionRun.id.in_(select(RawPage.run_id).where(RawPage.source_name == source_name)))
        .order_by(IngestionRun.id.desc()).limit(RUNS_SEARCHED))
    for run_id in list(runs):
        try:
            pages = capture.stored_pages(db, run_id)
        except ValueError:
            continue
        for raw in adapter.records_from([(p.url, p.body) for p in pages]).records:
            try:
                identity = sanitize(adapter.identity(raw))
                item, _ = validate(adapter.normalize(raw))
                if identity and item:
                    found.setdefault((identity, item["content_hash"]), item.get("source_extra") or {})
            except Exception:
                continue
    return found


def extra_for(job: Job, extras: dict[tuple[str, str], dict]) -> dict | None:
    """The raw-page details to derive with, or None to use what is stored on the job.

    What ingestion stored is newer than any raw page; raw pages only fill gaps, and only when
    they describe the same listing state.
    """
    if (job.source_fields or {}).get("extra") is not None:
        return None
    return extras.get((job.source_job_id, job.content_hash))


def reprocess(db: Session, source: str | None = None, apply: bool = False) -> dict:
    """Dry run unless `apply`."""
    report = {"applied": apply, "version": pipeline.TRANSFORM_VERSION, "jobs": 0, "changed_jobs": 0, "failed": 0,
              "embeddings_to_regenerate": 0, "fields": Counter(), "transitions": Counter(), "skipped_sources": [], "examples": []}
    names = [source] if source else list(db.scalars(select(Job.source_name).distinct().order_by(Job.source_name)))
    for name in names:
        with source_lock(db.get_bind(), name) as acquired:
            if not acquired:
                report["skipped_sources"].append(name)
                continue
            extras = raw_extras(db, name)
            ids = list(db.scalars(select(Job.id).where(Job.source_name == name).order_by(Job.id)))
            for start in range(0, len(ids), 500):
                for job in db.scalars(select(Job).where(Job.id.in_(ids[start:start + 500])).order_by(Job.id)):
                    _one(db, job, extra_for(job, extras), apply, report)
                if apply:
                    db.commit()
                db.expunge_all()
        if apply:
            service.embed_pending(db, name)
    return {**report, "fields": dict(report["fields"]), "transitions": dict(report["transitions"].most_common(20))}


def _one(db: Session, job: Job, extra: dict | None, apply: bool, report: dict) -> None:
    report["jobs"] += 1
    try:
        values = pipeline.derive(job, extra)
    except Exception:
        report["failed"] += 1
        return
    changed = pipeline.changes(job, values)
    if not changed:
        return
    report["changed_jobs"] += 1
    audit = {}
    for name in AUDITED:
        if name in changed:
            report["fields"][name] += 1
            audit[name] = [getattr(job, name), changed[name]]
    for name in pipeline.OBSERVED:
        if name in audit:
            report["transitions"][f"{name}: {audit[name][0]} -> {audit[name][1]}"] += 1
    if len(report["examples"]) < 5 and any(name in audit for name in pipeline.OBSERVED):
        report["examples"].append({"id": job.id, "title": job.title, **{n: audit[n] for n in pipeline.OBSERVED if n in audit}})
    text = embedding_text(title=job.title, company_name=job.company_name, description=values["description_text"] or job.description,
                          required_skills=job.required_skills, location=job.location)
    if job.active and embedding_hash(text) != job.embedding_hash:
        report["embeddings_to_regenerate"] += 1
    if apply:
        pipeline.write(job, changed)
        if audit:
            db.add(JobTransform(job_id=job.id, version=pipeline.TRANSFORM_VERSION, changes=audit))


def restore(db: Session) -> int:
    count = 0
    for job in db.scalars(select(Job).where(Job.transform_version > 0)):
        count += pipeline.restore(job)
    db.commit()
    return count
