from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.api.deps import as_utc
from backend.app.database.db import UserSession, utcnow
from backend.app.main import app

PROTECTED = [("get", "/api/session"), ("get", "/api/jobs"), ("post", "/api/jobs/search"), ("get", "/api/profile"),
             ("put", "/api/profile"), ("post", "/api/profile/resume"), ("get", "/api/saved-jobs"),
             ("post", "/api/saved-jobs/1"), ("delete", "/api/saved-jobs/1"), ("post", "/api/agent/chat"),
             ("get", "/api/agent/history"), ("delete", "/api/agent/history")]


def new_session(client):
    return {"X-Session-Id": client.post("/api/session").json()["session_id"]}


@pytest.mark.parametrize("method,path", PROTECTED)
def test_every_session_route_rejects_unknown_and_expired_sessions(db, method, path):
    client = TestClient(app)
    body = {"json": {"message": "hi"} if "chat" in path else {}} if method in {"post", "put"} else {}
    for headers in ({}, {"X-Session-Id": "forged"}):
        assert client.request(method, path, headers=headers, **body).status_code == 401
    headers = new_session(client)
    db.scalar(select(UserSession)).expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert client.request(method, path, headers=headers, **body).status_code == 401


def test_using_a_session_extends_it(db):
    client = TestClient(app)
    headers = new_session(client)
    row = db.scalar(select(UserSession))
    row.last_seen_at = utcnow() - timedelta(hours=1)
    row.expires_at = utcnow() + timedelta(minutes=1)
    db.commit()
    assert client.get("/api/session", headers=headers).status_code == 200
    db.expire_all()
    assert as_utc(db.scalar(select(UserSession)).expires_at) > utcnow() + timedelta(hours=100)


def test_resume_suggestions_never_replace_profile_values(db):
    client = TestClient(app)
    headers = new_session(client)
    saved = {"full_name": "Asha", "degree": "B.Tech", "career_interests": "data", "technical_skills": ["python", "Kafka"],
             "preferred_roles": ["SDE"], "work_experience": "Intern at X"}
    client.put("/api/profile", json=saved, headers=headers)
    out = client.post("/api/profile/resume", headers=headers, json={
        "resume_text": "Data Engineer. Python, JavaScript, PostgreSQL"}).json()["extracted"]
    assert out["technical_skills"] == ["python", "Kafka", "JavaScript", "PostgreSQL"]
    assert out["preferred_roles"] == ["SDE", "Data Engineer"]
    for key in ("full_name", "degree", "career_interests", "work_experience"):
        assert out[key] == saved[key]
    assert client.get("/api/profile", headers=headers).json()["technical_skills"] == ["python", "Kafka"]
    assert client.post("/api/profile/resume", headers=headers, json={"resume_text": "x" * 50_001}).status_code == 422
