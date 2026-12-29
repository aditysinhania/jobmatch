"""Raw response storage. Each page is committed as it arrives, so it survives a crashed run."""
from __future__ import annotations

import gzip
import hashlib
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.database.db import IngestionRun, RawPage, RawPayload, utcnow


@dataclass
class StoredPage:
    url: str
    body: bytes
    status: int
    next_url: str | None
    # When the source actually sent it; copies made by a resume keep this.
    fetched_at: datetime | None = None


@dataclass
class Capture:
    """What the adapter reports while fetching. Without a `bind` nothing is stored."""
    bind: object = None
    run_id: int | None = None
    source_name: str = ""
    # Pages already fetched by an interrupted run, to continue from.
    prior: list[StoredPage] = field(default_factory=list)
    requests: int = 0
    failures: int = 0
    pages: int = 0

    def page(self, url: str, status: int, body: bytes, item_count: int | None = None, next_url: str | None = None,
             fetched_at: datetime | None = None) -> None:
        self.pages += 1
        if self.bind is None:
            return
        checksum = hashlib.sha256(body).hexdigest()
        with Session(self.bind) as db:
            now = utcnow()
            seen = db.execute(update(RawPayload).where(RawPayload.checksum == checksum)
                              .values(last_referenced_at=now, body=gzip.compress(body))).rowcount
            if not seen:
                db.add(RawPayload(checksum=checksum, body=gzip.compress(body), byte_size=len(body), last_referenced_at=now))
                try:
                    db.flush()
                except IntegrityError:  # another source stored the same bytes first
                    db.rollback()
            db.add(RawPage(run_id=self.run_id, source_name=self.source_name, page_number=self.pages, url=url,
                           http_status=status, checksum=checksum, item_count=item_count, next_url=next_url, fetched_at=fetched_at or now))
            db.commit()


current: ContextVar[Capture | None] = ContextVar("ingestion_capture", default=None)


def stored_pages(db: Session, run_id: int) -> list[StoredPage]:
    """A run's pages in order. Raises ValueError if any body has been pruned."""
    pages = []
    rows = db.execute(select(RawPage, RawPayload.body).outerjoin(RawPayload, RawPayload.checksum == RawPage.checksum)
                      .where(RawPage.run_id == run_id).order_by(RawPage.page_number))
    for page, body in rows:
        if body is None:
            raise ValueError(f"run {run_id}: raw page {page.page_number} is no longer stored")
        pages.append(StoredPage(page.url, gzip.decompress(body), page.http_status, page.next_url, page.fetched_at))
    return pages


def resume_point(db: Session, source_name: str) -> tuple[int, list[StoredPage]] | None:
    """Pages of the latest run, if it stopped part-way recently enough to continue."""
    run = db.scalar(select(IngestionRun).where(IngestionRun.source_name == source_name, IngestionRun.status != "running",
                                               IngestionRun.replay_of_run_id.is_(None))
                    .order_by(IngestionRun.id.desc()).limit(1))
    if run is None or not (run.resumable or run.error_message == "interrupted"):
        return None
    cutoff = utcnow() - timedelta(minutes=settings.ingestion_resume_max_age_minutes)
    # Age is measured from the oldest page, so repeated resumes cannot stitch for ever.
    first = db.scalar(select(RawPage.fetched_at).where(RawPage.run_id == run.id).order_by(RawPage.page_number).limit(1))
    if first is None or (first if first.tzinfo else first.replace(tzinfo=cutoff.tzinfo)) < cutoff:
        return None
    try:
        pages = stored_pages(db, run.id)
    except ValueError:
        return None
    # A trailing unreadable response has no next link; continue from the last good page.
    while pages and not pages[-1].next_url:
        pages.pop()
    return (run.id, pages) if pages else None


def prune(db: Session) -> int:
    """Drop old response bodies. Page metadata and checksums are kept."""
    cutoff = utcnow() - timedelta(days=settings.ingestion_raw_retention_days)
    count = db.execute(update(RawPayload).where(RawPayload.last_referenced_at < cutoff, RawPayload.body.is_not(None))
                       .values(body=None)).rowcount
    db.commit()
    return count
