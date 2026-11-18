from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

import httpx

from backend.app.core.config import settings


def clean_text(value: Any) -> str:
    return " ".join(str(value or "").replace("\n", " ").split())


def hash_content(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def infer_mode(location: str, description: str) -> str:
    text = f"{location} {description}".lower()
    if "hybrid" in text:
        return "hybrid"
    if "remote" in text or "work from home" in text:
        return "remote"
    if location and location.lower() not in {"unknown", "worldwide"}:
        return "on-site"
    return "unknown"



import re

def infer_experience(title: str, description: str) -> str:
    title_text = title.lower()
    description_text = description.lower()

    # Internship roles
    if re.search(r"\b(intern|internship)\b", title_text):
        return "internship"

    # Senior and leadership roles
    if re.search(
        r"\b(senior|staff|principal|lead|head|director|chief|vp)\b",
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



class SourceAdapter:
    name = "base"

    async def fetch(self) -> tuple[list[dict], bool]:
        raise NotImplementedError

    def normalize(self, raw: dict) -> dict:
        raise NotImplementedError


class RemotiveAdapter(SourceAdapter):
    name = "remotive"
    base_url = "https://remotive.com/api/remote-jobs"

    async def fetch(self) -> tuple[list[dict], bool]:
        jobs: list[dict] = []
        seen: set[str] = set()
        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            for page in range(1, settings.ingestion_max_pages + 1):
                response = await client.get(self.base_url, params={"limit": settings.ingestion_batch_size, "page": page})
                response.raise_for_status()
                payload = response.json()
                batch = payload.get("jobs")
                if not isinstance(batch, list):
                    return jobs, False
                new_count = 0
                for item in batch:
                    identity = str(item.get("id") or item.get("url") or "")
                    if identity and identity not in seen:
                        seen.add(identity)
                        jobs.append(item)
                        new_count += 1
                if not batch or new_count == 0 or len(batch) < settings.ingestion_batch_size:
                    return jobs, True
            # We hit the configured safety bound while pages still contained records.
            return jobs, False

    def normalize(self, raw: dict) -> dict:
        title = clean_text(raw.get("title"))
        description = clean_text(raw.get("description"))
        location = clean_text(raw.get("candidate_required_location")) or "Remote"
        skills = [clean_text(x) for x in raw.get("tags", []) if clean_text(x)]
        published = raw.get("publication_date")
        return {
            "source_name": self.name,
            "source_job_id": str(raw.get("id") or raw.get("url")),
            "title": title,
            "company_name": clean_text(raw.get("company_name")) or "Unknown company",
            "description": description,
            "required_skills": skills[:12],
            "preferred_skills": [],
            "location": location,
            "work_mode": "remote",
            "employment_type": clean_text(raw.get("job_type")) or "unknown",
            "experience_level": infer_experience(title, description),
            "salary_range": clean_text(raw.get("salary")) or None,
            "application_url": raw.get("url") or "",
            "company_website": raw.get("company_website") or None,
            "publication_date": datetime.fromisoformat(published.replace("Z", "+00:00")) if published else None,
            "content_hash": hash_content(title, description, str(skills)),
            "inferred_fields": ["experience_level"] if not raw.get("experience_level") else [],
        }


class ArbeitnowAdapter(SourceAdapter):
    name = "arbeitnow"
    base_url = "https://www.arbeitnow.com/api/job-board-api"

    async def fetch(self) -> tuple[list[dict], bool]:
        jobs: list[dict] = []
        seen: set[str] = set()
        next_page: int | None = 1
        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            for _ in range(settings.ingestion_max_pages):
                response = await client.get(self.base_url, params={"page": next_page})
                response.raise_for_status()
                payload = response.json()
                batch = payload.get("data")
                if not isinstance(batch, list):
                    return jobs, False
                for item in batch:
                    identity = str(item.get("slug") or item.get("id") or item.get("url") or "")
                    if identity and identity not in seen:
                        seen.add(identity)
                        jobs.append(item)
                meta = payload.get("meta") or {}
                candidate = meta.get("next_page")
                if not batch or not candidate:
                    return jobs, True
                next_page = int(candidate)
            return jobs, False

    def normalize(self, raw: dict) -> dict:
        title = clean_text(raw.get("title"))
        description = clean_text(raw.get("description"))
        location = clean_text(raw.get("location")) or "Unknown"
        skills = [clean_text(x) for x in raw.get("tags", []) if clean_text(x)]
        return {
            "source_name": self.name,
            "source_job_id": str(raw.get("slug") or raw.get("id") or raw.get("url")),
            "title": title,
            "company_name": clean_text(raw.get("company_name")) or "Unknown company",
            "description": description,
            "required_skills": skills[:12],
            "preferred_skills": [],
            "location": location,
            "work_mode": "remote" if raw.get("remote") else infer_mode(location, description),
            "employment_type": "unknown",
            "experience_level": infer_experience(title, description),
            "salary_range": None,
            "application_url": raw.get("url") or "",
            "company_website": None,
            "publication_date": datetime.fromtimestamp(raw.get("created_at"), tz=timezone.utc) if raw.get("created_at") else None,
            "content_hash": hash_content(title, description, str(skills)),
            "inferred_fields": ["experience_level", "employment_type"],
        }


ADAPTERS = {"remotive": RemotiveAdapter(), "arbeitnow": ArbeitnowAdapter()}
