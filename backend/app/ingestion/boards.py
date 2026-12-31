"""Per-company public job boards. Each configured board is its own source, e.g. "lever:acme".

Greenhouse  https://docs.greenhouse.io/job-board.html         GET needs no auth; limits unpublished
Lever       https://github.com/lever/postings-api             published postings may be scraped
Ashby       https://developers.ashbyhq.com/docs/public-job-posting-api
"""
from __future__ import annotations

import html
import re

import httpx

from backend.app.core.config import settings
from backend.app.ingestion.ratelimit import RateLimit
from backend.app.ingestion.sources import Page, SourceAdapter, clean_text, hash_content, infer_experience, infer_mode, parse_date

_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,38}")
_MODES = {"remote": "remote", "hybrid": "hybrid", "onsite": "on-site", "on-site": "on-site"}
_TYPES = {"fulltime": "full_time", "parttime": "part_time", "contract": "contract", "contractor": "contract",
          "intern": "internship", "internship": "internship", "temporary": "temporary"}


def _employment(value) -> str:
    return _TYPES.get(re.sub(r"[^a-z]", "", str(value or "").lower()), "unknown")


class BoardAdapter(SourceAdapter):
    provider = ""
    # Our own conservative budget, shared by all boards of one provider.
    rate_limit = RateLimit(min_interval_seconds=2, max_requests=500)

    def __init__(self, token: str, company: str | None = None):
        self.token = token
        self.company = company or token.replace("-", " ").replace("_", " ").title()
        self.name = f"{self.provider}:{token}"

    @property
    def rate_key(self) -> str:
        return self.provider

    def identity(self, raw: dict) -> str:
        return str(raw.get("id") or "")

    def _item(self, raw, *, title, description, location, url, mode=None, employment="unknown", published=None, extra=None) -> dict:
        title, description = clean_text(title), clean_text(description)
        location = clean_text(location) or "Unknown"
        item = {
            "source_name": self.name, "source_job_id": self.identity(raw), "title": title, "company_name": self.company,
            "description": description, "required_skills": [], "preferred_skills": [], "location": location,
            "work_mode": mode or infer_mode(location, description), "employment_type": employment,
            "experience_level": "internship" if employment == "internship" else infer_experience(title, description),
            "salary_range": None, "application_url": str(url or ""), "company_website": None,
            "publication_date": parse_date(published), "inferred_fields": ["experience_level"],
            "source_extra": extra or {},
        }
        item["content_hash"] = hash_content(item)
        return item


class GreenhouseAdapter(BoardAdapter):
    provider = "greenhouse"
    base_url = "https://boards-api.greenhouse.io/v1/boards/"

    def first_url(self):
        return f"{self.base_url}{self.token}/jobs?content=true"

    def parse(self, payload, url):
        batch = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(batch, list):
            return Page(error="invalid payload: 'jobs' is not a list")
        total = (payload.get("meta") or {}).get("total")
        if isinstance(total, int) and total != len(batch):
            return Page(batch, error=f"truncated response: {len(batch)} of {total} jobs")
        return Page(batch)

    def normalize(self, raw):
        location = raw.get("location")
        return self._item(raw, title=raw.get("title"), description=html.unescape(raw.get("content") or ""),
                          location=location.get("name") if isinstance(location, dict) else "",
                          url=raw.get("absolute_url"), published=raw.get("first_published"))


class LeverAdapter(BoardAdapter):
    provider = "lever"
    base_url = "https://api.lever.co/v0/postings/"
    page_size = 100

    def first_url(self):
        return self._url(0)

    def _url(self, skip):
        return f"{self.base_url}{self.token}?mode=json&skip={skip}&limit={self.page_size}"

    def parse(self, payload, url):
        if not isinstance(payload, list):
            return Page(error="invalid payload: expected a list of postings")
        skip = int(httpx.URL(url).params.get("skip", 0))
        return Page(payload, self._url(skip + self.page_size) if len(payload) >= self.page_size else None)

    def normalize(self, raw):
        categories = raw.get("categories") or {}
        sections = [raw.get("description") or raw.get("descriptionPlain") or ""]
        sections += [f"<h3>{s.get('text', '')}</h3><ul>{s.get('content', '')}</ul>" for s in raw.get("lists") or []]
        sections.append(raw.get("additional") or "")
        created = raw.get("createdAt")
        return self._item(raw, title=raw.get("text"), description=" ".join(sections), location=categories.get("location"),
                          url=raw.get("hostedUrl"), mode=_MODES.get(str(raw.get("workplaceType")).lower()),
                          employment=_employment(categories.get("commitment")),
                          published=created / 1000 if isinstance(created, (int, float)) else None,
                          extra={"workplace": raw.get("workplaceType"), "commitment": categories.get("commitment"),
                                 "salary": raw.get("salaryRange")})


class AshbyAdapter(BoardAdapter):
    provider = "ashby"
    base_url = "https://api.ashbyhq.com/posting-api/job-board/"

    def first_url(self):
        return f"{self.base_url}{self.token}"

    def parse(self, payload, url):
        batch = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(batch, list):
            return Page(error="invalid payload: 'jobs' is not a list")
        # Unlisted postings are reachable only by direct link; the employer does not advertise them.
        return Page([job for job in batch if not isinstance(job, dict) or job.get("isListed") is not False])

    def identity(self, raw):
        return str(raw.get("id") or raw.get("jobUrl") or "")

    def normalize(self, raw):
        mode = _MODES.get(str(raw.get("workplaceType")).lower()) or ("remote" if raw.get("isRemote") else None)
        return self._item(raw, title=raw.get("title"), description=raw.get("descriptionHtml") or raw.get("descriptionPlain"),
                          location=raw.get("location"), url=raw.get("jobUrl"), mode=mode,
                          employment=_employment(raw.get("employmentType")), published=raw.get("publishedAt"),
                          extra={"workplace": raw.get("workplaceType"), "remote": bool(raw.get("isRemote"))})


PROVIDERS = {cls.provider: cls for cls in (GreenhouseAdapter, LeverAdapter, AshbyAdapter)}


def configured_boards() -> dict[str, BoardAdapter]:
    boards = {}
    for provider, cls in PROVIDERS.items():
        for entry in getattr(settings, f"{provider}_boards").split(","):
            token, _, company = (part.strip() for part in entry.partition("="))
            if not token:
                continue
            if not _TOKEN.fullmatch(token):
                raise ValueError(f"invalid {provider} board token: {token!r}")
            adapter = cls(token, company or None)
            boards[adapter.name] = adapter
    return boards
