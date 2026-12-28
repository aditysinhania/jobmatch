"""Recommendations follow the profile and the request, and answers match the cards."""
import json
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.agent import tools
from backend.app.database.db import CandidateProfile, SavedJob
from backend.app.main import app
from backend.app.retrieval.levels import profile_levels, requested_levels
from backend.tests.test_agent_conversation import add_job, chat, script


def student(**extra):
    return CandidateProfile(session_id="s", technical_skills=["Python"], preferred_roles=["Backend"],
                            preferred_locations=[], preferred_experience_levels=[], graduation_year=date.today().year,
                            remote_preference="any", **extra)


def seed(db):
    return {level: add_job(db, level, experience_level=level) for level in ("internship", "entry", "mid", "senior")}


def ids_in(answer):
    return [int(value) for value in re.findall(r"\(#(\d+)\)", answer)]


@pytest.mark.parametrize("message,expected", [
    ("find internships", ["internship"]), ("Entry-level Python roles", ["entry"]),
    ("fresher or intern openings", ["internship", "entry"]), ("senior roles", ["senior"]),
    ("python roles, not senior", []), ("internal tools engineer", []),
])
def test_requested_levels(message, expected):
    assert requested_levels(message) == expected


def test_profile_levels():
    assert profile_levels(student()) == ["internship", "entry", "mid", "unknown"]
    assert profile_levels(CandidateProfile(preferred_experience_levels=["senior"])) == ["senior"]
    assert profile_levels(CandidateProfile(preferred_experience_levels=[])) is None


@pytest.mark.parametrize("message,tool,arguments,allowed", [
    ("find me a job", "get_recommendations", "{}", {"internship", "entry", "mid"}),
    ("python jobs", "search_jobs", '{"query":"python","experience_level":"senior"}', {"internship", "entry", "mid"}),
    ("internship in python", "search_jobs", '{"query":"python"}', {"internship"}),
    ("entry level python", "search_jobs", '{"query":"python","experience_level":"senior"}', {"entry"}),
])
def test_backend_enforces_experience_level(db, monkeypatch, message, tool, arguments, allowed):
    jobs = seed(db)
    script(monkeypatch, (tool, arguments), "Senior roles match your preferences and you know Kubernetes.")
    answer, cards, _ = tools.assistant_action(db, "s", message, student())
    assert {card["experience_level"] for card in cards} == allowed
    assert ids_in(answer) == [card["id"] for card in cards]
    assert "Senior roles match" not in answer and "you know" not in answer
    assert jobs["senior"].id not in ids_in(answer)


def test_skill_gaps_come_only_from_profile_and_listing(db, monkeypatch):
    add_job(db, "k8s").required_skills = ["Python", "Kubernetes"]
    db.commit()
    script(monkeypatch, ("search_jobs", '{"query":"python"}'), "You already know Kubernetes.")
    answer, cards, _ = tools.assistant_action(db, "s", "what skills am I missing for python roles?", student())
    assert "On your profile: Python" in answer
    assert re.search(r"not on your profile: [^\n]*Kubernetes", answer)
    assert "already know" not in answer
    # A follow-up that calls no tool is still answered from stored data.
    script(monkeypatch, "Yes, you know Kubernetes well.")
    known = [{"id": cards[0]["id"]}]
    answer, again, _ = tools.assistant_action(db, "s", "do I know Kubernetes?", student(), known_jobs=known)
    assert "Kubernetes is not listed on your stored profile." in answer and "well" not in answer
    assert [card["id"] for card in again] == [cards[0]["id"]]


def test_listing_text_cannot_inject_markup(db, monkeypatch):
    add_job(db, "x").title = "**Dev** [click](https://evil.test) <br>"
    db.commit()
    script(monkeypatch, ("search_jobs", '{"query":"python"}'), "")
    answer = tools.assistant_action(db, "s", "python", student())[0]
    assert "\\[click\\]" in answer and "\\<br\\>" in answer


def test_answer_survives_a_failed_follow_up_model_call(db, monkeypatch):
    add_job(db)
    script(monkeypatch, ("search_jobs", '{"query":"python"}'))  # the second call raises
    answer, cards, _ = tools.assistant_action(db, "s", "python", student())
    assert cards and ids_in(answer) == [cards[0]["id"]]


def test_agent_save_is_reported_to_the_client(db, monkeypatch):
    job = add_job(db)
    script(monkeypatch, ("search_jobs", '{"query":"python"}'), "", ("save_job", json.dumps({"job_id": job.id})), "")
    client = TestClient(app)
    headers = {"X-Session-Id": client.post("/api/session").json()["session_id"]}
    first = chat(client, headers, "python jobs")
    assert first["saved_job_ids"] == []
    second = chat(client, headers, "save the first one", first["conversation_id"])
    assert second["saved_job_ids"] == [job.id] and [j["id"] for j in second["jobs"]] == [job.id]
    assert second["answer"].startswith("Saved")
    assert [j["id"] for j in client.get("/api/saved-jobs", headers=headers).json()] == [job.id]
    history = client.get(f"/api/agent/conversations/{first['conversation_id']}", headers=headers).json()
    assert [m["role"] for m in history["messages"]] == ["user", "assistant"] * 2
    other = {"X-Session-Id": client.post("/api/session").json()["session_id"]}
    assert client.get(f"/api/agent/conversations/{first['conversation_id']}", headers=other).status_code == 404


@pytest.mark.parametrize("error,status", [(type("APITimeoutError", (Exception,), {})("secret-key-123"), 504),
                                          (RuntimeError("secret-key-123"), 502)])
def test_assistant_errors_are_safe(db, monkeypatch, caplog, error, status):
    def boom(*args, **kwargs):
        raise error

    monkeypatch.setattr("backend.app.main.assistant_action", boom)
    client = TestClient(app)
    headers = {"X-Session-Id": client.post("/api/session").json()["session_id"]}
    response = client.post("/api/agent/chat", headers=headers, json={"message": "hi"})
    assert response.status_code == status and "secret" not in response.text and "secret" not in caplog.text


def test_malformed_tool_call_is_retried_once():
    calls = []

    def create(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("Error code: 400 tool_use_failed")
        return "ok"

    from types import SimpleNamespace
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    assert tools._complete(client, messages=[]) == "ok" and len(calls) == 2
