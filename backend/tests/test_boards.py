"""Company board adapters against payloads shaped like the providers' documentation (not live data)."""
import asyncio

import httpx
import pytest

from backend.app.core.config import settings
from backend.app.ingestion import boards

RealClient = httpx.AsyncClient


def fetch(monkeypatch, adapter, handler):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: RealClient(transport=httpx.MockTransport(handler), **kw))
    return asyncio.run(adapter.fetch())


def test_greenhouse(monkeypatch):
    job = {"id": 7, "title": "Software Engineer Intern", "absolute_url": "https://example.com/7",
           "location": {"name": "Bengaluru, India"}, "content": "&lt;p&gt;Python&lt;/p&gt;"}
    adapter = boards.GreenhouseAdapter("acme", "Acme")
    result = fetch(monkeypatch, adapter, lambda r: httpx.Response(200, json={"jobs": [job], "meta": {"total": 1}}))
    item = adapter.normalize(result.records[0])
    assert result.complete and item["source_name"] == "greenhouse:acme" and item["company_name"] == "Acme"
    assert (item["experience_level"], item["description"], item["location"]) == ("internship", "<p>Python</p>", "Bengaluru, India")
    short = fetch(monkeypatch, adapter, lambda r: httpx.Response(200, json={"jobs": [job], "meta": {"total": 2}}))
    assert not short.complete


def test_lever_paginates_with_skip(monkeypatch):
    monkeypatch.setattr(boards.LeverAdapter, "page_size", 2)
    postings = [{"id": str(i), "text": "Engineer", "hostedUrl": "https://example.com/x", "workplaceType": "hybrid",
                 "categories": {"location": "Bengaluru", "commitment": "Full-time"}, "createdAt": 1700000000000,
                 "lists": [{"text": "Needs", "content": "<li>SQL</li>"}]} for i in range(3)]
    skips = []

    def handler(request):
        skip = int(request.url.params["skip"])
        skips.append(skip)
        return httpx.Response(200, json=postings[skip:skip + 2])

    adapter = boards.LeverAdapter("acme")
    result = fetch(monkeypatch, adapter, handler)
    item = adapter.normalize(result.records[0])
    assert result.complete and skips == [0, 2] and len(result.records) == 3
    assert (item["employment_type"], item["work_mode"], item["publication_date"].year) == ("full_time", "hybrid", 2023)
    assert "SQL" in item["description"]


def test_ashby_skips_unlisted_jobs(monkeypatch):
    jobs = [{"id": "a", "title": "Intern", "jobUrl": "https://example.com/a", "isListed": True, "isRemote": True,
             "employmentType": "Intern", "publishedAt": "2026-12-01T00:00:00Z", "location": "India"},
            {"id": "b", "title": "Hidden", "isListed": False}]
    adapter = boards.AshbyAdapter("acme")
    result = fetch(monkeypatch, adapter, lambda r: httpx.Response(200, json={"jobs": jobs}))
    item = adapter.normalize(result.records[0])
    assert len(result.records) == 1
    assert (item["work_mode"], item["employment_type"], item["experience_level"]) == ("remote", "internship", "internship")


def test_boards_are_off_until_configured(monkeypatch):
    assert boards.configured_boards() == {}
    monkeypatch.setattr(settings, "lever_boards", " acme=Acme Labs , other")
    found = boards.configured_boards()
    assert list(found) == ["lever:acme", "lever:other"] and found["lever:acme"].company == "Acme Labs"
    assert found["lever:acme"].rate_key == found["lever:other"].rate_key == "lever"
    monkeypatch.setattr(settings, "lever_boards", "../etc")
    with pytest.raises(ValueError):
        boards.configured_boards()
