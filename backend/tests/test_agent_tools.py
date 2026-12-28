from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.agent import tools
from backend.app.core.config import settings
from backend.app.database.db import Base, CandidateProfile, Job


class FakeClient:
    def __init__(self, **kwargs):
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            call = SimpleNamespace(id="call-1", function=SimpleNamespace(name="search_jobs", arguments='{"query":"Python backend"}'))
            message = SimpleNamespace(content=None, tool_calls=[call])
        else:
            message = SimpleNamespace(content="I found a grounded Python backend role.", tool_calls=[])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def test_groq_agent_executes_a_search_tool(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(CandidateProfile(session_id="session-1", technical_skills=["Python"], preferred_roles=["Backend Engineer"]))
        db.add(Job(source_name="remotive", source_job_id="job-1", title="Python Backend Engineer", company_name="Acme", description="FastAPI role", required_skills=["Python"], application_url="https://example.com", active=True, embedding_vector=[0.0] * 384))
        db.commit()
        monkeypatch.setattr(settings, "groq_api_key", "test-key")
        monkeypatch.setattr("openai.OpenAI", FakeClient)
        monkeypatch.setattr(tools, "search_jobs", lambda *args, **kwargs: ([(db.scalar(__import__('sqlalchemy').select(Job)), 0.8, "semantic fit")], 1))
        answer, jobs, trace = tools.assistant_action(db, "session-1", "Find Python backend roles", db.scalar(__import__('sqlalchemy').select(CandidateProfile)))
        assert "Python Backend Engineer" in answer and f"(#{jobs[0]['id']})" in answer
        assert trace == ["search_jobs"]
        assert jobs[0]["title"] == "Python Backend Engineer"
