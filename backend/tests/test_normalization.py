"""Transformation through ingestion, replay, reprocessing and the API, on stored data."""
import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.app.database.db import IngestionRun, Job, JobTransform, JobVersion, SavedJob, utcnow
from backend.app.ingestion import history, service
from backend.app.ingestion.boards import LeverAdapter
from backend.app.ingestion.replay import replay
from backend.app.main import app
from backend.app.transform import cli, dedup, pipeline, quality, reprocess

RealClient = httpx.AsyncClient
HTML = ("<h2>Requirements</h2><ul><li>Python and SQL</li></ul><p>Salary: &euro;50,000 - &euro;60,000 per year</p>"
        "<p>You will mentor interns.</p>")


def listing(i=1, **extra):
    return {"slug": f"j{i}", "title": "Backend Developer", "company_name": "Acme GmbH", "url": f"https://example.com/{i}",
            "description": HTML, "location": "Bangalore", "remote": False, "job_types": ["full time"], **extra}


@pytest.fixture
def serve(db, monkeypatch):
    state = {"data": []}
    handler = lambda request: httpx.Response(200, json={"data": state["data"], "links": {"next": None}})
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: RealClient(transport=httpx.MockTransport(handler), **kw))

    async def no_wait(*args):
        return None

    monkeypatch.setattr(service, "acquire", no_wait)

    def run(*items):
        state["data"] = list(items)
        result = asyncio.run(service.ingest_source(db, "arbeitnow"))
        db.expire_all()
        return result

    return run


def only(db):
    db.expire_all()
    return db.scalar(select(Job))


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def legacy(db):
    """Make stored jobs look as they did before Phase 2."""
    for job in db.scalars(select(Job)):
        pipeline.restore(job)
        job.source_fields = None
    db.commit()
    service.embed_pending(db, "arbeitnow")  # vectors of the markup text
    db.commit()


def test_new_jobs_are_normalized_and_sources_kept(db, serve):
    serve(listing())
    job = only(db)
    assert job.description == HTML and job.description_text.startswith("Requirements\nPython and SQL")
    assert (job.city, job.country, job.location) == ("Bengaluru", "IN", "Bangalore")
    assert (job.experience_level, job.work_mode, job.employment_type) == ("unknown", "unknown", "full_time")
    assert job.source_fields["observed"] == {"experience_level": "mid", "work_mode": "on-site", "employment_type": "unknown"}
    assert job.skills["required"] == ["Python", "SQL"] and (job.salary_min, job.salary_currency) == (50000, "EUR")


def test_unchanged_listing_adds_no_version_and_real_changes_compare_source_values(db, serve):
    serve(listing())
    assert serve(listing())["unchanged"] == 1 and count(db, JobVersion) == 1
    serve(listing(title="Backend Engineer"))
    latest = db.scalars(select(JobVersion).order_by(JobVersion.id.desc())).first()
    assert latest.changed_fields == ["title"]
    assert latest.snapshot["experience_level"] == "mid" and only(db).experience_level == "unknown"


def test_reprocessing_is_a_dry_run_then_idempotent_and_not_an_observation(db, serve):
    serve(listing())
    legacy(db)
    before = only(db)
    frozen = (before.last_seen_at, before.updated_at, before.content_hash, before.missed_snapshots, before.embedding_hash)
    runs, versions = count(db, IngestionRun), count(db, JobVersion)
    dry = reprocess.reprocess(db)
    assert dry["changed_jobs"] == 1 and dry["embeddings_to_regenerate"] == 1
    assert dry["transitions"]["experience_level: mid -> unknown"] == 1
    assert only(db).transform_version == 0 and count(db, JobTransform) == 0

    assert reprocess.reprocess(db, apply=True)["changed_jobs"] == 1
    job = only(db)
    assert job.employment_type == "full_time"  # from the stored raw response
    assert (job.last_seen_at, job.updated_at, job.content_hash, job.missed_snapshots) == frozen[:4]
    assert job.embedding_hash != frozen[4]
    assert (count(db, IngestionRun), count(db, JobVersion), count(db, JobTransform)) == (runs, versions, 1)

    hash_after = job.embedding_hash
    again = reprocess.reprocess(db, apply=True)
    assert (again["changed_jobs"], again["embeddings_to_regenerate"], count(db, JobTransform)) == (0, 0, 1)
    assert only(db).embedding_hash == hash_after


def test_unchanged_text_is_not_reembedded(db, serve):
    serve(listing(description="Plain text already."))
    assert reprocess.reprocess(db)["embeddings_to_regenerate"] == 0


def test_restore_puts_source_values_back(db, serve):
    serve(listing())
    assert reprocess.restore(db) == 1
    job = only(db)
    assert (job.experience_level, job.work_mode, job.description_text, job.city) == ("mid", "on-site", None, None)


def test_replay_applies_the_same_rules(db, serve):
    serve(listing())
    run = db.scalar(select(IngestionRun.id))
    db.query(JobVersion).delete()
    db.query(Job).delete()
    db.commit()
    replay(db, run, apply=True)
    assert only(db).city == "Bengaluru"
    assert replay(db, run, apply=True)["unchanged"] == 1


