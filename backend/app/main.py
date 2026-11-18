from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.agent.tools import GroqNotConfigured, assistant_action, serialize_job
from backend.app.core.config import settings
from backend.app.database.db import CandidateProfile, Conversation, ConversationMessage, IngestionRun, Job, SavedJob, SessionLocal, UserSession, get_db, init_db
from backend.app.ingestion.service import ingest_all_sources
from backend.app.retrieval.search import search_jobs
from backend.app.retrieval.embeddings import embed_text, embedding_hash, embedding_text
from backend.app.schemas.api import ChatRequest, ChatResponse, IngestionSummary, JobOut, ProfileIn, ProfileOut, ResumeOut, SearchRequest, SessionOut

app = FastAPI(title=settings.app_name, version="0.1.0", description="Grounded AI job discovery APIs for JobMatch Agent")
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


def require_session(x_session_id: str | None) -> str:
    if not x_session_id:
        raise HTTPException(status_code=401, detail="X-Session-Id is required")
    return x_session_id


def to_job_out(job: Job, score: float | None = None, explanation: str | None = None) -> JobOut:
    return JobOut.model_validate(serialize_job(job, score, explanation))


def seed_demo_jobs(db: Session) -> None:
    if db.scalar(select(Job.id).limit(1)):
        return
    now = utcnow()
    fallback = [
        ("remotive", "preview-python-fastapi", "Backend Engineer — Python & FastAPI", "Northstar Labs", "Build API products for a small platform team. You will own FastAPI services, PostgreSQL data models, background jobs, and observability.", ["Python", "FastAPI", "PostgreSQL", "Docker"], "Remote", "remote", "Full-time", "entry"),
        ("remotive", "preview-react-product", "Product Engineer — React", "Common Thread", "Work across a React and TypeScript product surface with designers and backend engineers. Strong product thinking and frontend fundamentals matter.", ["React", "TypeScript", "JavaScript", "CSS"], "Remote — US & Canada", "remote", "Full-time", "mid"),
        ("arbeitnow", "preview-ml-starter", "Junior Machine Learning Engineer", "Signal Works", "Join an applied ML team building evaluation pipelines, feature services, and Python tooling for customer-facing models.", ["Python", "Machine Learning", "SQL", "Pandas"], "Berlin / Hybrid", "hybrid", "Full-time", "entry"),
        ("arbeitnow", "preview-data-analyst", "Data Analyst — Growth", "Wavelength", "Turn product and marketing data into decisions. Partner with growth teams on dashboards, experiments, SQL analysis, and clear communication.", ["SQL", "Analytics", "Tableau", "Python"], "Remote — Europe", "remote", "Full-time", "mid"),
        ("remotive", "preview-java-spring", "Java Developer — Spring Boot", "Fjord Systems", "Design reliable services in Java and Spring Boot, collaborate on APIs, and contribute to a team that values thoughtful code reviews.", ["Java", "Spring Boot", "REST APIs", "PostgreSQL"], "Stockholm / Hybrid", "hybrid", "Full-time", "mid"),
        ("remotive", "preview-design-intern", "Product Design Intern", "Good Form", "Learn in a cross-functional product studio, supporting user research, flows, prototypes, and design system upkeep.", ["Figma", "Prototyping", "User Research"], "Remote", "remote", "Internship", "internship"),
        ("arbeitnow", "preview-platform-devops", "Platform Engineer", "Orbit Cloud", "Improve developer infrastructure with Kubernetes, Terraform, CI/CD, and pragmatic reliability practices.", ["Kubernetes", "Terraform", "AWS", "CI/CD"], "London / On-site", "on-site", "Full-time", "senior"),
        ("remotive", "preview-content-strategy", "Content Strategist — B2B SaaS", "Northstar Labs", "Shape the editorial engine for a growing SaaS company with customer stories, thought leadership, and measurable distribution.", ["Content Strategy", "SEO", "Research"], "Remote", "remote", "Contract", "mid"),
    ]
    for source, source_id, title, company, description, skills, location, mode, employment, level in fallback:
        vector_text = embedding_text(title=title, company_name=company, description=description, required_skills=skills, location=location)
        db.add(Job(source_name=source, source_job_id=source_id, title=title, company_name=company, description=description, required_skills=skills, preferred_skills=[], location=location, work_mode=mode, employment_type=employment, experience_level=level, application_url="https://remotive.com/" if source == "remotive" else "https://www.arbeitnow.com/", publication_date=now - timedelta(days=len(fallback) % 5), last_seen_at=now, content_hash=hashlib.sha256(description.encode()).hexdigest(), embedding_hash=embedding_hash(vector_text), embedding_vector=embed_text(vector_text), inferred_fields=["experience_level"], active=True))
    db.commit()


