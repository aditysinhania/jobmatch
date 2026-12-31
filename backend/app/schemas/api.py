from datetime import datetime
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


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
    country: str | None = None
    region: str | None = None
    city: str | None = None
    eligibility: list[str] = []
    skills: dict[str, list[str]] | None = None
    salary_min: float | None = None
    salary_max: float | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    level_basis: str | None = None
    duplicate_of: int | None = None


Sort = Literal["relevance", "latest", "recommended"]
DatePosted = Literal["", "24h", "7d", "30d"]


class SearchRequest(BaseModel):
    query: str = Field("", max_length=500)
    skills: list[Annotated[str, Field(max_length=100)]] = Field([], max_length=20)
    location: str | None = Field(None, max_length=200)
    work_mode: str | None = None
    employment_type: str | None = None
    experience_level: str | None = None
    company: str | None = Field(None, max_length=200)
    source: str | None = None
    date_posted: DatePosted | None = None
    sort: Sort = "relevance"
    page: int = Field(1, ge=1, le=1000)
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


Item = Annotated[str, Field(max_length=100)]


class ProfileUpdate(ProfileIn):
    """Limits apply to writes only, so existing rows can always be read."""
    full_name: str = Field("Your profile", max_length=180)
    email: str | None = Field(None, max_length=240, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    degree: str = Field("", max_length=160)
    graduation_year: int | None = Field(None, ge=1950, le=2100)
    technical_skills: list[Item] = Field([], max_length=100)
    soft_skills: list[Item] = Field([], max_length=100)
    preferred_roles: list[Item] = Field([], max_length=30)
    preferred_locations: list[Item] = Field([], max_length=30)
    preferred_employment_types: list[Item] = Field([], max_length=10)
    preferred_experience_levels: list[Literal["internship", "entry", "mid", "senior"]] = []
    remote_preference: Literal["any", "remote", "hybrid", "onsite"] = "any"
    work_experience: str = Field("", max_length=20_000)
    education: str = Field("", max_length=5_000)
    career_interests: str = Field("", max_length=5_000)
    resume_text: str = Field("", max_length=50_000)

    @field_validator("graduation_year", "email", mode="before")
    @classmethod
    def blank_is_unknown(cls, value):
        return None if value == "" else value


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
    saved_job_ids: list[int] = []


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
