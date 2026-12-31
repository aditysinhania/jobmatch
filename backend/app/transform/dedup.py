"""The same opening listed by two sources. Exact evidence only; rows are marked, never removed."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from urllib.parse import parse_qsl, urlencode, urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.app.database.db import Job
from backend.app.transform import location

_SUFFIXES = {"gmbh", "ag", "se", "kg", "co", "inc", "llc", "ltd", "limited", "pvt", "private", "corp", "corporation", "bv", "sa", "plc"}
_GENDER = re.compile(r"\((\s*[mwfdx]\s*[/|*,]?)+\s*\)|\(all genders\)", re.I)
_TRACKING = re.compile(r"^(utm_.*|ref|source|src|gh_src|lever-source|lever-origin)$", re.I)
# Employer job boards are the closest to the original posting.
_PREFERENCE = ("lever:", "greenhouse:", "ashby:")


def _words(value: str) -> list[str]:
    return re.findall(r"[\w+#]+", unicodedata.normalize("NFKC", value or "").casefold())


def company_key(value: str) -> str:
    words = _words(value)
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    key = " ".join(words)
    return "" if key == "unknown company" else key


def title_key(value: str) -> str:
    return " ".join(_words(_GENDER.sub(" ", value or "")))


def place_key(job: Job) -> str:
    city = job.city or location.parse(job.location)["city"]
    if city:
        return city.casefold()
    text = " ".join(_words(job.location or ""))
    return "" if text in {"unknown", "remote"} else text


def url_key(value: str) -> str:
    parts = urlsplit(value or "")
    if not parts.netloc or parts.path.strip("/") == "":
        return ""  # a home page identifies no particular opening
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.match(k)))
    return f"{parts.netloc.lower().removeprefix('www.')}{parts.path.rstrip('/')}{'?' + query if query else ''}"


def find(db: Session, apply: bool = False) -> dict:
    """Group active jobs from different sources. With `apply`, set `canonical_job_id` (recomputed each time)."""
    jobs = list(db.scalars(select(Job).where(Job.active.is_(True)).order_by(Job.id)))
    groups: dict[tuple, list[Job]] = defaultdict(list)
    same_title: dict[tuple, set[str]] = defaultdict(set)
    for job in jobs:
        url = url_key(job.application_url)
        if url:
            groups[("url", url)].append(job)
        company, title, place = company_key(job.company_name), title_key(job.title), place_key(job)
        if company and title:
            same_title[(company, title)].add(job.source_name)
            if place:
                groups[("company_title_location", company, title, place)].append(job)
    marked: dict[int, tuple[int, str]] = {}
    for key, members in sorted(groups.items(), key=lambda g: (g[0][0] != "url", g[0])):
        if len({job.source_name for job in members}) < 2:
            continue
        ordered = sorted(members, key=lambda j: (not j.source_name.startswith(_PREFERENCE), j.id))
        first = ordered[0]
        for job in ordered[1:]:
            if job.source_name != first.source_name and job.id not in marked and first.id not in marked:
                marked[job.id] = (first.id, key[0])
    # A canonical job must not itself be a duplicate. Preference order is total, so this ends.
    for job_id, (canonical, basis) in list(marked.items()):
        while canonical in marked:
            canonical = marked[canonical][0]
        marked[job_id] = (canonical, basis)
    by_id = {job.id: job for job in jobs}
    marked = {d: (c, b) for d, (c, b) in marked.items() if by_id[d].source_name != by_id[c].source_name}
    pairs = Counter(" / ".join(sorted([by_id[d].source_name, by_id[c].source_name])) for d, (c, _) in marked.items())
    if apply:
        for job in db.scalars(select(Job).where((Job.canonical_job_id.is_not(None)) | (Job.id.in_(list(marked))))):
            canonical, basis = marked.get(job.id, (None, None))
            if (job.canonical_job_id, job.duplicate_basis) != (canonical, basis):
                job.canonical_job_id, job.duplicate_basis = canonical, basis
                flag_modified(job, "updated_at")
        db.commit()
    within = sum(len(m) - 1 for k, m in groups.items() if k[0] != "url" and len({j.source_name for j in m}) == 1 and len(m) > 1)
    return {"active_jobs": len(jobs), "cross_source_duplicates": len(marked), "by_source_pair": dict(pairs),
            "by_evidence": dict(Counter(basis for _, basis in marked.values())),
            # Reported, not marked: a shared company and title is often a different office.
            "same_company_and_title_across_sources": sum(len(s) > 1 for s in same_title.values()),
            "repeats_within_one_source": within, "applied": apply,
            "examples": [{"duplicate": d, "canonical": c, "basis": b} for d, (c, b) in list(marked.items())[:10]]}
