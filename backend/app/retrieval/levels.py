"""Which experience levels suit a request or a candidate. Decided in code, not by the model."""
from __future__ import annotations

import re
from datetime import date

ALL_LEVELS = ["internship", "entry", "mid", "senior"]
_ALIASES = {"entry_level": "entry", "fresher": "entry", "intern": "internship", "mid_level": "mid", "experienced": "senior"}
_REQUESTS = {
    "internship": r"intern(ship)?s?",
    "entry": r"entry[- ]level|freshers?|junior|new[- ]grad(uate)?s?|graduate (role|job|position|program)s?",
    "mid": r"mid[- ]?level",
    "senior": r"senior|staff|principal",
}


def requested_levels(message: str) -> list[str]:
    """Levels the person explicitly asked for; "not senior" style exclusions do not count."""
    text = re.sub(r"\b(no|not|non|without|exclude|excluding)[- ]+(any +)?(senior|staff|principal|intern(ship)?s?)\b", " ", message.lower())
    return [level for level, pattern in _REQUESTS.items() if re.search(rf"\b({pattern})\b", text)]


def profile_levels(profile) -> list[str] | None:
    """Stated preferences win; otherwise a student or recent graduate is not shown senior roles.

    "mid" stays allowed for them because the classifier also uses it for "level not stated".
    """
    if profile is None:
        return None
    stated = [value.lower().replace("-", "_").replace(" ", "_") for value in getattr(profile, "preferred_experience_levels", None) or []]
    preferred = [level for level in dict.fromkeys(_ALIASES.get(v, v) for v in stated) if level in ALL_LEVELS]
    if preferred:
        return preferred
    year = getattr(profile, "graduation_year", None)
    if year and year >= date.today().year - 1:
        return ["internship", "entry", "mid", "unknown"]
    return None
