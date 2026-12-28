"""Request dependencies shared by every route that acts for a session."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.database.db import UserSession, get_db, utcnow

# Avoid a database write on every request.
REFRESH_AFTER = timedelta(minutes=5)


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; they were stored as UTC."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def current_session(x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> UserSession:
    """Return the caller's session, or 401 if it is missing, unknown or expired.

    Expiry is an idle timeout: using a session extends it by SESSION_TTL_HOURS.
    """
    if not x_session_id:
        raise HTTPException(status_code=401, detail="X-Session-Id is required")
    record = None
    if len(x_session_id) <= 120 and "\x00" not in x_session_id:
        record = db.scalar(select(UserSession).where(UserSession.session_id == x_session_id))
    now = utcnow()
    if record is None or as_utc(record.expires_at) <= now:
        raise HTTPException(status_code=401, detail="Session is invalid or expired")
    if now - as_utc(record.last_seen_at) >= REFRESH_AFTER:
        record.last_seen_at = now
        record.expires_at = now + timedelta(hours=settings.session_ttl_hours)
        db.commit()
    return record


def session_id(record: UserSession = Depends(current_session)) -> str:
    return record.session_id
