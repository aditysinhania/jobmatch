"""The admin endpoint, the worker and the request budget."""
import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import worker.main as worker_main
from backend.app.core.config import settings
from backend.app.database.db import IngestionRun, IngestionSchedule, Job, SourceRateLimit, utcnow
from backend.app.ingestion import ratelimit, service
from backend.app.ingestion.registry import ADAPTERS
from backend.app.main import app


def test_budget_is_persisted_and_enforced(db, monkeypatch):
    limit = ratelimit.RateLimit(min_interval_seconds=31, max_requests=2)
    now = [utcnow()]
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        now[0] += timedelta(seconds=seconds)

    monkeypatch.setattr(ratelimit, "utcnow", lambda: now[0])
    monkeypatch.setattr(ratelimit.asyncio, "sleep", sleep)
    bind = db.get_bind()
    asyncio.run(ratelimit.acquire(bind, "s", limit))
    asyncio.run(ratelimit.acquire(bind, "s", limit))
    assert waits == [pytest.approx(31)]
    with pytest.raises(ratelimit.RateLimited):
        asyncio.run(ratelimit.acquire(bind, "s", limit))
    assert db.scalar(select(SourceRateLimit.request_count)) == 2
    now[0] += timedelta(days=1, seconds=1)
    asyncio.run(ratelimit.acquire(bind, "s", limit))


def test_admin_queues_and_worker_respects_the_budget(db, monkeypatch):
    client = TestClient(app)
    response = client.post("/api/admin/ingest", headers={"X-Admin-Token": settings.admin_token})
    assert response.status_code == 202
    assert {r["status"] for r in response.json()} == {"queued"}
    assert db.scalar(select(IngestionRun)) is None
    # Exhaust Remotive's budget: the queued run must not reach the network.
    db.add(SourceRateLimit(source_name="remotive", recent_requests=[utcnow().isoformat()] * 4))
    db.commit()
    monkeypatch.setattr(worker_main, "ADAPTERS", {"remotive": ADAPTERS["remotive"]})
    results = asyncio.run(worker_main.run_due_once())
    assert results[0]["status"] == "rate_limited"
    db.expire_all()
    row = db.scalar(select(IngestionSchedule).where(IngestionSchedule.source_name == "remotive"))
    assert row.requested_at is None and row.failure_count == 0
    assert asyncio.run(worker_main.run_due_once()) == []


def test_admin_rejects_bad_token(db):
    assert TestClient(app).post("/api/admin/ingest", headers={"X-Admin-Token": "no"}).status_code == 403


def test_startup_inserts_no_demo_jobs(db):
    with TestClient(app):
        pass
    assert db.scalar(select(Job)) is None


def test_source_backoff_blocks_every_later_request(db):
    bind = db.get_bind()
    limit = ratelimit.RateLimit(min_interval_seconds=1, max_requests=10)
    asyncio.run(ratelimit.acquire(bind, "s", limit))
    ratelimit.block(bind, "s", utcnow() + timedelta(hours=1))
    with pytest.raises(ratelimit.RateLimited):
        asyncio.run(ratelimit.acquire(bind, "s", limit))
