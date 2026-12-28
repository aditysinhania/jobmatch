from functools import lru_cache
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_dimensions: int = 384
    embedding_cache_dir: str = ".cache/fastembed"
    admin_token: str = "local-admin-token"
    ingestion_interval_hours: int = 6
    ingestion_max_retries: int = 3
    ingestion_retry_backoff_seconds: float = 2.0
    ingestion_max_pages: int = 50
    # Deactivation safety: a listing must be absent from this many consecutive complete snapshots.
    ingestion_missed_snapshots_before_deactivation: int = 2
    # A snapshot smaller than this fraction of the active listings is not trusted for deactivation.
    ingestion_min_snapshot_ratio: float = 0.5
    ingestion_embedding_batch_size: int = 32
    worker_poll_seconds: int = 60

    @field_validator("embedding_dimensions")
    @classmethod
    def validate_embedding_dimensions(cls, value: int) -> int:
        if value != 384:
            raise ValueError("JobMatch Agent requires 384-dimensional embeddings")
        return value
    request_timeout_seconds: float = 12.0

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
