"""Minimal boundary validation so one bad record cannot abort a run."""
from __future__ import annotations

from sqlalchemy import String

from backend.app.database.db import Job

# Over-length values here are shortened. The identity and URL are rejected instead, because a
# truncated identifier or link would be wrong.
_TRUNCATABLE = ("title", "company_name", "location", "employment_type", "experience_level", "salary_range")


def sanitize(value):
    """Remove text PostgreSQL cannot store: NUL bytes and unpaired surrogates."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    if isinstance(value, dict):
        return {sanitize(k): sanitize(v) for k, v in value.items()}
    return value


def validate(item: dict) -> tuple[dict | None, str | None]:
    item = {key: sanitize(value) for key, value in item.items()}
    columns = Job.__table__.columns
    if not item["title"]:
        return None, "missing title"
    url = item["application_url"]
    if not url.startswith(("http://", "https://")):
        return None, "missing or invalid application URL"
    for name in ("source_job_id", "application_url"):
        if len(item[name]) > columns[name].type.length:
            return None, f"{name} too long"
    if item["company_website"] is not None:
        website = str(item["company_website"])
        item["company_website"] = website if len(website) <= columns["company_website"].type.length else None
    for name in _TRUNCATABLE:
        column_type = columns[name].type
        if item[name] is not None and isinstance(column_type, String):
            item[name] = item[name][: column_type.length]
    return item, None
