"""Bounded conversation context for the assistant."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.db import ConversationMessage, Job

MAX_MESSAGES = 8
MAX_CHARS = 1500
MAX_KNOWN_JOBS = 10


def load_context(db: Session, conversation_id: int) -> tuple[list[dict], list[dict]]:
    """Recent turns (oldest first), and the listings shown in them (most recent turn first)."""
    rows = db.scalars(select(ConversationMessage).where(ConversationMessage.conversation_id == conversation_id,
                                                        ConversationMessage.role.in_(("user", "assistant")))
                      .order_by(ConversationMessage.id.desc()).limit(MAX_MESSAGES)).all()
    history = [{"role": row.role, "content": row.content[:MAX_CHARS]} for row in reversed(rows)]
    ids = list(dict.fromkeys(job_id for row in rows for job_id in row.job_ids or []))[:MAX_KNOWN_JOBS]
    jobs = {job.id: job for job in db.scalars(select(Job).where(Job.id.in_(ids)))} if ids else {}
    known = [{"id": j.id, "title": j.title, "company_name": j.company_name, "active": j.active}
             for j in (jobs[i] for i in ids if i in jobs)]
    return history, known