@app.on_event("startup")
def startup() -> None:
    init_db()
    with SessionLocal() as db:
        seed_demo_jobs(db)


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
def get_session(x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> SessionOut:
    session_id = require_session(x_session_id)
    record = db.scalar(select(UserSession).where(UserSession.session_id == session_id))
    if not record or record.expires_at < utcnow():
        raise HTTPException(status_code=401, detail="Session expired")
    record.last_seen_at = utcnow()
    db.commit()
    return SessionOut(session_id=record.session_id, expires_at=record.expires_at)


@app.get("/api/jobs", response_model=dict)
def list_jobs(query: str = "", skills: str = "", location: str | None = None, work_mode: str | None = None, employment_type: str | None = None, experience_level: str | None = None, company: str | None = None, source: str | None = None, date_posted: str | None = None, sort: str = "relevance", page: int = Query(1, ge=1), page_size: int = Query(12, ge=1, le=50), x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    session_id = require_session(x_session_id)
    profile = profile_for(db, session_id)
    skills_list = [x.strip() for x in skills.split(",") if x.strip()]
    ranked, total = search_jobs(db, query=query, skills=skills_list, location=location, work_mode=work_mode, employment_type=employment_type, experience_level=experience_level, company=company, source=source, date_posted=date_posted, sort=sort, page=page, page_size=page_size, profile=profile)
    return {"items": [to_job_out(job, score, explanation) for job, score, explanation in ranked], "total": total, "page": page, "page_size": page_size, "sources": ["remotive", "arbeitnow"]}


@app.get("/api/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: Session = Depends(get_db)) -> JobOut:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return to_job_out(job)


@app.post("/api/jobs/search", response_model=dict)
def search_jobs_endpoint(payload: SearchRequest, x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    session_id = require_session(x_session_id)
    profile = profile_for(db, session_id)
    params = payload.model_dump(exclude_none=True)
    params["profile"] = profile
    ranked, total = search_jobs(db, **params)
    return {"items": [to_job_out(job, score, explanation) for job, score, explanation in ranked], "total": total, "page": payload.page, "page_size": payload.page_size, "sources": ["remotive", "arbeitnow"]}


@app.get("/api/profile", response_model=ProfileOut)
def get_profile(x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> ProfileOut:
    profile = profile_for(db, require_session(x_session_id))
    return ProfileOut.model_validate(profile)


@app.put("/api/profile", response_model=ProfileOut)
def update_profile(payload: ProfileIn, x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> ProfileOut:
    profile = profile_for(db, require_session(x_session_id))
    for key, value in payload.model_dump().items():
        setattr(profile, key, value)
    db.commit()
    db.refresh(profile)
    return ProfileOut.model_validate(profile)


@app.post("/api/profile/resume", response_model=ResumeOut)
def parse_resume(payload: dict, x_session_id: str | None = Header(default=None)) -> ResumeOut:
    require_session(x_session_id)
    text = str(payload.get("resume_text", ""))
    lower = text.lower()
    known = ["python", "fastapi", "django", "react", "typescript", "javascript", "java", "spring boot", "sql", "postgresql", "docker", "kubernetes", "machine learning", "pandas", "aws", "figma"]
    found = [skill.title() if skill != "sql" else "SQL" for skill in known if skill in lower]
    roles = []
    for role in ["backend", "frontend", "data analyst", "machine learning", "product engineer"]:
        if role in lower:
            roles.append(role.title())
    profile = ProfileIn(full_name="Your profile", technical_skills=found, preferred_roles=roles, work_experience=text[:1200], resume_text=text)
    return ResumeOut(extracted=profile)


@app.get("/api/saved-jobs", response_model=list[JobOut])
def saved_jobs(x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> list[JobOut]:
    session_id = require_session(x_session_id)
    saved = db.scalars(select(SavedJob).where(SavedJob.session_id == session_id).order_by(SavedJob.saved_at.desc())).all()
    return [to_job_out(item.job) for item in saved]


@app.post("/api/saved-jobs/{job_id}", response_model=JobOut)
def save_job(job_id: int, x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> JobOut:
    session_id = require_session(x_session_id)
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if not db.scalar(select(SavedJob).where(SavedJob.session_id == session_id, SavedJob.job_id == job_id)):
        db.add(SavedJob(session_id=session_id, job_id=job_id))
        db.commit()
    return to_job_out(job)


@app.delete("/api/saved-jobs/{job_id}")
def unsave_job(job_id: int, x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    session_id = require_session(x_session_id)
    saved = db.scalar(select(SavedJob).where(SavedJob.session_id == session_id, SavedJob.job_id == job_id))
    if saved:
        db.delete(saved)
        db.commit()
    return {"status": "removed"}


@app.post("/api/agent/chat", response_model=ChatResponse)
def agent_chat(payload: ChatRequest, x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> ChatResponse:
    session_id = require_session(x_session_id)
    profile = profile_for(db, session_id)
    conversation = db.get(Conversation, payload.conversation_id) if payload.conversation_id else None
    if not conversation or conversation.session_id != session_id:
        conversation = Conversation(session_id=session_id, title=payload.message[:80])
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
    db.add(ConversationMessage(conversation_id=conversation.id, role="user", content=payload.message))
    try:
        answer, jobs, trace = assistant_action(db, session_id, payload.message, profile)
    except GroqNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Groq agent request failed: {str(exc)[:200]}") from exc
    db.add(ConversationMessage(conversation_id=conversation.id, role="assistant", content=answer, job_ids=[j["id"] for j in jobs]))
    db.commit()
    return ChatResponse(conversation_id=conversation.id, answer=answer, jobs=[JobOut.model_validate(j) for j in jobs], tool_trace=trace)


@app.get("/api/agent/history")
def agent_history(x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    session_id = require_session(x_session_id)
    conversations = db.scalars(select(Conversation).where(Conversation.session_id == session_id).order_by(Conversation.updated_at.desc())).all()
    return {"items": [{"id": c.id, "title": c.title, "updated_at": c.updated_at} for c in conversations]}


@app.delete("/api/agent/history")
def clear_history(x_session_id: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    session_id = require_session(x_session_id)
    conversations = db.scalars(select(Conversation).where(Conversation.session_id == session_id)).all()
    for conversation in conversations:
        db.delete(conversation)
    db.commit()
    return {"status": "cleared"}


@app.post("/api/admin/ingest", response_model=list[IngestionSummary])
async def ingest(x_admin_token: str | None = Header(default=None), db: Session = Depends(get_db)) -> list[IngestionSummary]:
    if x_admin_token != settings.admin_token:
        raise HTTPException(status_code=403, detail="Invalid admin token")
    return [IngestionSummary(**summary) for summary in await ingest_all_sources(db)]


frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
public_dir = Path(__file__).resolve().parents[2] / "public"
if frontend_dist.exists():
    app.mount("/assets", StaticFiles(directory=frontend_dist / "assets"), name="assets")


@app.get("/manus-routes.json")
def route_manifest():
    manifest = public_dir / "manus-routes.json"
    if manifest.exists():
        return FileResponse(manifest, media_type="application/json")
    raise HTTPException(status_code=404, detail="Route manifest not found")


@app.get("/{path:path}")
def frontend(path: str):
    if path.startswith(("api/", "health", "ready")):
        raise HTTPException(status_code=404, detail="Not found")
    index = frontend_dist / "index.html"
    if index.exists():
        return FileResponse(index)
    return {"message": "Frontend build not found. Run npm run build in frontend/."}
