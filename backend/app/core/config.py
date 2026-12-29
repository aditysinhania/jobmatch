from functools import lru_cache
from urllib.parse import unquote, urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _is_placeholder(value: str) -> bool:
    lowered = value.lower()
    return any(marker in lowered for marker in ("change-me", "changeme", "replace", "local-admin", "password"))


class Settings(BaseSettings):
    app_name: str = "JobMatch Agent"
    environment: str = "development"
    database_url: str = "sqlite:///./jobmatch.db"
    secret_key: str = "change-me-in-production"
    session_ttl_hours: int = 168
    frontend_origin: str = "*"
    groq_api_key: str | None = None
    groq_model: str = "llama-3.1-8b-instant"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_timeout_seconds: float = 20.0
    groq_max_retries: int = 2
    # Cosine similarity a job needs to count as a semantic match. Tune with evals/similarity_probe.py.
    search_min_similarity: float = 0.3
    # Above this, a semantic match needs no shared words.
    search_strong_similarity: float = 0.6
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dimensions: int = 384
    embedding_cache_dir: str = ".cache/fastembed"
    admin_token: str = "local-admin-token"
    ingestion_interval_hours: int = 6
    ingestion_max_retries: int = 3
    ingestion_retry_backoff_seconds: float = 2.0
    ingestion_max_pages: int = 50
    # Deactivation safety: a listing must be absent from this many consecutive verified snapshots...
    ingestion_missed_snapshots_before_deactivation: int = 3
    # ...and for at least this long, so that back-to-back manual runs are not separate evidence.
    ingestion_min_absence_hours: int = 24
    # A snapshot under this fraction of the recent verified snapshots is not trusted.
    ingestion_min_snapshot_ratio: float = 0.5
    # A batch above both limits waits for approval (python -m backend.app.ingestion.cli).
    ingestion_approval_fraction: float = 0.1
    ingestion_approval_min_jobs: int = 5
    ingestion_raw_retention_days: int = 30
    ingestion_resume_max_age_minutes: int = 360
    # Comma-separated board tokens, optionally "token=Company name". Empty means the source is off.
    greenhouse_boards: str = ""
    lever_boards: str = ""
    ashby_boards: str = ""
    ingestion_embedding_batch_size: int = 32
    worker_poll_seconds: int = 60

    @field_validator("embedding_dimensions")
    @classmethod
    def validate_embedding_dimensions(cls, value: int) -> int:
        if value != 384:
            raise ValueError("JobMatch Agent requires 384-dimensional embeddings")
        return value
    request_timeout_seconds: float = 12.0

    @property
    def is_production(self) -> bool:
        # Fail safe: an unrecognised environment name gets production checks.
        return self.environment.strip().lower() not in {"development", "dev", "test"}

    @model_validator(mode="after")
    def validate_production_secrets(self):
        if not self.is_production:
            return self
        problems = []
        for name, minimum in (("secret_key", 32), ("admin_token", 24)):
            value = getattr(self, name)
            if len(value) < minimum or _is_placeholder(value):
                problems.append(f"{name.upper()} must be a random value of at least {minimum} characters")
        if self.database_url.startswith("postgres"):
            password = unquote(urlsplit(self.database_url).password or "")
            if len(password) < 12 or _is_placeholder(password):
                problems.append("the database password must be at least 12 characters and not a default")
        if self.frontend_origin.strip() in {"", "*"}:
            problems.append("FRONTEND_ORIGIN must name the site's origin, not '*'")
        if problems:
            raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self

    # hide_input_in_errors keeps secrets out of startup logs.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
