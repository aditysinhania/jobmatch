"""Persistent background ingestion worker.

The worker keeps schedule state in the database so restarts do not reset the six-hour cadence.
Each source is isolated: one failed adapter is recorded and retried without blocking the other.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import timezone

from sqlalchemy import select

from backend.app.core.config import settings
from backend.app.database.db import IngestionSchedule, SessionLocal, init_db, utcnow
from backend.app.ingestion.service import ingest_source
from backend.app.ingestion.registry import ADAPTERS

logger = logging.getLogger(__name__)


async def run_due_once(force: bool = False) -> list[dict]:
    results: list[dict] = []
    for source_name in ADAPTERS:
        with SessionLocal() as db:
            schedule = db.scalar(select(IngestionSchedule).where(IngestionSchedule.source_name == source_name))
            next_run_at = schedule.next_run_at if schedule else None
            if next_run_at and next_run_at.tzinfo is None:
                next_run_at = next_run_at.replace(tzinfo=timezone.utc)
            requested = bool(schedule and schedule.requested_at)
            due = force or requested or not schedule or not next_run_at or next_run_at <= utcnow()
            if not due:
                continue
            try:
                results.append(await ingest_source(db, source_name))
            except Exception:
                logger.exception("ingestion crashed for source=%s", source_name)
    return results


async def run_forever() -> None:
    init_db()
    while True:
        try:
            results = await run_due_once()
        except Exception:
            logger.exception("worker poll failed")
            results = []
        for result in results:
            print(f"jobmatch-worker source={result['source']} status={result['status']} fetched={result['fetched']} inserted={result['inserted']} updated={result['updated']} rejected={result['rejected']} deactivated={result['deactivated']}", flush=True)
        await asyncio.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if os.getenv("WORKER_RUN_ONCE", "0") == "1":
        asyncio.run(run_due_once(force=True))
    else:
        asyncio.run(run_forever())
