import asyncio

import httpx
import pytest

from backend.app.core.config import settings
from backend.app.ingestion import sources
from backend.app.ingestion.ratelimit import RateLimited


RealClient = httpx.AsyncClient


def fetch(monkeypatch, adapter, responses, throttle=None):
    requests = []

    def handler(request):
        requests.append(request)
        response = responses[min(len(requests), len(responses)) - 1]
        return response if isinstance(response, httpx.Response) else httpx.Response(200, json=response)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: RealClient(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(settings, "ingestion_retry_backoff_seconds", 0)
    result = asyncio.run(adapter.fetch(throttle) if throttle else adapter.fetch())
    return result, requests


def page(ids, next_page):
    url = f"https://www.arbeitnow.com/api/job-board-api?page={next_page}" if next_page else None
    return {"data": [{"slug": str(i)} for i in ids], "links": {"next": url}, "meta": {"per_page": 300}}


def test_arbeitnow_follows_links_next(monkeypatch):
    result, requests = fetch(monkeypatch, sources.ArbeitnowAdapter(), [page([1], 2), page([2], None)])
    assert result.complete and [r["slug"] for r in result.records] == ["1", "2"]
    assert requests[1].url.params["page"] == "2"


@pytest.mark.parametrize("responses", [
    [page([1], 2), page([1], 3)],                                   # repeated page
    [page([1], 2), {"data": [{"slug": "2"}]}],                      # links missing
    [page([1], 2), httpx.Response(500)],                            # failure after page 1
    [page([1], 1)],                                                 # self-referencing link
    [{"data": [{"slug": "1"}], "links": {"next": "https://evil.example/p"}}],
])
def test_arbeitnow_incomplete_snapshots(monkeypatch, responses):
    result, _ = fetch(monkeypatch, sources.ArbeitnowAdapter(), responses)
    assert not result.complete and result.records and result.error


def test_arbeitnow_page_limit_is_incomplete(monkeypatch):
    monkeypatch.setattr(settings, "ingestion_max_pages", 1)
    result, _ = fetch(monkeypatch, sources.ArbeitnowAdapter(), [page([1], 2)])
    assert not result.complete


def test_remotive_uses_one_unpaginated_request(monkeypatch):
    result, requests = fetch(monkeypatch, sources.RemotiveAdapter(), [{"job-count": 2, "jobs": [{"id": 1}, {"id": 2}]}])
    assert result.complete and len(requests) == 1 and not requests[0].url.query


def test_remotive_truncated_response_is_incomplete(monkeypatch):
    result, _ = fetch(monkeypatch, sources.RemotiveAdapter(), [{"total-job-count": 9, "jobs": [{"id": 1}]}])
    assert not result.complete


def test_each_retry_consumes_budget_and_client_errors_are_not_retried(monkeypatch):
    calls = []

    async def throttle():
        calls.append(1)

    fetch(monkeypatch, sources.ArbeitnowAdapter(), [httpx.Response(503), page([1], None)], throttle)
    assert len(calls) == 2
    calls.clear()
    fetch(monkeypatch, sources.ArbeitnowAdapter(), [httpx.Response(403)], throttle)
    assert len(calls) == 1
    calls.clear()
    fetch(monkeypatch, sources.RemotiveAdapter(), [httpx.Response(503)], throttle)
    assert len(calls) == 1


def test_long_retry_after_sets_retry_time(monkeypatch):
    result, requests = fetch(monkeypatch, sources.ArbeitnowAdapter(),
                             [httpx.Response(429, headers={"Retry-After": "3600"})])
    assert len(requests) == 1 and not result.complete
    assert (result.retry_at - sources.datetime.now(sources.timezone.utc)).total_seconds() > 3500


def test_exhausted_budget_sends_no_request(monkeypatch):
    async def throttle():
        raise RateLimited("remotive", sources.datetime.now(sources.timezone.utc))

    result, requests = fetch(monkeypatch, sources.RemotiveAdapter(), [{"jobs": []}], throttle)
    assert not requests and result.retry_at