def add(db, source, i, **values):
    data = dict(source_name=source, source_job_id=str(i), title="Data Engineer", company_name="Acme", location="Bangalore",
                application_url=f"https://{source.replace(':', '-')}.example.com/{i}")
    job = Job(**{**data, **values})
    db.add(job)
    db.commit()
    return job.id


def test_duplicates_are_marked_not_removed(db):
    board = add(db, "lever:acme", 1, location="Bengaluru, India")
    copy = add(db, "arbeitnow", 2, company_name="Acme GmbH", title="Data Engineer (m/w/d)")
    elsewhere = add(db, "arbeitnow", 3, location="Berlin")
    repeat = add(db, "arbeitnow", 4, title="Sales", location="Pune")
    add(db, "arbeitnow", 5, title="Sales", location="Pune")
    db.add(SavedJob(session_id="s", job_id=copy))
    db.commit()
    dry = dedup.find(db)
    assert dry["cross_source_duplicates"] == 1 and dry["repeats_within_one_source"] == 1
    assert db.get(Job, copy).canonical_job_id is None
    for _ in range(2):
        dedup.find(db, apply=True)
    db.expire_all()
    assert db.get(Job, copy).canonical_job_id == board
    assert [db.get(Job, i).canonical_job_id for i in (board, elsewhere, repeat)] == [None] * 3
    assert count(db, Job) == 5 and count(db, SavedJob) == 1
    db.get(Job, board).active = False
    db.commit()
    dedup.find(db, apply=True)
    db.expire_all()
    assert db.get(Job, copy).canonical_job_id is None


def test_quality_report_compares_stored_and_current_rules_without_writing(db, serve):
    serve(listing())
    legacy(db)
    result = quality.report(db)["arbeitnow"]
    assert result["before"]["completeness"]["city"] == 0 and result["after"]["completeness"]["city"] == 100
    assert result["before"]["consistency"]["description_free_of_markup"] == 0
    assert result["after"]["consistency"]["description_free_of_markup"] == 100
    assert only(db).transform_version == 0 and "| completeness | city | 0.0 | 100.0 |" in quality.as_markdown(quality.report(db))


def test_api_search_and_commands(db, serve, capsys):
    serve(listing())
    client = TestClient(app)
    headers = {"X-Session-Id": client.post("/api/session").json()["session_id"]}
    for place in ("Bengaluru", "bangalore", "India"):
        items = client.get("/api/jobs", params={"location": place}, headers=headers).json()["items"]
        assert len(items) == 1, place
    assert items[0]["city"] == "Bengaluru" and "<" not in items[0]["description"] and items[0]["salary_range"] == "EUR 50,000 - 60,000 per year"
    assert client.get("/api/jobs", params={"location": "Germany"}, headers=headers).json()["items"] == []
    for args in (["reprocess"], ["dedup"], ["quality"], ["quality", "--json"]):
        assert cli.main(args) == 0
    assert "Data quality" in capsys.readouterr().out


def versions(db):
    db.expire_all()
    return list(db.scalars(select(JobVersion).order_by(JobVersion.id)))


def test_source_only_changes_are_versioned(db, serve):
    serve(listing(location="Berlin"))
    result = serve(listing(location="Berlin", job_types=["part time"]))
    assert (result["updated"], result["unchanged"]) == (1, 0)
    latest = versions(db)[-1]
    assert (latest.change, latest.changed_fields) == ("updated", ["source.job_types"])
    assert latest.snapshot["source_extra"]["job_types"] == ["part time"]
    assert versions(db)[0].snapshot["source_extra"]["job_types"] == ["full time"]
    assert only(db).employment_type == "part_time"
    assert serve(listing(location="Berlin", job_types=["part time"]))["unchanged"] == 1 and count(db, JobVersion) == 2


def test_reordered_source_values_are_not_a_change(db, serve):
    serve(listing(job_types=["a", "b"]))
    assert serve(listing(job_types=["b", "a"]))["unchanged"] == 1 and count(db, JobVersion) == 1


def test_first_recording_and_normalization_add_no_version(db, serve):
    serve(listing())
    legacy(db)  # stored before source details were kept
    job = only(db)
    updated = job.updated_at
    assert serve(listing())["unchanged"] == 1
    job = only(db)
    assert job.source_fields["extra"]["job_types"] == ["full time"]
    assert (job.transform_version, job.updated_at, count(db, JobVersion)) == (0, updated, 1)
    reprocess.reprocess(db, apply=True)
    assert serve(listing())["unchanged"] == 1 and count(db, JobVersion) == 1
    serve(listing(job_types=["part time"]))
    assert versions(db)[-1].changed_fields == ["source.job_types"]


