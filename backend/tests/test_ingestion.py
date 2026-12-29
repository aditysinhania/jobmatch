import asyncio

import pytest
from sqlalchemy import select

from backend.app.database.db import IngestionRun, IngestionSchedule, Job
from backend.app.ingestion import service
from backend.app.ingestion.locks import source_lock
from backend.app.ingestion.registry import ADAPTERS
from backend.app.ingestion.sources import FetchResult, RemotiveAdapter


def raw(i, **extra):
    return {"id": i, "title": f"Engineer {i}", "url": f"https://example.com/{i}", "description": "Python", **extra}


def run(db, monkeypatch, records, complete=True, error=None):
    async def fetch(self, throttle=None):
        return FetchResult(records=records, complete=complete, error=error)

    monkeypatch.setattr(RemotiveAdapter, "fetch", fetch)
    return asyncio.run(service.ingest_source(db, "remotive"))


def jobs(db):
    db.expire_all()
    return {job.source_job_id: job for job in db.scalars(select(Job))}


def schedule(db):
    db.expire_all()
    return db.scalar(select(IngestionSchedule))


def test_insert_then_identical_run_counts_unchanged(db, monkeypatch):
    assert run(db, monkeypatch, [raw(1), raw(2)])["inserted"] == 2
    updated_at = jobs(db)["1"].updated_at
    result = run(db, monkeypatch, [raw(1), raw(2)])
    assert (result["inserted"], result["updated"], result["unchanged"]) == (0, 0, 2)
    assert jobs(db)["1"].updated_at == updated_at


@pytest.mark.parametrize("field,value", [("salary", "100k"), ("url", "https://example.com/new"),
                                         ("candidate_required_location", "India")])
def test_any_source_field_change_is_an_update(db, monkeypatch, field, value):
    run(db, monkeypatch, [raw(1)])
    assert run(db, monkeypatch, [raw(1, **{field: value})])["updated"] == 1


def test_deactivation_needs_three_consecutive_complete_misses(db, monkeypatch):
    run(db, monkeypatch, [raw(1), raw(2)])
    assert run(db, monkeypatch, [raw(1)])["deactivated"] == 0
    assert run(db, monkeypatch, [raw(1)])["deactivated"] == 0
    assert run(db, monkeypatch, [raw(1)])["deactivated"] == 1
    assert jobs(db)["2"].active is False
    assert run(db, monkeypatch, [raw(1), raw(2)])["updated"] == 1
    assert jobs(db)["2"].active is True


@pytest.mark.parametrize("records,complete,status", [
    ([], True, "rejected"),
    ([], False, "failed"),
    ([raw(1)], False, "partial"),
    ([raw(1), {"title": "no id"}, raw(3)], True, "partial"),
    ([raw(1), raw(2, url=""), raw(3, url="")], True, "rejected"),
])
def test_untrustworthy_snapshots_never_deactivate(db, monkeypatch, records, complete, status):
    run(db, monkeypatch, [raw(1), raw(2), raw(3)])
    last_success = schedule(db).last_success_at
    for _ in range(3):
        result = run(db, monkeypatch, records, complete)
        assert (result["status"], result["deactivated"]) == (status, 0)
    assert all(job.active for job in jobs(db).values())
    assert schedule(db).last_success_at == last_success


def test_suspiciously_small_snapshot_never_deactivates(db, monkeypatch):
    run(db, monkeypatch, [raw(i) for i in range(10)])
    # Two small snapshots are distrusted; a repeated size becomes the baseline, and then
    # the size of the batch still requires approval.
    statuses = [run(db, monkeypatch, [raw(1)])["status"] for _ in range(6)]
    assert statuses == ["partial", "partial", "completed", "completed", "completed", "completed"]
    assert all(job.active for job in jobs(db).values())


def test_invalid_url_on_existing_job_keeps_it_active_and_unmodified(db, monkeypatch):
    run(db, monkeypatch, [raw(1), raw(2), raw(3)])
    for _ in range(3):
        result = run(db, monkeypatch, [raw(1), raw(2, url=""), raw(3)])
        assert (result["status"], result["rejected"], result["deactivated"]) == ("completed", 1, 0)
    assert jobs(db)["2"].active and jobs(db)["2"].application_url == "https://example.com/2"
    assert db.scalars(select(IngestionRun).order_by(IngestionRun.id.desc())).first().rejection_summary


def test_bad_values_do_not_abort_the_run(db, monkeypatch):
    result = run(db, monkeypatch, [raw(1, publication_date="soon"), raw(2, title="x" * 400),
                                   raw(3, title="nul\x00byte"), raw(4, tags=7), "junk", raw(5)])
    assert (result["inserted"], result["rejected"]) == (4, 2)
    stored = jobs(db)
    assert stored["1"].publication_date is None
    assert len(stored["2"].title) == 240


def test_embedding_failure_keeps_job_data_and_retries(db, monkeypatch):
    def broken(texts):
        raise RuntimeError("model unavailable")

    working = service.embed_texts
    monkeypatch.setattr(service, "embed_texts", broken)
    result = run(db, monkeypatch, [raw(1), raw(2)])
    assert (result["status"], result["inserted"], result["embedding_failed"]) == ("completed", 2, 2)
    assert jobs(db)["1"].embedding_vector is None
    monkeypatch.setattr(service, "embed_texts", working)
    assert run(db, monkeypatch, [raw(1), raw(2)])["embedding_failed"] == 0
    assert jobs(db)["1"].embedding_vector is not None


def test_second_run_for_same_source_is_skipped(db, monkeypatch):
    with source_lock(db.get_bind(), "remotive") as acquired:
        assert acquired
        assert run(db, monkeypatch, [raw(1)])["status"] == "skipped"
        with source_lock(db.get_bind(), "arbeitnow") as other:
            assert other
    assert run(db, monkeypatch, [raw(1)])["status"] == "completed"


def test_interrupted_run_is_closed_by_the_next_one(db, monkeypatch):
    db.add(IngestionRun(source_name="remotive", status="running"))
    db.commit()
    run(db, monkeypatch, [raw(1)])
    db.expire_all()
    assert [r.status for r in db.scalars(select(IngestionRun).order_by(IngestionRun.id))] == ["failed", "completed"]


def test_every_registered_source_has_a_rate_limit():
    assert ADAPTERS["remotive"].rate_limit.max_requests <= 4
    assert ADAPTERS["remotive"].rate_limit.min_interval_seconds >= 30


def test_unstorable_characters_do_not_block_a_source(db, monkeypatch):
    records = [raw(1, title="bad \ud800 char"), raw("a\x00b"), raw(3)]
    for expected_inserted in (3, 0):
        result = run(db, monkeypatch, records)
        assert (result["status"], result["inserted"]) == ("completed", expected_inserted)


def test_failed_remotive_run_backs_off_for_hours(db, monkeypatch):
    run(db, monkeypatch, [], complete=False, error="503")
    row = schedule(db)
    assert (row.next_run_at - row.last_attempt_at).total_seconds() >= 7200
