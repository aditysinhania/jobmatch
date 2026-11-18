import asyncio
from datetime import timedelta

from sqlalchemy import select

from backend.app.database.db import IngestionSchedule, SessionLocal, init_db, utcnow
import worker.main as worker_main


def test_worker_runs_due_source_from_persistent_schedule(monkeypatch):
    init_db()
    source_name = "worker-test"
    with SessionLocal() as db:
        existing = db.scalar(select(IngestionSchedule).where(IngestionSchedule.source_name == source_name))
        if not existing:
            db.add(IngestionSchedule(source_name=source_name, next_run_at=utcnow() - timedelta(minutes=1)))
        else:
            existing.next_run_at = utcnow() - timedelta(minutes=1)
        db.commit()

    async def fake_ingest(db, source_name):
        return {"source": source_name, "status": "completed", "fetched": 0, "inserted": 0, "updated": 0, "deactivated": 0}

    monkeypatch.setattr(worker_main, "ADAPTERS", {source_name: object()})
    monkeypatch.setattr(worker_main, "ingest_source", fake_ingest)
    results = asyncio.run(worker_main.run_due_once())
    assert results[0]["source"] == source_name
    with SessionLocal() as db:
        schedule = db.scalar(select(IngestionSchedule).where(IngestionSchedule.source_name == source_name))
        if schedule:
            db.delete(schedule)
            db.commit()
