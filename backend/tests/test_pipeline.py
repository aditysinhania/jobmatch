"""Raw storage, replay, recovery, versions and reconciliation, through the real service and adapters."""
import asyncio
import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select

from backend.app.core.config import settings
from backend.app.database.db import (IngestionRun, IngestionSchedule, Job, JobVersion, QuarantinedRecord, RawPage, RawPayload,
                                     ReconciliationBatch, SavedJob, SourceRateLimit, utcnow)
from backend.app.ingestion import capture, cli, ratelimit, reconcile, service
from backend.app.ingestion.registry import ADAPTERS
from backend.app.ingestion.replay import replay

RealClient = httpx.AsyncClient
BASE = "https://www.arbeitnow.com/api/job-board-api"


def item(i, **extra):
    return {"slug": f"j{i}", "title": f"Engineer {i}", "url": f"https://example.com/{i}", "description": "Python", **extra}


@pytest.fixture
def source(db, monkeypatch):
    """A fake Arbeitnow: `serve(pages)` sets the responses, keyed by page number."""
    state = {"pages": {}, "requests": []}

    def handler(request):
        number = int(request.url.params["page"])
        state["requests"].append(number)
        response = state["pages"][number]
        if isinstance(response, Exception):
            raise response
        if isinstance(response, httpx.Response):
            return response
        following = f"{BASE}?page={number + 1}" if number + 1 in state["pages"] else None
        return httpx.Response(200, json={"data": response, "links": {"next": following}})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: RealClient(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(settings, "ingestion_retry_backoff_seconds", 0)
    monkeypatch.setattr(settings, "ingestion_max_retries", 1)

    async def no_wait(*args):
        return None

    monkeypatch.setattr(service, "acquire", no_wait)

    def serve(*pages):
        state["pages"] = dict(enumerate(pages, 1))
        state["requests"].clear()
        result = asyncio.run(service.ingest_source(db, "arbeitnow"))
        db.expire_all()
        return result

    serve.requests = state["requests"]
    return serve


def jobs(db):
    db.expire_all()
    return {job.source_job_id: job for job in db.scalars(select(Job))}


def count(db, model, *where):
    return db.scalar(select(func.count()).select_from(model).where(*where))


def last_run(db):
    return db.scalar(select(IngestionRun).order_by(IngestionRun.id.desc()).limit(1))


def test_raw_responses_are_stored_once_with_metadata(db, source):
    source([item(1)], [item(2)])
    source([item(1)], [item(2)])
    pages = db.scalars(select(RawPage).order_by(RawPage.id)).all()
    assert [(p.page_number, p.http_status, p.item_count) for p in pages] == [(1, 200, 1), (2, 200, 1)] * 2
    assert pages[0].next_url.endswith("page=2") and pages[1].next_url is None
    assert count(db, RawPayload) == 2 and {p.checksum for p in pages[:2]} == {p.checksum for p in pages[2:]}
    stored = capture.stored_pages(db, pages[0].run_id)
    assert json.loads(stored[0].body)["data"] == [item(1)]


def test_pruning_drops_old_bodies_but_keeps_metadata(db, source):
    source([item(1)])
    db.query(RawPayload).update({"last_referenced_at": utcnow() - timedelta(days=31)})
    db.commit()
    assert capture.prune(db) == 1
    assert count(db, RawPage) == 1
    with pytest.raises(ValueError, match="no longer stored"):
        replay(db, db.scalar(select(RawPage.run_id)))


def test_replay_rebuilds_offline_and_is_idempotent(db, source):
    source([item(1)], [item(2)])
    run_id = last_run(db).id
    db.query(JobVersion).delete()
    db.query(Job).delete()
    db.commit()
    source.requests.clear()
    assert replay(db, run_id)["new"] == 2 and count(db, Job) == 0  # dry run
    assert replay(db, run_id, apply=True)["new"] == 2
    again = replay(db, run_id, apply=True)
    assert (again["new"], again["changed"], again["unchanged"]) == (0, 0, 2)
    assert count(db, Job) == 2 and count(db, JobVersion) == 2 and not source.requests


def test_replay_never_overwrites_newer_data(db, source):
    source([item(1)])
    old = last_run(db).id
    source([item(1, title="Renamed")])
    result = replay(db, old, apply=True)
    assert (result["newer_in_database"], result["changed"]) == (1, 0)
    assert jobs(db)["j1"].title == "Renamed"


@pytest.mark.parametrize("failure", [httpx.ConnectError("down"), httpx.Response(500), httpx.Response(200, text="<html>"),
                                     httpx.Response(429, headers={"Retry-After": "600"})])
def test_failed_page_is_resumed_without_refetching(db, source, failure):
    first = source([item(1)], failure, [item(3)])
    assert (first["status"], first["inserted"], first["request_failure"]) == ("partial", 1, 1)
    db.query(SourceRateLimit).delete()
    db.commit()
    second = source([item(1)], [item(2)], [item(3)])
    assert source.requests == [2, 3]
    assert (second["status"], second["inserted"], second["unchanged"]) == ("partial", 2, 1)
    assert not last_run(db).snapshot_verified
    # The next full pass is an ordinary verified snapshot again.
    third = source([item(1)], [item(2)], [item(3)])
    assert source.requests == [1, 2, 3] and third["status"] == "completed" and count(db, Job) == 3


def test_interrupted_run_is_marked_and_its_pages_reused(db, source):
    source([item(1)], httpx.ConnectError("down"))
    run = last_run(db)
    run.status, run.resumable, run.completed_at = "running", False, None  # the process died here
    db.commit()
    source([item(1)], [item(2)])
    assert source.requests == [2]
    assert db.get(IngestionRun, run.id).error_message == "interrupted" and count(db, Job) == 2


def test_old_checkpoints_are_not_resumed(db, source):
    source([item(1)], httpx.ConnectError("down"))
    db.query(RawPage).update({"fetched_at": utcnow() - timedelta(hours=7)})
    db.commit()
    source([item(1)], [item(2)])
    assert source.requests == [1, 2]


def test_quality_metrics_and_quarantine(db, source):
    result = source([item(1), item(1), item(2, url=""), item(3)], [{"title": "no identity"}, item(4)])
    run = last_run(db)
    assert (run.fetched_count, run.valid_count, run.rejected_count, run.duplicate_count, run.unique_count) == (6, 3, 2, 1, 4)
    assert (run.request_count, run.request_failure_count) == (2, 0) and run.duration_ms >= 0
    assert result["status"] == "partial"
    bad = db.scalars(select(QuarantinedRecord).order_by(QuarantinedRecord.id)).all()
    assert [b.reason for b in bad] == ["missing or invalid application URL", "missing identity"]
    assert json.loads(bad[0].record)["slug"] == "j2"


def test_versions_record_only_real_changes(db, source):
    source([item(1)])
    source([item(1)])
    assert [v.change for v in db.scalars(select(JobVersion))] == ["created"]
    source([item(1, title="Staff Engineer")])
    updated = db.scalars(select(JobVersion).order_by(JobVersion.id.desc())).first()
    assert updated.change == "updated" and set(updated.changed_fields) == {"title", "experience_level"}
    assert updated.snapshot["title"] == "Staff Engineer"


def test_job_stored_before_versioning_gets_a_baseline(db, source):
    source([item(1)])
    db.query(JobVersion).delete()
    db.commit()
    source([item(1, title="New title")])
    versions = db.scalars(select(JobVersion).order_by(JobVersion.id)).all()
    assert [(v.change, v.snapshot["title"]) for v in versions] == [("baseline", "Engineer 1"), ("updated", "New title")]


def full(n):
    return [item(i) for i in range(n)]


def test_large_batch_waits_for_approval_and_can_be_reverted(db, source):
    source(full(30))
    db.add(SavedJob(session_id="s", job_id=jobs(db)["j29"].id))
    db.commit()
    results = [source(full(20)) for _ in range(3)]
    assert [(r["deactivated"], r["proposed"]) for r in results] == [(0, 0), (0, 0), (0, 10)]
    assert all(job.active for job in jobs(db).values())
    batch = db.scalar(select(ReconciliationBatch))
    assert (batch.status, batch.job_count, batch.active_before) == ("pending", 10, 30)
    assert reconcile.decide(db, batch.id, "apply") == 10
    assert sum(job.active for job in jobs(db).values()) == 20
    assert count(db, SavedJob) == 1 and count(db, Job) == 30  # nothing is deleted
    with pytest.raises(ValueError):
        reconcile.decide(db, batch.id, "apply")
    assert reconcile.decide(db, batch.id, "revert") == 10
    assert all(job.active and job.missed_snapshots == 0 for job in jobs(db).values())


def test_small_batch_is_applied_and_audited(db, source):
    source(full(20))
    results = [source(full(18)) for _ in range(3)]
    assert results[-1]["deactivated"] == 2
    assert db.scalar(select(ReconciliationBatch.automatic)) is True
    assert count(db, JobVersion, JobVersion.change == "deactivated") == 2
    assert source(full(20))["updated"] == 2
    assert count(db, JobVersion, JobVersion.change == "reactivated") == 2


def test_reseen_jobs_are_not_retired_by_a_stale_proposal(db, source):
    source(full(30))
    for _ in range(3):
        source(full(20))
    batch = db.scalar(select(ReconciliationBatch))
    source(full(30)[:25], httpx.Response(500))  # partial: resets j20-j24, leaves the proposal waiting
    assert db.get(ReconciliationBatch, batch.id).status == "pending"
    assert reconcile.decide(db, batch.id, "apply") == 5
    assert jobs(db)["j20"].active and not jobs(db)["j29"].active


def test_a_recovered_feed_supersedes_the_proposal(db, source):
    source(full(30))
    for _ in range(3):
        source(full(20))
    batch = db.scalar(select(ReconciliationBatch))
    source(full(30))
    assert db.get(ReconciliationBatch, batch.id).status == "superseded"
    with pytest.raises(ValueError):
        reconcile.decide(db, batch.id, "apply")


def test_rejected_batch_starts_the_count_again(db, source):
    source(full(30))
    for _ in range(3):
        source(full(20))
    batch = db.scalar(select(ReconciliationBatch))
    reconcile.decide(db, batch.id, "reject")
    assert source(full(20))["proposed"] == 0


@pytest.mark.parametrize("bad_pages", [
    ([*full(20)], httpx.Response(500)),
    ([*full(20)], httpx.ConnectError("down")),
    ([item(0)],),
])
def test_incomplete_or_shrunken_snapshots_count_nothing(db, source, bad_pages):
    source(full(30))
    source(*bad_pages)
    assert all(job.missed_snapshots == 0 and job.active for job in jobs(db).values())


def test_shrink_guard_no_longer_locks_up_on_accumulated_rows(db, source):
    """The production case: far more active rows than the feed has ever returned in one snapshot."""
    db.add_all(Job(source_name="arbeitnow", source_job_id=f"old{i}", title="t", company_name="c",
                   application_url="https://example.com/x", last_seen_at=utcnow() - timedelta(days=8)) for i in range(60))
    db.commit()
    results = [source(full(20)) for _ in range(4)]
    assert [r["status"] for r in results] == ["completed"] * 4
    assert results[-1]["proposed"] == 60 and results[-1]["deactivated"] == 0


def test_absence_must_also_last_long_enough(db, source, monkeypatch):
    monkeypatch.setattr(settings, "ingestion_min_absence_hours", 24)
    source(full(20))
    for _ in range(4):
        result = source(full(19))
    assert (result["deactivated"], result["proposed"]) == (0, 0)
    db.query(Job).filter(Job.source_job_id == "j19").update({"missing_since": utcnow() - timedelta(hours=25)})
    db.commit()
    assert source(full(19))["deactivated"] == 1


def test_quick_runs_after_an_outage_are_not_enough(db, source, monkeypatch):
    monkeypatch.setattr(settings, "ingestion_min_absence_hours", 24)
    source(full(20))
    db.query(Job).update({"last_seen_at": utcnow() - timedelta(hours=25)})
    db.commit()
    for _ in range(4):
        result = source(full(19))
    assert (result["deactivated"], result["proposed"]) == (0, 0)


def test_resuming_keeps_the_original_page_age(db, source):
    source([item(1)], httpx.Response(500))
    db.query(RawPage).update({"fetched_at": utcnow() - timedelta(hours=5)})
    db.commit()
    source([item(1)], httpx.Response(500))
    assert source.requests == [2]
    latest = db.scalars(select(RawPage).order_by(RawPage.id.desc())).first()
    age = utcnow() - (latest.fetched_at if latest.fetched_at.tzinfo else latest.fetched_at.replace(tzinfo=utcnow().tzinfo))
    assert age > timedelta(hours=4)


def test_refused_page_is_not_resumed(db, source):
    source([item(1)], httpx.Response(404))
    source([item(1)], [item(2)])
    assert source.requests == [1, 2]


def test_interrupted_pagination_is_retried_while_pages_are_fresh(db, source):
    source([item(1)], httpx.ConnectError("down"))
    schedule = db.scalar(select(IngestionSchedule))
    wait = schedule.next_run_at.replace(tzinfo=None) - schedule.last_attempt_at.replace(tzinfo=None)
    assert wait == timedelta(seconds=service.RESUME_DELAY_SECONDS)


@pytest.mark.parametrize("header", ["100", "Wed, 01 Jan 2070 00:00:00 GMT"])
def test_retry_after_is_remembered(db, source, header):
    db.add(SourceRateLimit(source_name="arbeitnow", request_count=0, recent_requests=[]))
    db.commit()
    source([item(1)], httpx.Response(429, headers={"Retry-After": header}))
    with pytest.raises(ratelimit.RateLimited):
        asyncio.run(ratelimit.acquire(db.get_bind(), "arbeitnow", ADAPTERS["arbeitnow"].rate_limit))


def test_reverted_jobs_need_approval_to_be_retired_again(db, source):
    source(full(20))
    for _ in range(3):
        source(full(18))
    reconcile.decide(db, db.scalar(select(ReconciliationBatch.id)), "revert")
    results = [source(full(18)) for _ in range(3)]
    assert (results[-1]["deactivated"], results[-1]["proposed"]) == (0, 2)


def test_operator_commands(db, source, capsys):
    source([item(1), item(2, url=""), item(3)])
    run_id = last_run(db).id
    for args in (["runs"], ["batches"], ["quarantine", str(run_id)], ["replay", str(run_id)], ["prune"]):
        assert cli.main(args) == 0
    assert "invalid application URL" in capsys.readouterr().out
    assert cli.main(["apply", "999"]) == 1
