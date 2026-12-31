"""Data quality by source and field: stored values ("before") against current rules ("after")."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.skills import extract_skills
from backend.app.database.db import Job
from backend.app.transform import dedup, pipeline
from backend.app.transform.reprocess import extra_for, raw_extras

FIELDS = ("title", "company_name", "description", "location", "country", "city", "experience_level", "work_mode",
          "employment_type", "salary", "source_tags", "recognised_skills", "publication_date")
_HTML = re.compile(r"<[a-zA-Z/][^>]*>|&[a-z]+;|&#\d+;")


def _view(job: Job, derived: dict | None) -> dict:
    get = (lambda n: derived[n]) if derived else (lambda n: getattr(job, n))
    skills = get("skills")
    return {
        "title": job.title, "company_name": None if job.company_name == "Unknown company" else job.company_name,
        "description": get("description_text") if get("description_text") is not None else job.description,
        "location": None if job.location == "Unknown" else job.location, "country": get("country"), "city": get("city"),
        "experience_level": get("experience_level"), "work_mode": get("work_mode"), "employment_type": get("employment_type"),
        "salary": get("salary_min") or get("salary_max"),
        # Tags are whatever the source sent ("Sales", "Engineering"); they are never changed.
        # Recognised skills are names from our catalog, counted the same way on both sides.
        "source_tags": job.required_skills,
        "recognised_skills": ([s for group in skills.values() for s in group] if skills
                              else extract_skills(", ".join(job.required_skills or []))),
        "publication_date": job.publication_date,
        "salary_bounds": (get("salary_min"), get("salary_max")),
    }


def _measure(views: list[tuple[Job, dict]], now: datetime) -> dict:
    total = len(views)
    percent = lambda n: round(100 * n / total, 1) if total else 0.0
    aware = lambda d: d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)
    identities = Counter((dedup.company_key(j.company_name), dedup.title_key(j.title), dedup.place_key(j)) for j, _ in views)
    return {
        "jobs": total,
        "completeness": {f: percent(sum(v[f] not in (None, "", "unknown", []) for _, v in views)) for f in FIELDS},
        "validity": {
            "application_url_http": percent(sum(j.application_url.startswith(("http://", "https://")) for j, _ in views)),
            "publication_date_not_future": percent(sum(not v["publication_date"] or aware(v["publication_date"]) <= now + timedelta(days=1) for _, v in views)),
            "salary_bounds_ordered": percent(sum(None in v["salary_bounds"] or v["salary_bounds"][0] <= v["salary_bounds"][1] for _, v in views)),
        },
        "uniqueness": {"distinct_company_title_location": percent(len(identities))},
        "freshness": {
            "seen_in_last_24h": percent(sum(aware(j.last_seen_at) >= now - timedelta(days=1) for j, _ in views)),
            "published_in_last_30d": percent(sum(bool(v["publication_date"]) and aware(v["publication_date"]) >= now - timedelta(days=30) for _, v in views)),
        },
        "consistency": {
            "description_free_of_markup": percent(sum(not _HTML.search(v["description"] or "") for _, v in views)),
            "senior_titles_not_labelled_junior": percent(sum(not (re.search(r"\bsenior\b", j.title, re.I) and v["experience_level"] in {"entry", "internship"}
                                                                  and "(" not in j.title) for j, v in views)),
            "country_matches_city": percent(sum(not (v["city"] and not v["country"]) for _, v in views)),
        },
    }


def report(db: Session) -> dict:
    """Active jobs only. Writes nothing."""
    now = datetime.now(timezone.utc)
    before, after = defaultdict(list), defaultdict(list)
    extras: dict[str, dict] = {}
    for job in db.scalars(select(Job).where(Job.active.is_(True))):
        if job.source_name not in extras:
            extras[job.source_name] = raw_extras(db, job.source_name)
        derived = pipeline.derive(job, extra_for(job, extras[job.source_name]))
        for key in (job.source_name, "all"):
            before[key].append((job, _view(job, None)))
            after[key].append((job, _view(job, derived)))
    return {name: {"before": _measure(before[name], now), "after": _measure(after[name], now)} for name in sorted(before)}


def audit(db: Session, examples: int = 15) -> dict:
    """Evidence behind the changes reprocessing would make to active jobs. Writes nothing."""
    remote = {"changed_from_remote": Counter(), "source_flag_true_but_not_remote": Counter(), "examples": []}
    employment: Counter = Counter()
    tags: Counter = Counter()
    skills = Counter()
    extras: dict[str, dict] = {}
    for job in db.scalars(select(Job).where(Job.active.is_(True)).order_by(Job.id)):
        if job.source_name not in extras:
            extras[job.source_name] = raw_extras(db, job.source_name)
        extra = extra_for(job, extras[job.source_name])
        derived = pipeline.derive(job, extra)
        known = derived["source_fields"].get("extra")
        flagged = bool(known) and (bool(known.get("remote")) or str(known.get("workplace") or "").lower() == "remote")
        stored, mode = derived["source_fields"]["observed"]["work_mode"], derived["work_mode"]
        if flagged and mode != "remote":
            remote["source_flag_true_but_not_remote"][mode] += 1
        if stored == "remote" and mode != "remote":
            flag = "no source record" if known is None else "true" if flagged else "not set"
            remote["changed_from_remote"][f"{job.source_name}: to {mode}, source flag {flag}"] += 1
            text = derived["description_text"]
            found = re.search(r"remot|home[- ]?office|work from home", text, re.I)
            if mode == "unknown" and len(remote["examples"]) < examples:
                snippet = text[max(0, found.start() - 80): found.end() + 80].replace("\n", " ") if found else ""
                remote["examples"].append({"id": job.id, "title": job.title, "location": job.location, "text": snippet})
        employment[f"{derived['source_fields']['observed']['employment_type']} -> {derived['employment_type']}"] += 1
        recognised = any(derived["skills"].values())
        skills["with_source_tags"] += bool(job.required_skills)
        skills["with_recognised_skill"] += recognised
        if not recognised:
            tags.update(job.required_skills or [])
    return {"work_mode": {**remote, "changed_from_remote": dict(remote["changed_from_remote"]),
                          "source_flag_true_but_not_remote": dict(remote["source_flag_true_but_not_remote"])},
            "employment_type": dict(employment.most_common()),
            "skills": {**skills, "top_tags_on_jobs_without_a_recognised_skill": dict(tags.most_common(40))}}


def as_markdown(result: dict) -> str:
    lines = ["# Data quality (active jobs, % of rows)"]
    for source, pair in result.items():
        lines += ["", f"## {source} ({pair['after']['jobs']} jobs)", "", "| Dimension | Measure | Stored | With current rules |", "|---|---|---|---|"]
        for dimension in ("completeness", "validity", "uniqueness", "freshness", "consistency"):
            for measure, value in pair["after"][dimension].items():
                lines.append(f"| {dimension} | {measure} | {pair['before'][dimension][measure]} | {value} |")
    return "\n".join(lines) + "\n"
