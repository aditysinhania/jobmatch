"""Salary figures only where the listing states them. Nothing is estimated or converted."""
from __future__ import annotations

import re

_CURRENCY = r"(?:US\$|USD|EUR|€|GBP|£|INR|₹|Rs\.?|CHF|CAD|AUD|SGD|\$)"
_CODES = {"us$": "USD", "usd": "USD", "eur": "EUR", "€": "EUR", "gbp": "GBP", "£": "GBP", "inr": "INR", "₹": "INR",
          "rs": "INR", "rs.": "INR", "chf": "CHF", "cad": "CAD", "aud": "AUD", "sgd": "SGD"}
_GROUPED = r"(?:\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:[.,]\d{3})+)"
_NUMBER = _GROUPED + r"(?:[.,]\d{1,2})?(?!\d)|\d+(?:[.,]\d{1,2})?"
_UNIT = r"(?:\s*(?:k\b|lpa\b|lakhs?\b|lacs?\b))?"
_AMOUNT = rf"(?:{_CURRENCY}\s*)?(?:{_NUMBER}){_UNIT}(?:\s*{_CURRENCY})?"
_RANGE = re.compile(rf"({_AMOUNT})(?:\s*(?:-|–|—|to|and|bis)\s*({_AMOUNT}))?", re.I)
_PERIODS = (("hour", r"per hour|an hour|/\s*h(ou)?r\b|hourly|pro stunde"), ("month", r"per month|a month|/\s*mo(nth)?\b|monthly|monatlich|pro monat|p\.\s?m\."),
            ("year", r"per year|a year|per annum|/\s*y(ea)?r\b|annual(ly)?|yearly|p\.\s?a\.|jährlich|pro jahr|\blpa\b|\bctc\b"),
            ("day", r"per day|/\s*day\b|daily"), ("week", r"per week|/\s*w(ee)?k\b|weekly"))
# Money offered for something other than pay.
_NOT_PAY_AFTER = r"^\s*(?:(?!plus\b|and\b|with\b)[a-z&-]+\s+){0,3}(budget|bonus|allowance|voucher|referral)\b"
_NOT_PAY_BEFORE = r"(budget|bonus|allowance|voucher)\s*(of|:)?\s*(up to\s*)?$"
_KEYWORD = re.compile(r"\b(salary|compensation|ctc|stipend|pay range|base pay|gehalt|vergütung|jahresgehalt)\b", re.I)
EMPTY = {"salary_min": None, "salary_max": None, "salary_currency": None, "salary_period": None}


def _value(text: str) -> tuple[float, str | None, str]:
    currency = re.search(_CURRENCY, text, re.I)
    number = re.search(_NUMBER, text).group(0)
    grouped = re.fullmatch(rf"({_GROUPED})(?:[.,]\d{{1,2}})?", number)
    if grouped:
        amount = float(re.sub(r"[.,]", "", grouped.group(1)))
    else:
        amount = float(number.replace(",", "."))
    unit = re.search(r"(k|lpa|lakhs?|lacs?)\b", text, re.I)
    unit = unit.group(1).lower() if unit else ""
    # A bare "$" is used by many countries, so it names no currency.
    code = _CODES.get(currency.group(0).lower()) if currency else None
    return amount, code, unit


def parse(text: str | None) -> dict:
    """Parse one statement about pay, such as a source's salary field."""
    text = " ".join((text or "").split())
    text = re.sub(r"\b401\s*\(?k\)?(?![\w,.]\d)", " ", text, flags=re.I)  # a retirement plan
    for match in _RANGE.finditer(text):
        first, second = match.group(1), match.group(2)
        values = [_value(part) for part in (first, second) if part]
        unit = next((u for _, _, u in reversed(values) if u), "")
        currency = next((c for _, c, _ in values if c), None)
        marked = unit or any(re.search(_CURRENCY, part, re.I) for part in (first, second) if part)
        if not marked:
            continue
        factor = 1000 if unit == "k" else 100000 if unit else 1
        amounts = [a * (factor if u or a < 1000 or factor == 100000 else 1) for a, _, u in values]
        if unit in {"lpa", "lakh", "lakhs", "lac", "lacs"}:
            currency = currency or "INR"
        period = next((name for name, pattern in _PERIODS if re.search(pattern, text, re.I)), None)
        if unit == "lpa":
            period = "year"
        if re.search(_NOT_PAY_AFTER, text[match.end():], re.I) or re.search(_NOT_PAY_BEFORE, text[: match.start()], re.I):
            continue
        # "100k users" counts something else: without a currency or period, no noun may follow.
        if currency is None and period is None and re.match(r"\s*[^\W\d]", text[match.end():]):
            continue
        # Small figures with no period are vouchers, budgets or team sizes, not pay.
        if (period not in {"hour", "day"} and max(amounts) < 1000) or (len(amounts) == 2 and amounts[0] > amounts[1]):
            continue
        low, high = amounts[0], amounts[-1]
        if len(amounts) == 1:
            before = text[: match.start()].lower()
            if re.search(r"(up to|max\.?|bis zu)\s*$", before):
                low = None
            elif re.search(r"(from|starting at|min\.?|at least|ab)\s*$", before):
                high = None
        return {"salary_min": low, "salary_max": high, "salary_currency": currency, "salary_period": period}
    return dict(EMPTY)


def from_description(text: str) -> dict:
    """Only sentences that say they are about pay."""
    for line in re.split(r"\n|(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])", text or ""):
        if _KEYWORD.search(line):
            found = parse(line)
            if found["salary_min"] is not None or found["salary_max"] is not None:
                return found
    return dict(EMPTY)


def from_structured(value: dict) -> dict:
    """Lever's `salaryRange` object."""
    low, high = value.get("min"), value.get("max")
    if not any(isinstance(v, (int, float)) and v > 0 for v in (low, high)):
        return dict(EMPTY)
    interval = str(value.get("interval") or "").lower()
    period = next((name for name in ("hour", "month", "year", "week", "day") if name in interval), None)
    currency = str(value.get("currency") or "").upper()
    return {"salary_min": low or None, "salary_max": high or None,
            "salary_currency": currency if re.fullmatch(r"[A-Z]{3}", currency) else None, "salary_period": period}
