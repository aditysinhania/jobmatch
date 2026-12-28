from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

import httpx

from backend.app.core.config import settings
from backend.app.ingestion.ratelimit import RateLimit, RateLimited


def clean_text(value: Any) -> str:
    return " ".join(str(value or "").replace("\n", " ").split())


# Every source-provided (or derived) field: a change in any of them is a real change.
HASHED_FIELDS = ("title", "company_name", "description", "required_skills", "location", "work_mode",
                 "employment_type", "experience_level", "salary_range", "application_url",
                 "company_website", "publication_date")


def hash_content(item: dict) -> str:
    values = [item.get(name) for name in HASHED_FIELDS]
    return hashlib.sha256(json.dumps(values, default=str).encode("utf-8")).hexdigest()


def parse_date(value: Any) -> datetime | None:
    """Accept ISO-8601 strings or epoch seconds. Unparseable values are unknown, not fatal."""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc) if value > 0 else None
        if not value:
            return None
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def infer_mode(location: str, description: str) -> str:
    text = f"{location} {description}".lower()
    if "hybrid" in text:
        return "hybrid"
    if "remote" in text or "work from home" in text:
        return "remote"
    if location and location.lower() not in {"unknown", "worldwide"}:
        return "on-site"
    return "unknown"

def infer_experience(title: str, description: str) -> str:
    title_text = title.lower()
    description_text = description.lower()

    # Internship roles
    if re.search(r"\b(intern|internship)\b", title_text):
        return "internship"

    # Senior and leadership roles
    if re.search(
        r"\b(senior|sr|staff|principal|lead|head|director|chief|vp)\b",
        title_text
    ):
        return "senior"

    # Entry-level roles
    if re.search(
        r"\b(junior|entry[- ]level|fresher|graduate|new grad)\b",
        title_text
    ):
        return "entry"

    # Use description only when the title is inconclusive
    if re.search(
        r"\b(intern|internship)\b",
        description_text
    ):
        return "internship"

    if re.search(
        r"\b(entry[- ]level|freshers?|new graduates?)\b",
        description_text
    ):
        return "entry"

    return "mid"


@dataclass
class FetchResult:
    records: list = field(default_factory=list)
    complete: bool = False
    # Why the snapshot is incomplete.
    error: str | None = None
    # Set when our own request budget stopped the fetch.
    retry_at: datetime | None = None


Throttle = Callable[[], Awaitable[None]]


async def _no_throttle() -> None:
    return None


async def _get_json(client: httpx.AsyncClient, url: str, throttle: Throttle, attempts: int) -> Any:
    """GET with per-request retries. Every attempt consumes the source's request budget."""
    for attempt in range(attempts):
        await throttle()
        try:
            response = await client.get(url)
            response.raise_for_status()
            return response.json()
        except (httpx.TransportError, httpx.HTTPStatusError, ValueError) as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            retryable = status is None or status == 429 or status >= 500
            delay = settings.ingestion_retry_backoff_seconds * (2 ** attempt)
            header = exc.response.headers.get("Retry-After", "") if status in (429, 503) else ""
            if header.isdigit():
                # Too long to wait inside a run: stop and record when we may return.
                if int(header) > 120:
                    raise RateLimited("source", datetime.now(timezone.utc) + timedelta(seconds=int(header))) from exc
                delay = max(delay, int(header))
            if not retryable or attempt + 1 >= attempts:
                raise
            await asyncio.sleep(delay)


class SourceAdapter:
    name = "base"
    rate_limit = RateLimit(min_interval_seconds=1, max_requests=1000)
    # Minimum hours between scheduled runs.
    min_interval_hours = 0
    # Attempts per request, and minimum wait after a failed run.
    max_attempts: int | None = None
    failure_backoff_seconds = 0

    @property
    def attempts(self) -> int:
        return self.max_attempts or settings.ingestion_max_retries

    async def fetch(self, throttle: Throttle = _no_throttle) -> FetchResult:
        result = FetchResult()
        try:
            async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
                await self._collect(client, throttle, result)
        except RateLimited as exc:
            result.error, result.retry_at = str(exc), exc.retry_at
        except Exception as exc:
            result.error = f"{type(exc).__name__}: {exc}"[:500]
        return result

    async def _collect(self, client: httpx.AsyncClient, throttle: Throttle, result: FetchResult) -> None:
        raise NotImplementedError

    def identity(self, raw: dict) -> str:
        raise NotImplementedError

    def normalize(self, raw: dict) -> dict:
        raise NotImplementedError


