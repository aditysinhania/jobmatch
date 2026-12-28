"""Database-backed request budget, shared by every process that calls a source."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database.db import SourceRateLimit, utcnow


@dataclass(frozen=True)
class RateLimit:
    min_interval_seconds: float
    max_requests: int
    window_seconds: int = 86400


class RateLimited(Exception):
    def __init__(self, source_name: str, retry_at: datetime):
        super().__init__(f"{source_name} request budget exhausted until {retry_at.isoformat()}")
        self.retry_at = retry_at


def _reserve(bind, source_name: str, limit: RateLimit) -> float:
    """Record one request if allowed. Returns 0 when reserved, else seconds to wait."""
    with Session(bind) as db:
        query = select(SourceRateLimit).where(SourceRateLimit.source_name == source_name).with_for_update()
        row = db.scalar(query)
        if row is None:
            db.add(SourceRateLimit(source_name=source_name, request_count=0, recent_requests=[]))
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
            row = db.scalar(query)
        now = utcnow()
        # A block longer than the normal spacing comes from the source's Retry-After.
        blocked = row.next_allowed_at
        if blocked and blocked.tzinfo is None:
            blocked = blocked.replace(tzinfo=timezone.utc)
        if blocked and (blocked - now).total_seconds() > limit.min_interval_seconds:
            raise RateLimited(source_name, blocked)
        cutoff = now - timedelta(seconds=limit.window_seconds)
        recent = [t for t in (datetime.fromisoformat(v) for v in row.recent_requests or []) if t > cutoff]
        if len(recent) >= limit.max_requests:
            raise RateLimited(source_name, recent[-limit.max_requests] + timedelta(seconds=limit.window_seconds))
        if recent:
            wait = limit.min_interval_seconds - (now - recent[-1]).total_seconds()
            if wait > 0:
                return wait
        recent.append(now)
        row.recent_requests = [t.isoformat() for t in recent]
        row.request_count += 1
        row.next_allowed_at = now + timedelta(seconds=limit.min_interval_seconds)
        db.commit()
        return 0.0


def block(bind, source_name: str, until: datetime) -> None:
    """Persist a source's back-off so that every trigger honours it."""
    with Session(bind) as db:
        row = db.scalar(select(SourceRateLimit).where(SourceRateLimit.source_name == source_name).with_for_update())
        if row is not None:
            row.next_allowed_at = until
            db.commit()


async def acquire(bind, source_name: str, limit: RateLimit) -> None:
    while wait := _reserve(bind, source_name, limit):
        await asyncio.sleep(wait)
