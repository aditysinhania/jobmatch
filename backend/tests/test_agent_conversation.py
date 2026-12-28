import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.app.agent import tools
from backend.app.core.config import settings
from backend.app.database.db import CandidateProfile, ConversationMessage, Job, SavedJob
from backend.app.main import app
from backend.app.retrieval import search


def add_job(db, key="1", **extra):
    job = Job(source_name="remotive", source_job_id=key, title=f"Python Engineer {key}", company_name="Acme",
              description="<p>FastAPI &amp; SQL</p>", required_skills=["Python"],
              application_url=f"https://example.com/{key}", active=True, embedding_vector=[0.1] * 384, **extra)
    db.add(job)
    db.commit()
    return job


def script(monkeypatch, *turns):
    """Each turn is answer text, or a (tool name, raw JSON arguments) call."""
    requests, queue = [], list(turns)

    def create(**kwargs):
        requests.append(json.loads(json.dumps(kwargs["messages"])))
        turn = queue.pop(0)
        calls = []
        if isinstance(turn, tuple):
            calls = [SimpleNamespace(id=f"c{len(requests)}", function=SimpleNamespace(name=turn[0], arguments=turn[1]))]
            turn = None
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=turn, tool_calls=calls))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr("openai.OpenAI", lambda **_: client)
    monkeypatch.setattr(settings, "groq_api_key", "test-key")
    monkeypatch.setattr(search, "embed_text", lambda _: [0.1] * 384)
    return requests


def test_save_job_reports_missing_job(db):
    result, jobs = tools._tool_result(db, "s", "save_job", {"job_id": 999}, CandidateProfile(session_id="s"))
    assert result["saved"] is False and jobs == []


@pytest.mark.parametrize("name,arguments", [
    ("save_job", {}), ("save_job", {"job_id": "abc"}), ("save_job", {"job_id": -1}), ("save_job", {"job_id": 2**40}),
    ("compare_jobs", {"job_ids": "1"}), ("compare_jobs", {"job_ids": []}), ("search_jobs", {"work_mode": "moon"}),
    ("search_jobs", {"limit": "many"}), ("search_jobs", ["not an object"]),
])
def test_invalid_tool_arguments_return_an_error(db, name, arguments):
    result, jobs = tools._tool_result(db, "s", name, arguments, CandidateProfile(session_id="s"))
    assert "Invalid arguments" in result["error"] and jobs == []


def test_common_model_argument_shapes_are_accepted(db, monkeypatch):
    seen = {}
    monkeypatch.setattr(tools, "search_jobs", lambda _db, **kw: (seen.update(kw) or [], 0))
    tools._tool_result(db, "s", "search_jobs", {"query": None, "skills": "python, sql", "location": "",
                                                "experience_level": "Fresher", "work_mode": "onsite", "limit": 50}, None)
    assert seen["skills"] == ["python", "sql"] and seen["location"] is None
    assert (seen["experience_levels"], seen["work_mode"], seen["page_size"]) == (["entry"], "on-site", 5)


def chat(client, headers, message, conversation_id=None):
    return client.post("/api/agent/chat", headers=headers, json={"message": message, "conversation_id": conversation_id}).json()


def test_follow_up_gets_history_and_can_save_a_shown_job(db, monkeypatch):
    job = add_job(db)
    requests = script(monkeypatch, ("search_jobs", '{"query":"python"}'), f"See job {job.id}.",
                      ("save_job", json.dumps({"job_id": job.id})), "Saved.")
    client = TestClient(app)
    headers = {"X-Session-Id": client.post("/api/session").json()["session_id"]}
    first = chat(client, headers, "find python jobs")
    chat(client, headers, "save the first one", first["conversation_id"])
    system, *rest = requests[2]
    assert [m["content"] for m in rest][::2] == ["find python jobs", "save the first one"]
    assert f"(#{job.id})" in rest[1]["content"]
    assert f'"id": {job.id}' in system["content"]
    assert db.scalar(select(func.count()).select_from(SavedJob)) == 1
    assert db.scalar(select(func.count()).select_from(ConversationMessage)) == 4


def test_another_session_cannot_read_a_conversation(db, monkeypatch):
    requests = script(monkeypatch, "first", "second")
    client = TestClient(app)
    a, b = ({"X-Session-Id": client.post("/api/session").json()["session_id"]} for _ in range(2))
    first = chat(client, a, "private words")
    assert chat(client, b, "hi", first["conversation_id"])["conversation_id"] != first["conversation_id"]
    assert "private words" not in json.dumps(requests[1])


def test_model_cannot_save_an_unshown_job_or_claim_it_did(db, monkeypatch):
    job = add_job(db)
    requests = script(monkeypatch, ("save_job", json.dumps({"job_id": job.id})), "I saved it for you.")
    answer, jobs, _ = tools.assistant_action(db, "s", "hello", None)
    assert "has not been shown" in requests[1][-1]["content"]
    assert answer.startswith("Not saved:") and jobs == []
    assert db.scalar(select(func.count()).select_from(SavedJob)) == 0


def test_free_text_cannot_carry_invented_links(db, monkeypatch):
    script(monkeypatch, "Apply at https://fake.example/apply.")
    assert tools.assistant_action(db, "s", "hello", None)[0] == "Apply at [link removed]."


def test_html_is_removed_from_what_the_model_reads(db, monkeypatch):
    add_job(db)
    requests = script(monkeypatch, ("search_jobs", '{"query":"python"}'), "ok")
    tools.assistant_action(db, "s", "python", None)
    assert "FastAPI & SQL" in requests[1][-1]["content"] and "<p>" not in requests[1][-1]["content"]


@pytest.mark.parametrize("sort", ["latest", "relevance"])
def test_missing_publication_dates_sort_last(db, monkeypatch, sort):
    monkeypatch.setattr(search, "embed_text", lambda _: [0.1] * 384)
    add_job(db, "undated")
    add_job(db, "old", publication_date=datetime(2025, 1, 1, tzinfo=timezone.utc))
    add_job(db, "new", publication_date=datetime(2026, 1, 1, tzinfo=timezone.utc))
    db.expire_all()
    ranked, total = search.search_jobs(db, sort=sort)
    assert total == 3
    if sort == "latest":
        assert [job.source_job_id for job, _, _ in ranked] == ["new", "old", "undated"]


def test_url_check_handles_parentheses_and_lookalikes():
    url = "https://example.com/dev-(m-w-d)"
    assert tools._remove_unknown_urls(f"[Apply]({url}).", {url}) == f"[Apply]({url})."
    assert tools._remove_unknown_urls(f"{url}.evil.test", {url}) == "[link removed]"
