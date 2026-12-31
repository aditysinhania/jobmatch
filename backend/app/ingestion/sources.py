from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable

import httpx

from backend.app.core.config import settings
from backend.app.ingestion.capture import current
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
    # Stopped by a request error, so a later run may continue from the stored pages.
    resumable: bool = False
    # Includes pages kept from an earlier run: not a single observation of the source.
    resumed: bool = False


Throttle = Callable[[], Awaitable[None]]


async def _no_throttle() -> None:
    return None


def retry_after(header: str) -> float | None:
    """Seconds asked for by a Retry-After header (a number or an HTTP date)."""
    if header.strip().isdigit():
        return int(header)
    try:
        return max(0.0, (parsedate_to_datetime(header) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


async def _get(client: httpx.AsyncClient, url: str, throttle: Throttle, attempts: int) -> tuple[httpx.Response, Any]:
    """GET JSON with per-request retries. Every attempt consumes the source's request budget."""
    capture = current.get()
    for attempt in range(attempts):
        await throttle()
        if capture:
            capture.requests += 1
        try:
            response = await client.get(url)
            response.raise_for_status()
            try:
                return response, response.json()
            except ValueError:
                if capture:  # keep the unreadable body as evidence
                    capture.page(url, response.status_code, response.content)
                raise
        except (httpx.TransportError, httpx.HTTPStatusError, ValueError) as exc:
            if capture:
                capture.failures += 1
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            retryable = status is None or status == 429 or status >= 500
            delay = settings.ingestion_retry_backoff_seconds * (2 ** attempt)
            wait = retry_after(exc.response.headers.get("Retry-After", "")) if status in (429, 503) else None
            last = not retryable or attempt + 1 >= attempts
            if wait is not None:
                # Too long to wait here, or no attempt left: record when we may return.
                if wait > 120 or last:
                    raise RateLimited("source", datetime.now(timezone.utc) + timedelta(seconds=wait)) from exc
                delay = max(delay, wait)
            if last:
                raise
            await asyncio.sleep(delay)


@dataclass
class Page:
    records: list = field(default_factory=list)
    next_url: str | None = None
    # Why this page shows the snapshot cannot be complete.
    error: str | None = None


class SourceAdapter:
    name = "base"
    rate_limit = RateLimit(min_interval_seconds=1, max_requests=1000)
    # Minimum hours between scheduled runs.
    min_interval_hours = 0
    # Attempts per request, and minimum wait after a failed run.
    max_attempts: int | None = None
    failure_backoff_seconds = 0
    base_url = ""

    @property
    def attempts(self) -> int:
        return self.max_attempts or settings.ingestion_max_retries

    @property
    def rate_key(self) -> str:
        """Sources that share a key share one request budget."""
        return self.name

    async def fetch(self, throttle: Throttle = _no_throttle) -> FetchResult:
        result = FetchResult()
        try:
            async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
                await self._collect(client, throttle, result)
        except RateLimited as exc:
            result.error, result.retry_at, result.resumable = str(exc), exc.retry_at, True
        except (httpx.TransportError, httpx.HTTPStatusError, ValueError) as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            # A refused page (for example an expired cursor) will not get better: start over next time.
            result.resumable = status is None or status == 429 or status >= 500
            result.error = f"{type(exc).__name__}: {exc}"[:500]
        except Exception as exc:
            result.error = f"{type(exc).__name__}: {exc}"[:500]
        return result

    async def _collect(self, client: httpx.AsyncClient, throttle: Throttle, result: FetchResult) -> None:
        """Follow pages to the end. The same `parse` is used to replay stored responses."""
        capture = current.get()
        url = self.first_url()
        visited: set[str] = set()
        seen: set[str] = set()

        def accept(page: Page, fetched_url: str) -> str | None:
            """Add one page; return why pagination must stop abnormally, if it must."""
            visited.add(fetched_url)
            identities = {self.identity(item) for item in page.records if isinstance(item, dict)}
            result.records.extend(page.records)
            if identities - {""} and identities <= seen:
                return "repeated page: no new listings"
            seen.update(identities)
            if page.error:
                return page.error
            if page.next_url:
                target = httpx.URL(page.next_url)
                if target.scheme != "https" or target.host != httpx.URL(self.base_url).host or str(target) in visited:
                    return f"unsafe or looping next link: {page.next_url}"
            return None

        for stored in capture.prior if capture else []:
            page = self.parse(json.loads(stored.body), stored.url)
            capture.page(stored.url, stored.status, stored.body, len(page.records), page.next_url, stored.fetched_at)
            result.error = accept(page, stored.url)
            if result.error:
                return
            url, result.resumed = page.next_url, True
        for _ in range(settings.ingestion_max_pages - len(visited)):
            response, payload = await _get(client, url, throttle, self.attempts)
            page = self.parse(payload, url)
            if capture:
                capture.page(url, response.status_code, response.content, len(page.records), page.next_url)
            result.error = accept(page, url)
            if result.error:
                return
            if page.next_url is None:
                result.complete = True
                return
            url = page.next_url
        result.error = f"page limit reached ({settings.ingestion_max_pages})"

    def records_from(self, pages: list[tuple[str, bytes]]) -> FetchResult:
        """Rebuild a snapshot from stored responses, without any request."""
        result = FetchResult()
        next_url = None
        for url, body in pages:
            try:
                page = self.parse(json.loads(body), url)
            except ValueError:
                result.error = "stored response is not valid JSON"
                return result
            result.records.extend(page.records)
            next_url, result.error = page.next_url, result.error or page.error
        result.complete = bool(pages) and next_url is None and not result.error
        return result

    def first_url(self) -> str:
        return self.base_url

    def parse(self, payload: Any, url: str) -> Page:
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

    def parse(self, payload, url):
        batch = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(batch, list):
            return Page(error="invalid payload: 'jobs' is not a list")
        total = payload.get("total-job-count")
        if isinstance(total, int) and total > len(batch):
            return Page(batch, error=f"truncated response: {len(batch)} of {total} jobs")
        return Page(batch)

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
            "source_extra": {},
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

    def first_url(self):
        return str(httpx.URL(self.base_url, params={"page": 1}))

    def parse(self, payload, url):
        batch = payload.get("data") if isinstance(payload, dict) else None
        links = payload.get("links") if isinstance(payload, dict) else None
        if not isinstance(batch, list) or not isinstance(links, dict) or "next" not in links:
            return Page(batch if isinstance(batch, list) else [], error="invalid payload: expected 'data' and 'links.next'")
        return Page(batch, None if links["next"] is None else str(links["next"]))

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
            "source_extra": {"job_types": [clean_text(x) for x in raw.get("job_types") or []][:10], "remote": bool(raw.get("remote"))},
        }
        item["content_hash"] = hash_content(item)
        return item


