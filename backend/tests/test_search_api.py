"""Server-side search: filters, sorting, pagination, relevance and the dashboard."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.app.database.db import IngestionRun, IngestionSchedule, Job, utcnow
from backend.app.main import app
from backend.app.retrieval import search

NOW = datetime.now(timezone.utc)


def unit(axis):
    vector = [0.0] * 384
    vector[axis] = 1.0
    return vector


@pytest.fixture
def client(db, monkeypatch):
    # Queries point along axis 0, job vectors along axis 1, so only keywords can match unless a test says otherwise.
    monkeypatch.setattr(search, "embed_text", lambda _: unit(0))
    client = TestClient(app)
    client.headers["X-Session-Id"] = client.post("/api/session").json()["session_id"]
    return client


def add(db, key, title="Engineer", days=None, vector=None, **extra):
    values = dict(source_name="remotive", company_name="Acme", description="", required_skills=[], location="Remote",
                  work_mode="remote", employment_type="full_time", experience_level="mid") | extra
    job = Job(source_job_id=key, title=title, application_url=f"https://example.com/{key}", active=True,
              publication_date=None if days is None else NOW - timedelta(days=days),
              embedding_vector=vector or unit(1), **values)
    db.add(job)
    db.commit()
    return job


def keys(response):
    assert response.status_code == 200, response.text
    return [item["source_job_id"] for item in response.json()["items"]]


@pytest.mark.parametrize("param,value,field,match,other", [
    ("location", "india", "location", "Bengaluru, India", "Berlin"),
    ("experience_level", "internship", "experience_level", "internship", "senior"),
    ("employment_type", "contract", "employment_type", "contract", "full_time"),
    ("work_mode", "hybrid", "work_mode", "hybrid", "remote"),
    ("company", "Globex", "company_name", "Globex", "Acme"),
    ("source", "arbeitnow", "source_name", "arbeitnow", "remotive"),
])
def test_each_filter_is_applied_by_the_server(db, client, param, value, field, match, other):
    add(db, "yes", **{field: match})
    add(db, "no", **{field: other})
    assert keys(client.get("/api/jobs", params={param: value})) == ["yes"]


def test_date_filter_and_wildcards_are_literal(db, client):
    add(db, "new", days=2, location="100% remote")
    add(db, "old", days=20)
    assert keys(client.get("/api/jobs", params={"date_posted": "7d"})) == ["new"]
    assert keys(client.get("/api/jobs", params={"location": "%"})) == ["new"]
    assert client.get("/api/jobs", params={"date_posted": "forever"}).status_code == 422
    assert client.get("/api/jobs", params={"sort": "random"}).status_code == 422


def test_browsing_paginates_all_jobs_newest_first(db, client):
    for i in range(7):
        add(db, str(i), days=i)
    add(db, "undated")
    pages = [client.get("/api/jobs", params={"page": p, "page_size": 3}) for p in (1, 2, 3)]
    assert [keys(p) for p in pages] == [["0", "1", "2"], ["3", "4", "5"], ["6", "undated"]]
    assert pages[0].json()["total"] == 8 and pages[0].json()["items"][0]["relevance_score"] is None


def test_latest_orders_every_match_not_just_the_most_relevant(db, client, monkeypatch):
    monkeypatch.setattr(search, "CANDIDATE_LIMIT", 2)
    for i in range(5):
        add(db, str(i), title="Python Engineer", days=10 - i)
    add(db, "unrelated", title="Chef", days=0)
    response = client.get("/api/jobs", params={"query": "python", "sort": "latest", "page_size": 2})
    assert keys(response) == ["4", "3"] and response.json()["total"] == 5
    relevance = client.get("/api/jobs", params={"query": "python"}).json()
    assert relevance["capped"] and relevance["total"] == 2


@pytest.mark.parametrize("sort", ["relevance", "latest"])
def test_irrelevant_query_returns_nothing(db, client, sort):
    add(db, "1", title="Python Engineer", description="We weave data")
    response = client.get("/api/jobs", params={"query": "underwater basket weaving", "sort": sort})
    assert keys(response) == [] and response.json()["total"] == 0


def test_close_embeddings_match_without_shared_words(db, client):
    add(db, "near", title="Programmer", vector=unit(0))
    add(db, "far", title="Chef")
    assert keys(client.get("/api/jobs", params={"query": "software developer"})) == ["near"]


def test_long_profile_matches_jobs_that_share_only_some_terms(db, client):
    profile = {"technical_skills": ["Python", "FastAPI", "Spring Boot", "Kafka", "Terraform"], "preferred_roles": ["Data Engineer"]}
    assert client.put("/api/profile", json=profile).status_code == 200
    add(db, "python", title="Python Developer")
    add(db, "spring", title="Developer", required_skills=["Spring Boot"])
    add(db, "senior", title="Python Developer", experience_level="senior")
    add(db, "chef", title="Chef", description="spring menu")
    client.put("/api/profile", json=profile | {"graduation_year": NOW.year})
    assert sorted(keys(client.get("/api/jobs", params={"sort": "recommended"}))) == ["python", "spring"]
    # An explicit filter overrides the profile default.
    assert keys(client.get("/api/jobs", params={"sort": "recommended", "experience_level": "senior"})) == ["senior"]


def test_facets_and_dashboard_report_stored_data(db, client):
    add(db, "1", title="Python Developer", required_skills=["Python", "Docker"])
    add(db, "2", source_name="arbeitnow", work_mode="hybrid")
    facets = client.get("/api/jobs/facets").json()
    assert {f["value"] for f in facets["work_modes"]} == {"remote", "hybrid"}
    success = utcnow() - timedelta(hours=1)
    db.add(IngestionRun(source_name="remotive", status="completed", completed_at=success))
    db.add(IngestionSchedule(source_name="remotive", last_success_at=success))
    db.add(IngestionRun(source_name="arbeitnow", status="partial", completed_at=success, error_message="internal detail"))
    db.commit()
    client.put("/api/profile", json={"technical_skills": ["Python"]})
    response = client.get("/api/dashboard")
    data = response.json()
    assert (data["active_jobs"], data["saved_jobs"], data["profile"]["percent"]) == (2, 0, 12)
    assert {s["name"]: s["health"] for s in data["sources"]} == {"remotive": "healthy", "arbeitnow": "degraded"}
    assert data["skill_gaps"] == [{"skill": "Docker", "jobs": 1}] and "internal detail" not in response.text


@pytest.mark.parametrize("body,status", [
    ({"graduation_year": ""}, 200), ({"email": ""}, 200), ({"graduation_year": 1800}, 422),
    ({"email": "nope"}, 422), ({"remote_preference": "moon"}, 422), ({"full_name": "x" * 181}, 422),
    ({"preferred_experience_levels": ["entry"], "preferred_employment_types": ["contract"],
      "preferred_locations": ["Pune"], "remote_preference": "onsite"}, 200),
])
def test_profile_validation(db, client, body, status):
    assert client.put("/api/profile", json=body).status_code == status
