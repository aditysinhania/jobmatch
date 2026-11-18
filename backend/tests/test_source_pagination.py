import httpx
import pytest

from backend.app.core.config import settings
from backend.app.ingestion.sources import ArbeitnowAdapter


@pytest.mark.asyncio
async def test_arbeitnow_pagination_collects_all_pages(monkeypatch):
    responses = [
        httpx.Response(200, json={"data": [{"id": 1, "title": "A"}], "meta": {"next_page": 2}}),
        httpx.Response(200, json={"data": [{"id": 2, "title": "B"}], "meta": {}}),
    ]

    def handler(request):
        return responses.pop(0)

    monkeypatch.setattr(settings, "request_timeout_seconds", 1.0)
    adapter = ArbeitnowAdapter()
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_async_client(transport=httpx.MockTransport(handler), **kwargs))
    jobs, complete = await adapter.fetch()
    assert complete is True
    assert [job["id"] for job in jobs] == [1, 2]
