"""Compare a listing's skills with the stored profile. Only what is written down counts."""
from __future__ import annotations

from backend.app.core.skills import extract_skills
from backend.app.retrieval.search import whole_word_match


def listing_text(job) -> str:
    return " ".join([job.title or "", job.description_text or job.description or "", ", ".join(job.required_skills or [])])


def has_skill(profile, skill: str) -> bool:
    owned = profile.technical_skills or []
    recognised = set(extract_skills(", ".join(owned)))
    return skill in recognised or any(skill.casefold() == value.casefold() for value in owned)


def skill_fit(profile, job) -> tuple[list[str], list[str]]:
    """(on the profile and in the listing, in the listing but not on the profile)."""
    text = listing_text(job)
    found = extract_skills(text)
    extra = [s for s in (profile.technical_skills or []) if whole_word_match(s, text) and not extract_skills(s)]
    matched = [s for s in found if has_skill(profile, s)] + extra
    return matched, [s for s in found if not has_skill(profile, s)]
