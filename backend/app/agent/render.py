"""Job answers are written from database rows, never from model prose.

This keeps the text and the job cards identical and makes every claim about the candidate checkable.
"""
from __future__ import annotations

import re
from collections import Counter

from backend.app.core.skills import extract_skills
from backend.app.services.fit import has_skill, skill_fit

_SKILL_QUESTION = re.compile(r"\b(skills?|missing|gaps?|learn|do i know|have i|am i (good|qualified|ready))\b", re.I)
_SAVE_CLAIM = re.compile(r"\b(saved|bookmarked|added .{0,40}to your (saved|shortlist))\b", re.I)


def is_skill_question(message: str) -> bool:
    return bool(_SKILL_QUESTION.search(message))


def claims_a_save(answer: str) -> bool:
    return bool(_SAVE_CLAIM.search(answer))


def _escape(value: str) -> str:
    """Listing text must not be read as Markdown or HTML."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join((value or "").split()))


def _level(job) -> str:
    # Before normalization "mid" only meant that no level was found.
    labels = {"internship": "internship", "entry": "entry level", "senior": "senior"}
    if job.transform_version:
        labels["mid"] = "mid level"
    return labels.get(job.experience_level, "not stated")


def _job_block(number: int, job, profile) -> str:
    matched, missing = skill_fit(profile, job)
    lines = [f"{number}. **{_escape(job.title)}**, {_escape(job.company_name)} (#{job.id})",
             f"   - {_escape(job.location or 'Location not listed')} · {job.work_mode} · level: {_level(job)}",
             f"   - Salary: {_escape(job.salary_range) if job.salary_range else 'not listed'}"]
    if not job.active:
        lines.append("   - No longer listed at the source")
    if matched:
        lines.append(f"   - On your profile: {', '.join(map(_escape, matched))}")
    if missing:
        lines.append(f"   - In the listing, not on your profile: {', '.join(missing)}")
    if not matched and not missing:
        lines.append("   - No recognised technical skills in the listing")
    return "\n".join(lines)


def skill_summary(message: str, profile, jobs: list) -> str:
    lines = []
    for skill in extract_skills(message):
        state = "is" if has_skill(profile, skill) else "is not"
        lines.append(f"{skill} {state} listed on your stored profile.")
    owned = ", ".join(map(_escape, profile.technical_skills or [])) or "none yet"
    lines.append(f"Skills on your profile: {owned}.")
    gaps = Counter(skill for job in jobs for skill in skill_fit(profile, job)[1])
    if jobs:
        found = ", ".join(f"{skill} ({count} of {len(jobs)})" for skill, count in gaps.most_common(6))
        lines.append(f"Asked for in these listings but not on your profile: {found or 'none recognised'}.")
    return "\n".join(lines)


def render(message: str, profile, jobs: list, *, levels: list[str] | None = None, level_reason: str = "",
           saved: list | None = None, errors: list[str] | None = None) -> str:
    parts = []
    for job in saved or []:
        parts.append(f"Saved **{_escape(job.title)}**, {_escape(job.company_name)} (#{job.id}).")
    parts += [f"Not saved: {error}" for error in errors or []]
    listed = [] if saved and len(saved) == len(jobs) else jobs
    named = [level for level in levels or [] if level != "unknown"]
    at_levels = f" at {' or '.join(named)} level ({level_reason})" if named else ""
    if listed:
        parts.append(f"{len(listed)} listing{'s' if len(listed) > 1 else ''}{at_levels}:")
        parts.append("\n".join(_job_block(i, job, profile) for i, job in enumerate(listed, 1)))
        if levels and "mid" in levels:
            parts.append("Listings marked \"level not stated\" may still expect experience, so check the description.")
    elif not parts:
        parts.append(f"I found no active listings that match{at_levels}. Try fewer keywords or a different location.")
    if is_skill_question(message):
        parts.append(skill_summary(message, profile, jobs))
    return "\n\n".join(parts)
