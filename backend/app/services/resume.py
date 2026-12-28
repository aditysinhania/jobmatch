"""Additive resume extraction: it suggests, and never removes or replaces what the user entered."""
from __future__ import annotations

from backend.app.core.skills import extract_skills
from backend.app.retrieval.search import whole_word_match
from backend.app.schemas.api import ProfileIn

ROLES = ["backend", "frontend", "data analyst", "data engineer", "machine learning", "product engineer"]


def _union(current: list[str], found: list[str]) -> list[str]:
    seen = {value.casefold() for value in current}
    return current + [value for value in found if value.casefold() not in seen]


def merge_resume(existing: ProfileIn, text: str) -> ProfileIn:
    text = text.replace("\x00", "")
    roles = [role.title() for role in ROLES if whole_word_match(role, text)]
    return existing.model_copy(update={
        "technical_skills": _union(existing.technical_skills, extract_skills(text)),
        "preferred_roles": _union(existing.preferred_roles, roles),
        "work_experience": existing.work_experience or text[:1200],
        "resume_text": text or existing.resume_text,
    })
