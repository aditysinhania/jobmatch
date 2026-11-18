from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from backend.app.database.db import Base, IngestionSchedule, Job
from backend.app.ingestion.service import _apply_snapshot, _deduplicate
from backend.app.ingestion.sources import RemotiveAdapter
import backend.app.ingestion.service as ingestion_service


def test_deduplicate_uses_source_identity():
    items = [{"source_name": "remotive", "source_job_id": "1", "application_url": "https://a"}, {"source_name": "remotive", "source_job_id": "1", "application_url": "https://b"}]
    assert len(_deduplicate(items)) == 1


def test_partial_snapshot_never_deactivates_existing_job(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        monkeypatch.setattr(ingestion_service, "embed_text", lambda _: [0.0] * 384)
        item = {"source_name": "remotive", "source_job_id": "old", "title": "Old", "company_name": "A", "description": "Python", "required_skills": ["Python"], "preferred_skills": [], "location": "Remote", "work_mode": "remote", "employment_type": "Full-time", "experience_level": "mid", "salary_range": None, "application_url": "https://old", "company_website": None, "publication_date": None, "content_hash": "old", "inferred_fields": []}
        db.add(Job(**item, embedding_vector=[0.0] * 384, active=True))
        db.commit()
        _apply_snapshot(db, "remotive", RemotiveAdapter(), [], complete=False)
        assert db.scalar(select(Job).where(Job.source_job_id == "old")).active is True
        _apply_snapshot(db, "remotive", RemotiveAdapter(), [], complete=True)
        assert db.scalar(select(Job).where(Job.source_job_id == "old")).active is False
        schedule = IngestionSchedule(source_name="remotive")
        db.add(schedule)
        db.commit()
        assert db.scalar(select(IngestionSchedule).where(IngestionSchedule.source_name == "remotive")) is not None
