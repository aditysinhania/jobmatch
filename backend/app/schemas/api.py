from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    source_name: str
    source_job_id: str
    title: str
    company_name: str
    description: str
    required_skills: list[str] = []
    preferred_skills: list[str] = []
    location: str | None = None
    work_mode: str = "unknown"
    employment_type: str = "unknown"
    experience_level: str = "unknown"
    salary_range: str | None = None
    application_url: str
    company_website: str | None = None
    publication_date: datetime | None = None
    active: bool = True
    relevance_score: float | None = None
    match_explanation: str | None = None


class SearchRequest(BaseModel):
    query: str = ""
    skills: list[str] = []
    location: str | None = None
    work_mode: str | None = None
    employment_type: str | None = None
    experience_level: str | None = None
    company: str | None = None
    source: str | None = None
    date_posted: str | None = None
    sort: str = "relevance"
    page: int = Field(1, ge=1)
    page_size: int = Field(12, ge=1, le=50)


class ProfileIn(BaseModel):
    full_name: str = "Your profile"
    email: str | None = None
    education: str = ""
    degree: str = ""
    graduation_year: int | None = None
    work_experience: str = ""
    technical_skills: list[str] = []
    soft_skills: list[str] = []
    preferred_roles: list[str] = []
    preferred_locations: list[str] = []
    preferred_employment_types: list[str] = []
    preferred_experience_levels: list[str] = []
    remote_preference: str = "any"
    career_interests: str = ""
    resume_text: str = ""


class ProfileOut(ProfileIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    session_id: str
    updated_at: datetime


class SessionOut(BaseModel):
    session_id: str
    expires_at: datetime


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: int | None = None


class ChatResponse(BaseModel):
    conversation_id: int
    answer: str
    jobs: list[JobOut] = []
    tool_trace: list[str] = []


class ResumeIn(BaseModel):
    resume_text: str = Field("", max_length=50_000)


class ResumeOut(BaseModel):
    extracted: ProfileIn
    review_required: bool = True


class IngestionSummary(BaseModel):
    source: str
    status: str
    fetched: int
    inserted: int
    updated: int
    deactivated: int
    unchanged: int = 0
    rejected: int = 0
    embedding_failed: int = 0
    error: str | None = None
