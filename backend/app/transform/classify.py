"""Level, employment type and work mode from explicit evidence only; otherwise "unknown"."""
from __future__ import annotations

import re

LEVELS = ("internship", "entry", "mid", "senior", "unknown")
_INTERN = r"\b(interns?|internship|praktikum|praktikant(in)?|pflichtpraktikum)\b"
_ENTRY = r"\b(junior|jr|entry[- ]level|new[- ]grad(uate)?|graduate|freshers?|trainee|berufseinsteiger(in)?|auszubildende[r]?|ausbildung|werkstudent(in)?|working student)\b"
_SENIOR = (r"\b(senior|sr|principal|director|vp|vice president|head of|chief (?!of staff)\w+ officer|teamleiter(in)?|leiter(in)?)\b"
           r"|\bstaff (?=\w*\s*(software|engineer|developer|data|product|designer|scientist))|\blead\b(?!\s*(gen|generation|qualification)\b)")
_MID = r"\bmid\b(?![- ]?(market|west|term|night|size))|\b(engineer|developer|analyst|scientist|consultant) ii\b"
# "(Senior) Engineer" or "Junior/Senior" leave the level open.
_OPTIONAL = r"\(\s*(senior|junior|sr|jr|lead)\.?\s*\)|\b(junior|jr)\s*(/|or|-|\|)\s*(mid|senior)\b|\b(mid)\s*(/|or)\s*senior\b"
_GRADUATE = r"\b(graduate|new[- ]grad(uate)?|campus)\b"
_DESCRIPTION_INTERN = r"\b(this (is an?|) ?internship|internship (position|role|opportunity|program(me)?)|as an? intern\b)"
_DESCRIPTION_ENTRY = r"\b(entry[- ]level (position|role|opportunity)|no (prior |previous )?(work |professional )?experience (is )?(required|needed|necessary)|fresh graduates? (are )?welcome)\b"
_YEARS = re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*\d{1,2}\s*)?\+?\s*(?:years?|yrs?|jahre)\b[^.\n]{0,40}?(?:experience|erfahrung)", re.I)

_TYPE_WORDS = {
    "full_time": r"\b(full[- _]?time|vollzeit)\b", "part_time": r"\b(part[- _]?time|teilzeit|werkstudent(in)?|working student)\b",
    "contract": r"\b(contract(or)?|freelance|fixed[- ]term|befristet)\b", "internship": _INTERN, "temporary": r"\btemporary\b",
}
_MODE_WORDS = {"hybrid": r"\bhybrid\b", "remote": r"\bremote\b|\bhome[- ]?office\b", "on-site": r"\bon[- ]?site\b|\bin[- ]office\b|\bvor ort\b"}
_DESCRIPTION_MODE = {
    "hybrid": r"\bhybrid (work(ing)?|role|model|position|setup|schedule)\b|\bthis (role|position) is hybrid\b",
    "remote": r"\b(fully|100%|completely) remote\b|\bremote[- ](first|position|role|job)\b|\bthis (role|position) is remote\b|\bwork (fully )?remotely from anywhere\b",
    "on-site": r"\b(fully |100% )?on[- ]site (position|role)\b|\bthis (role|position) is (fully )?on[- ]?site\b",
}
_NEGATION = r"\b(no|not|non|kein|keine)[- ]+(a +|an +|possible +)?"


# "Hybrid Cloud" and "Remote Sensing" name the work, not where it is done.
_NOT_A_MODE = r"\b(hybrid[- ](cloud|infrastructure|integration|apps?|mobile|systems?)|remote[- ](sensing|support|monitoring|desktop|access|patient))\b"
# Years that describe the employer rather than the applicant.
_EMPLOYER_YEARS = (r"\b(we (have|bring|offer)|we've|our (\w+ )?(company|team|founders?|firm|experts?)|combined|founded|"
                   r"(it|company|group|gmbh|founders?|team) (has|have|brings?|looks? back))\b")


def _required_years(description: str) -> list[int]:
    found = []
    for sentence in re.split(r"\n|(?<=[.!?])\s+", description):
        for match in _YEARS.finditer(sentence):
            years = int(match.group(1))
            if years <= 20 and not (_find(_EMPLOYER_YEARS, sentence[: match.start()]) or "combined" in match.group(0).lower()):
                found.append(years)
    return found


def _find(pattern: str, text: str) -> bool:
    return bool(re.search(pattern, text, re.I))


def level(title: str, description: str = "", tags: list[str] | None = None) -> tuple[str, str, bool]:
    """(level, where the evidence came from, is a graduate role)."""
    graduate = _find(_GRADUATE, title)
    open_title = re.sub(_OPTIONAL, " ", title, flags=re.I)
    ambiguous = open_title != title
    found = [name for name, pattern in (("internship", _INTERN), ("entry", _ENTRY), ("senior", _SENIOR), ("mid", _MID))
             if _find(pattern, open_title)]
    if "internship" in found:
        return "internship", "title", graduate
    if {"entry", "senior"} <= set(found):
        return "unknown", "conflicting title", graduate
    if found:
        return found[0], "title", graduate
    if ambiguous:
        return "unknown", "open title", graduate
    joined = " | ".join(str(t) for t in tags or [])
    for name, pattern in (("internship", _INTERN), ("entry", _ENTRY)):
        if _find(pattern, joined):
            return name, "source tags", graduate
    if _find(_DESCRIPTION_INTERN, description):
        return "internship", "description", graduate
    if _find(_DESCRIPTION_ENTRY, description):
        return "entry", "description", graduate
    years = _required_years(description)
    if years:
        most = max(years)
        return ("senior" if most >= 5 else "mid" if most >= 2 else "entry"), "years of experience", graduate
    return "unknown", "no evidence", graduate


def employment(title: str, source_values: list[str] | None = None, level_name: str = "unknown") -> tuple[str, str]:
    """`source_values` are what the source itself states (job type, commitment, tags)."""
    for text, basis in ((" | ".join(str(v) for v in source_values or []), "source"), (title, "title")):
        found = [name for name, pattern in _TYPE_WORDS.items() if _find(pattern, text)]
        if "internship" in found:
            return "internship", basis
        if len(found) == 1:
            return found[0], basis
        if found:
            return "unknown", f"conflicting {basis}"
    return ("internship", "level") if level_name == "internship" else ("unknown", "no evidence")


def work_mode(title: str, location: str, description: str, *, stated: str | None = None, remote_flag: bool = False,
              remote_board: bool = False) -> tuple[str, str]:
    """`stated` is the source's own workplace type, when it has one."""
    value = re.sub(r"[^a-z]", "", (stated or "").lower())
    if value in {"remote", "hybrid", "onsite"}:
        return {"onsite": "on-site"}.get(value, value), "source"
    heading = re.sub(_NEGATION + r"(remote|hybrid|on[- ]?site|home[- ]?office)", " ", f"{re.sub(_NOT_A_MODE, ' ', title, flags=re.I)} | {location}", flags=re.I)
    if _find(_MODE_WORDS["hybrid"], heading):
        return "hybrid", "title or location"
    if remote_flag or remote_board:
        return "remote", "source"
    found = [mode for mode, pattern in _MODE_WORDS.items() if _find(pattern, heading)]
    if len(found) == 1:
        return found[0], "title or location"
    body = re.sub(_NEGATION + r"(fully +|100% +)?(remote|hybrid|on[- ]?site)", " ", description, flags=re.I)
    for mode, pattern in _DESCRIPTION_MODE.items():
        if _find(pattern, body):
            return mode, "description"
    return "unknown", "no evidence"