def test_replay_versions_source_only_changes(db, serve):
    serve(listing())
    serve(listing(job_types=["part time"]))
    run = db.scalar(select(func.max(IngestionRun.id)))
    job = only(db)
    job.source_fields = {**job.source_fields, "extra": {**job.source_fields["extra"], "job_types": ["full time"]}}
    db.query(JobVersion).delete()
    db.commit()
    job = only(db)
    job.last_seen_at = db.get(IngestionRun, run).started_at
    db.commit()
    assert replay(db, run, apply=True)["changed"] == 1
    assert versions(db)[-1].changed_fields == ["source.job_types"]


@pytest.mark.parametrize("change,field", [
    ({"salaryRange": {"min": 60000, "max": 70000, "currency": "EUR", "interval": "per-year-salary"}}, "source.salary"),
    ({"salaryRange": None}, "source.salary"),
    ({"workplaceType": "hybrid"}, "source.workplace"),
    ({"categories": {"location": "Berlin", "commitment": "Part-time"}}, "source.commitment"),
])
def test_lever_pay_workplace_and_commitment_changes_are_versioned(db, change, field):
    adapter = LeverAdapter("acme")
    posting = {"id": "1", "text": "Developer", "hostedUrl": "https://jobs.lever.co/acme/1", "description": "Build things.",
               "workplaceType": "onsite", "categories": {"location": "Berlin", "commitment": "Full-time"},
               "salaryRange": {"min": 50000, "max": 60000, "currency": "EUR", "interval": "per-year-salary"}}
    job = service.new_job(adapter.normalize(posting), utcnow())
    db.add(job)
    db.commit()
    item = adapter.normalize({**posting, **change})
    assert history.extra_changes(job, item["source_extra"]) == [field]
    service._change(db, job, item, None)
    db.commit()
    assert field in versions(db)[-1].changed_fields


def test_raw_pages_from_rejected_or_different_states_are_not_used(db, serve):
    serve(listing())
    legacy(db)
    bad = [{"slug": f"x{i}"} for i in range(3)]
    assert serve(listing(job_types=["part time"]), *bad)["status"] == "rejected"
    reprocess.reprocess(db, apply=True)
    assert only(db).employment_type == "full_time"
    reprocess.restore(db)
    assert only(db).source_fields["extra"]["job_types"] == ["full time"]


def test_duplicate_links_do_not_chain(db):
    shared = "https://shared.example.com/role/1"
    add(db, "arbeitnow", 1, application_url=shared)
    add(db, "remotive", 2, application_url=shared, title="Other", company_name="Other")
    board = add(db, "lever:acme", 3)
    dedup.find(db, apply=True)
    db.expire_all()
    assert {j.canonical_job_id for j in db.scalars(select(Job).where(Job.id != board))} == {board}


def test_quality_uses_raw_source_details_and_agrees_with_reprocess(db, serve):
    serve(listing(location="Berlin", description="Build things.", remote=True, job_types=["full time"]))
    legacy(db)
    assert reprocess.reprocess(db)["transitions"]["employment_type: unknown -> full_time"] == 1
    completeness = quality.report(db)["arbeitnow"]["after"]["completeness"]
    assert completeness["employment_type"] == 100 and completeness["work_mode"] == 100
    assert quality.audit(db)["employment_type"] == {"unknown -> full_time": 1}


def test_source_remote_flag_survives_reprocessing_and_ingestion(db, serve):
    item = listing(location="Berlin", description="Work from our office.", remote=True)
    serve(item)
    assert only(db).work_mode == "remote"
    legacy(db)
    reprocess.reprocess(db, apply=True)
    assert only(db).work_mode == "remote"
    serve({**item, "title": "Backend Developer II"})
    assert only(db).work_mode == "remote"
    assert quality.audit(db)["work_mode"]["source_flag_true_but_not_remote"] == {}


def test_remote_label_without_a_flag_is_dropped_and_explained(db, serve):
    serve(listing(location="Berlin", description="We build remote sensing tools.", remote=False))
    legacy(db)
    assert only(db).work_mode == "remote"  # the old substring rule
    found = quality.audit(db)["work_mode"]
    assert found["changed_from_remote"] == {"arbeitnow: to unknown, source flag not set": 1}
    assert "remote sensing" in found["examples"][0]["text"]


def test_remote_label_is_kept_when_the_source_record_is_gone(db):
    add(db, "arbeitnow", 1, work_mode="remote", description="This role is hybrid.", experience_level="mid",
        employment_type="unknown", required_skills=[])
    reprocess.reprocess(db, apply=True)
    assert only(db).work_mode == "remote"


def test_quality_compares_skills_like_with_like(db, serve):
    serve(listing(description="Sell things.", tags=["Sales", "Marketing"]))
    legacy(db)
    result = quality.report(db)["arbeitnow"]
    for side in ("before", "after"):
        assert result[side]["completeness"]["source_tags"] == 100
        assert result[side]["completeness"]["recognised_skills"] == 0
    assert only(db).required_skills == ["Sales", "Marketing"]
    assert quality.audit(db)["skills"]["top_tags_on_jobs_without_a_recognised_skill"] == {"Sales": 1, "Marketing": 1}


def test_audit_command(db, serve, capsys):
    serve(listing())
    assert cli.main(["audit"]) == 0 and "work_mode" in capsys.readouterr().out