class RemotiveAdapter(SourceAdapter):
    """https://github.com/remotive-com/remote-jobs-api

    No pagination: one request without `limit` returns every listing. The documentation asks for
    at most 4 fetches a day and blocks more than 2 requests a minute.
    """
    name = "remotive"
    base_url = "https://remotive.com/api/remote-jobs"
    rate_limit = RateLimit(min_interval_seconds=31, max_requests=4)
    min_interval_hours = 8  # 3 scheduled runs a day leaves 1 request for a retry or manual run
    max_attempts = 1  # an immediate retry would spend the daily budget during a short outage
    failure_backoff_seconds = 2 * 3600

    async def _collect(self, client, throttle, result):
        payload = await _get_json(client, self.base_url, throttle, self.attempts)
        batch = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(batch, list):
            result.error = "invalid payload: 'jobs' is not a list"
            return
        result.records = batch
        total = payload.get("total-job-count")
        if isinstance(total, int) and total > len(batch):
            result.error = f"truncated response: {len(batch)} of {total} jobs"
            return
        result.complete = True

    def identity(self, raw: dict) -> str:
        return str(raw.get("id") or raw.get("url") or "")

    def normalize(self, raw: dict) -> dict:
        title = clean_text(raw.get("title"))
        description = clean_text(raw.get("description"))
        item = {
            "source_name": self.name,
            "source_job_id": self.identity(raw),
            "title": title,
            "company_name": clean_text(raw.get("company_name")) or "Unknown company",
            "description": description,
            "required_skills": [clean_text(x) for x in raw.get("tags") or [] if clean_text(x)][:12],
            "preferred_skills": [],
            "location": clean_text(raw.get("candidate_required_location")) or "Remote",
            "work_mode": "remote",
            "employment_type": clean_text(raw.get("job_type")) or "unknown",
            "experience_level": infer_experience(title, description),
            "salary_range": clean_text(raw.get("salary")) or None,
            "application_url": str(raw.get("url") or ""),
            "company_website": raw.get("company_website") or None,
            "publication_date": parse_date(raw.get("publication_date")),
            "inferred_fields": ["experience_level"] if not raw.get("experience_level") else [],
        }
        item["content_hash"] = hash_content(item)
        return item


class ArbeitnowAdapter(SourceAdapter):
    """https://www.arbeitnow.com/blog/job-board-api

    Pages are chained through `links.next`; a null value marks the last page. No numeric limit is
    published (the API asks not to be abused), so the budget below is our own conservative choice.
    """
    name = "arbeitnow"
    base_url = "https://www.arbeitnow.com/api/job-board-api"
    rate_limit = RateLimit(min_interval_seconds=2, max_requests=400)

    async def _collect(self, client, throttle, result):
        url = httpx.URL(self.base_url, params={"page": 1})
        visited: set[str] = set()
        seen: set[str] = set()
        for _ in range(settings.ingestion_max_pages):
            visited.add(str(url))
            payload = await _get_json(client, str(url), throttle, self.attempts)
            batch = payload.get("data") if isinstance(payload, dict) else None
            links = payload.get("links") if isinstance(payload, dict) else None
            if not isinstance(batch, list) or not isinstance(links, dict) or "next" not in links:
                result.error = "invalid payload: expected 'data' and 'links.next'"
                return
            identities = {self.identity(item) for item in batch if isinstance(item, dict)}
            result.records.extend(batch)
            if identities - {""} and identities <= seen:
                result.error = "repeated page: no new listings"
                return
            seen |= identities
            if links["next"] is None:
                result.complete = True
                return
            url = httpx.URL(str(links["next"]))
            if url.scheme != "https" or url.host != httpx.URL(self.base_url).host or str(url) in visited:
                result.error = f"unsafe or looping next link: {url}"
                return
        result.error = f"page limit reached ({settings.ingestion_max_pages})"

    def identity(self, raw: dict) -> str:
        return str(raw.get("slug") or raw.get("id") or raw.get("url") or "")

    def normalize(self, raw: dict) -> dict:
        title = clean_text(raw.get("title"))
        description = clean_text(raw.get("description"))
        location = clean_text(raw.get("location")) or "Unknown"
        item = {
            "source_name": self.name,
            "source_job_id": self.identity(raw),
            "title": title,
            "company_name": clean_text(raw.get("company_name")) or "Unknown company",
            "description": description,
            "required_skills": [clean_text(x) for x in raw.get("tags") or [] if clean_text(x)][:12],
            "preferred_skills": [],
            "location": location,
            "work_mode": "remote" if raw.get("remote") else infer_mode(location, description),
            "employment_type": "unknown",
            "experience_level": infer_experience(title, description),
            "salary_range": None,
            "application_url": str(raw.get("url") or ""),
            "company_website": None,
            "publication_date": parse_date(raw.get("created_at")),
            "inferred_fields": ["experience_level", "employment_type"],
        }
        item["content_hash"] = hash_content(item)
        return item


ADAPTERS = {"remotive": RemotiveAdapter(), "arbeitnow": ArbeitnowAdapter()}
