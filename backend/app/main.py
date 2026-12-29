from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.app.agent.history import load_context
from backend.app.agent.tools import GroqNotConfigured, assistant_action, serialize_job
from backend.app.api.deps import as_utc, current_session, session_id as session_dependency
from backend.app.core.config import settings
from backend.app.database.db import CandidateProfile, Conversation, ConversationMessage, Job, SavedJob, UserSession, get_db, init_db
from backend.app.ingestion.service import request_run
from backend.app.ingestion.registry import ADAPTERS
from backend.app.retrieval.search import search
from backend.app.services.dashboard import dashboard, source_health
from backend.app.services.resume import merge_resume
from backend.app.schemas.api import ChatRequest, ChatResponse, IngestionSummary, JobOut, ProfileIn, ProfileOut, ProfileUpdate, ResumeIn, ResumeOut, SearchRequest, SessionOut, Sort, DatePosted

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title=settings.app_name, version="0.1.0", description="Grounded AI job discovery APIs for JobMatch Agent", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[settings.frontend_origin] if settings.frontend_origin != "*" else ["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def profile_for(db: Session, session_id: str) -> CandidateProfile:
    profile = db.scalar(select(CandidateProfile).where(CandidateProfile.session_id == session_id))
    if not profile:
        profile = CandidateProfile(session_id=session_id)
        db.add(profile)
        db.commit()
        db.refresh(profile)
    return profile


def to_job_out(job: Job, score: float | None = None, explanation: str | None = None) -> JobOut:
    return JobOut.model_validate(serialize_job(job, score, explanation))


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": settings.app_name}


@app.get("/ready")
def ready(db: Session = Depends(get_db)) -> dict:
    db.execute(select(Job.id).limit(1))
    return {"status": "ready", "database": "connected"}


@app.post("/api/session", response_model=SessionOut)
def create_session(db: Session = Depends(get_db)) -> SessionOut:
    session_id = secrets.token_urlsafe(32)
    expires_at = utcnow() + timedelta(hours=settings.session_ttl_hours)
    db.add(UserSession(session_id=session_id, expires_at=expires_at))
    db.commit()
    return SessionOut(session_id=session_id, expires_at=expires_at)


@app.get("/api/session", response_model=SessionOut)
def get_session(record: UserSession = Depends(current_session)) -> SessionOut:
    return SessionOut(session_id=record.session_id, expires_at=as_utc(record.expires_at))


def run_search(db: Session, params: SearchRequest, session_id: str) -> dict:
    profile = profile_for(db, session_id)
    values = params.model_dump()
    result = search(db, profile=profile, **values)
    return {"items": [to_job_out(job, score, explanation) for job, score, explanation in result.items],
            "total": result.total, "capped": result.capped, "profile_levels": result.profile_levels,
            "page": params.page, "page_size": params.page_size, "sources": list(ADAPTERS)}


@app.get("/api/jobs", response_model=dict)
def list_jobs(query: str = Query("", max_length=500), skills: str = Query("", max_length=1000), location: str | None = Query(None, max_length=200), work_mode: str | None = None, employment_type: str | None = None, experience_level: str | None = None, company: str | None = Query(None, max_length=200), source: str | None = None, date_posted: DatePosted | None = None, sort: Sort = "relevance", page: int = Query(1, ge=1, le=1000), page_size: int = Query(12, ge=1, le=50), session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> dict:
    params = SearchRequest(query=query, skills=[x.strip() for x in skills.split(",") if x.strip()][:20], location=location, work_mode=work_mode, employment_type=employment_type, experience_level=experience_level, company=company, source=source, date_posted=date_posted, sort=sort, page=page, page_size=page_size)
    return run_search(db, params, session_id)


@app.get("/api/jobs/facets")
def job_facets(db: Session = Depends(get_db)) -> dict:
    """Filter options that actually exist among active jobs."""
    def values(column, limit=20):
        rows = db.execute(select(column, func.count()).where(Job.active.is_(True), column.is_not(None), column != "")
                          .group_by(column).order_by(func.count().desc()).limit(limit))
        return [{"value": value, "count": count} for value, count in rows]

    return {"sources": values(Job.source_name), "work_modes": values(Job.work_mode),
            "employment_types": values(Job.employment_type), "experience_levels": values(Job.experience_level),
            "locations": values(Job.location, 50)}


@app.get("/api/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: Session = Depends(get_db)) -> JobOut:
    job = db.get(Job, job_id) if 0 < job_id < 2**31 else None
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return to_job_out(job)


@app.post("/api/jobs/search", response_model=dict)
def search_jobs_endpoint(payload: SearchRequest, session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> dict:
    return run_search(db, payload, session_id)


@app.get("/api/dashboard")
def get_dashboard(session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> dict:
    profile = profile_for(db, session_id)
    has_signal = bool(profile.technical_skills or profile.preferred_roles)
    result = search(db, profile=profile, sort="recommended", page_size=20) if has_signal else None
    return dashboard(db, profile, session_id, [job for job, _, _ in result.items] if result else [])


@app.get("/api/sources")
def get_sources(db: Session = Depends(get_db)) -> dict:
    return {"items": source_health(db)}


@app.get("/api/profile", response_model=ProfileOut)
def get_profile(session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> ProfileOut:
    profile = profile_for(db, session_id)
    return ProfileOut.model_validate(profile)


@app.put("/api/profile", response_model=ProfileOut)
def update_profile(payload: ProfileUpdate, session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> ProfileOut:
    profile = profile_for(db, session_id)
    for key, value in payload.model_dump().items():
        setattr(profile, key, value)
    db.commit()
    db.refresh(profile)
    return ProfileOut.model_validate(profile)


@app.post("/api/profile/resume", response_model=ResumeOut)
def parse_resume(payload: ResumeIn, session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> ResumeOut:
    """Suggest profile additions from a resume. Nothing is saved until the user saves the profile."""
    existing = ProfileIn.model_validate(profile_for(db, session_id), from_attributes=True)
    return ResumeOut(extracted=merge_resume(existing, payload.resume_text))


@app.get("/api/saved-jobs", response_model=list[JobOut])
def saved_jobs(session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> list[JobOut]:
    saved = db.scalars(select(SavedJob).where(SavedJob.session_id == session_id).order_by(SavedJob.saved_at.desc())).all()
    return [to_job_out(item.job) for item in saved]


@app.post("/api/saved-jobs/{job_id}", response_model=JobOut)
def save_job(job_id: int, session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> JobOut:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if not db.scalar(select(SavedJob).where(SavedJob.session_id == session_id, SavedJob.job_id == job_id)):
        db.add(SavedJob(session_id=session_id, job_id=job_id))
        db.commit()
    return to_job_out(job)


@app.delete("/api/saved-jobs/{job_id}")
def unsave_job(job_id: int, session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> dict:
    saved = db.scalar(select(SavedJob).where(SavedJob.session_id == session_id, SavedJob.job_id == job_id))
    if saved:
        db.delete(saved)
        db.commit()
    return {"status": "removed"}


@app.post("/api/agent/chat", response_model=ChatResponse)
def agent_chat(payload: ChatRequest, session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> ChatResponse:
    profile = profile_for(db, session_id)
    conversation = db.get(Conversation, payload.conversation_id) if payload.conversation_id else None
    if not conversation or conversation.session_id != session_id:
        conversation = Conversation(session_id=session_id, title=payload.message[:80])
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
    history, known_jobs = load_context(db, conversation.id)
    try:
        answer, jobs, trace = assistant_action(db, session_id, payload.message, profile, history=history, known_jobs=known_jobs)
    except GroqNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        status = getattr(exc, "status_code", None)
        # Log what is needed to diagnose, but no request bodies, prompts or keys.
        logger.error("assistant request failed type=%s status=%s request_id=%s", type(exc).__name__, status, getattr(exc, "request_id", None))
        if status == 429:
            raise HTTPException(status_code=429, detail="The assistant is busy. Please wait a moment and try again.") from exc
        if "Timeout" in type(exc).__name__:
            raise HTTPException(status_code=504, detail="The assistant took too long to reply. Please try again.") from exc
        raise HTTPException(status_code=502, detail="The assistant request failed. Please try again.") from exc
    conversation.updated_at = utcnow()
    db.add(ConversationMessage(conversation_id=conversation.id, role="user", content=payload.message))
    db.add(ConversationMessage(conversation_id=conversation.id, role="assistant", content=answer, job_ids=[j["id"] for j in jobs]))
    db.commit()
    saved_ids = list(db.scalars(select(SavedJob.job_id).where(SavedJob.session_id == session_id)))
    return ChatResponse(conversation_id=conversation.id, answer=answer, jobs=[JobOut.model_validate(j) for j in jobs], tool_trace=trace, saved_job_ids=saved_ids)


@app.get("/api/agent/history")
def agent_history(session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> dict:
    conversations = db.scalars(select(Conversation).where(Conversation.session_id == session_id).order_by(Conversation.updated_at.desc())).all()
    return {"items": [{"id": c.id, "title": c.title, "updated_at": c.updated_at} for c in conversations]}


@app.get("/api/agent/conversations/{conversation_id}")
def get_conversation(conversation_id: int, session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> dict:
    conversation = db.get(Conversation, conversation_id) if 0 < conversation_id < 2**31 else None
    if not conversation or conversation.session_id != session_id:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = db.scalars(select(ConversationMessage).where(ConversationMessage.conversation_id == conversation.id).order_by(ConversationMessage.id)).all()
    ids = {i for message in messages for i in message.job_ids or []}
    jobs = {job.id: job for job in db.scalars(select(Job).where(Job.id.in_(ids)))} if ids else {}
    return {"id": conversation.id, "title": conversation.title,
            "messages": [{"role": x.role, "content": x.content, "jobs": [to_job_out(jobs[i]) for i in x.job_ids or [] if i in jobs]} for x in messages]}


@app.delete("/api/agent/history")
def clear_history(session_id: str = Depends(session_dependency), db: Session = Depends(get_db)) -> dict:
    conversations = db.scalars(select(Conversation).where(Conversation.session_id == session_id)).all()
    for conversation in conversations:
        # Explicit: SQLite does not cascade, and it can reuse conversation ids.
        db.execute(delete(ConversationMessage).where(ConversationMessage.conversation_id == conversation.id))
        db.delete(conversation)
    db.commit()
    return {"status": "cleared"}


@app.post("/api/admin/ingest", response_model=list[IngestionSummary], status_code=202)
def ingest(x_admin_token: str | None = Header(default=None), db: Session = Depends(get_db)) -> list[IngestionSummary]:
    """Queue a run. The worker executes it under the same locks and rate limits as scheduled runs."""
    if not secrets.compare_digest((x_admin_token or "").encode(), settings.admin_token.encode()):
        raise HTTPException(status_code=403, detail="Invalid admin token")
    for source_name in ADAPTERS:
        request_run(db, source_name)
    return [IngestionSummary(source=name, status="queued", fetched=0, inserted=0, updated=0, deactivated=0) for name in ADAPTERS]


frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/assets", StaticFiles(directory=frontend_dist / "assets"), name="assets")


@app.get("/{path:path}")
def frontend(path: str):
    if path.startswith(("api/", "health", "ready")):
        raise HTTPException(status_code=404, detail="Not found")
    index = frontend_dist / "index.html"
    if index.exists():
        return FileResponse(index)
    return {"message": "Frontend build not found. Run npm run build in frontend/."}
