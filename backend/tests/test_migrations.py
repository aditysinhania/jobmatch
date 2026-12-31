"""Migrations against fresh and existing databases, using throwaway PostgreSQL databases."""
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from backend.app.database import db as database

pytestmark = pytest.mark.skipif(not database.IS_POSTGRES, reason="needs a PostgreSQL DATABASE_URL")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def scratch():
    name = f"test_migrate_{uuid.uuid4().hex[:8]}"
    admin = create_engine(database.engine.url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))
    url = database.engine.url.set(database=name)
    engine = create_engine(url)
    yield engine, url.render_as_string(hide_password=False)
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))


def alembic(url, *args):
    result = subprocess.run([sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", *args], cwd=ROOT,
                            env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]


def scalar(engine, sql):
    with engine.connect() as connection:
        return connection.execute(text(sql)).scalar()


def test_fresh_database_matches_models(scratch):
    _, url = scratch
    alembic(url, "upgrade", "head")
    alembic(url, "check")


def insert_job(connection, source, source_id, url):
    return connection.execute(text(
        "INSERT INTO jobs (source_name, source_job_id, title, company_name, description, application_url, "
        "last_seen_at, created_at, updated_at, active) VALUES (:s, :i, 't', 'c', 'd', :u, now(), now(), now(), true) "
        "RETURNING id"), {"s": source, "i": source_id, "u": url}).scalar_one()


def test_existing_database_keeps_real_data(scratch):
    engine, url = scratch
    alembic(url, "upgrade", "0002_semantic_ingestion")
    with engine.begin() as connection:
        demo = insert_job(connection, "remotive", "preview-python-fastapi", "https://remotive.com/")
        real = insert_job(connection, "remotive", "123", "https://remotive.com/remote-jobs/dev-123")
        # Same id as a demo row but a real URL: must survive.
        lookalike = insert_job(connection, "arbeitnow", "preview-ml-starter", "https://www.arbeitnow.com/jobs/x")
        for job_id in (demo, real, lookalike):
            connection.execute(text("INSERT INTO saved_jobs (session_id, job_id, saved_at) VALUES ('s', :j, now())"), {"j": job_id})
        connection.execute(text("INSERT INTO ingestion_runs (source_name, status, started_at) VALUES ('remotive', 'completed', now())"))

    alembic(url, "upgrade", "head")
    alembic(url, "check")
    assert scalar(engine, "SELECT array_agg(id ORDER BY id) FROM jobs") == [real, lookalike]
    assert scalar(engine, "SELECT array_agg(job_id ORDER BY job_id) FROM saved_jobs") == [real, lookalike]
    assert scalar(engine, "SELECT count(*) FROM ingestion_runs") == 1
    assert scalar(engine, "SELECT count(*) FROM demo_jobs_backup") == 1

    alembic(url, "downgrade", "0003_ingestion_reliability")
    assert scalar(engine, "SELECT count(*) FROM jobs") == 3
    assert scalar(engine, "SELECT count(*) FROM saved_jobs") == 3
    alembic(url, "upgrade", "head")


def test_database_created_by_old_startup_code_can_upgrade(scratch):
    engine, url = scratch
    alembic(url, "upgrade", "0002_semantic_ingestion")
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))
    alembic(url, "upgrade", "head")


def test_existing_sessions_get_a_grace_period(scratch):
    engine, url = scratch
    alembic(url, "upgrade", "0004_remove_demo_jobs")
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO sessions (session_id, expires_at, created_at, last_seen_at) "
                                "VALUES ('old', now() - interval '30 days', now(), now())"))
    alembic(url, "upgrade", "head")
    assert scalar(engine, "SELECT expires_at > now() + interval '1 day' FROM sessions")


def test_offline_sql_can_be_generated(scratch):
    alembic(scratch[1], "upgrade", "head", "--sql")


def test_ingestion_audit_migration_keeps_data_and_reverses(scratch):
    engine, url = scratch
    alembic(url, "upgrade", "0006_search_vector")
    with engine.begin() as connection:
        job = insert_job(connection, "arbeitnow", "a", "https://example.com/a")
        connection.execute(text("INSERT INTO saved_jobs (session_id, job_id, saved_at) VALUES ('s', :j, now())"), {"j": job})
        connection.execute(text("INSERT INTO ingestion_runs (source_name, status, started_at) VALUES ('arbeitnow', 'completed', now())"))
    alembic(url, "upgrade", "head")
    alembic(url, "check")
    assert scalar(engine, "SELECT count(*) FROM saved_jobs") == 1
    assert scalar(engine, "SELECT snapshot_verified FROM ingestion_runs") is False
    alembic(url, "downgrade", "0006_search_vector")
    assert scalar(engine, "SELECT count(*) FROM jobs") == 1
    alembic(url, "upgrade", "head")


def test_normalized_fields_migration_keeps_data_and_restores_source_values(scratch):
    engine, url = scratch
    alembic(url, "upgrade", "0007_ingestion_audit")
    with engine.begin() as connection:
        job = insert_job(connection, "arbeitnow", "a", "https://example.com/a")
        connection.execute(text("INSERT INTO saved_jobs (session_id, job_id, saved_at) VALUES ('s', :j, now())"), {"j": job})
    alembic(url, "upgrade", "head")
    alembic(url, "check")
    assert scalar(engine, "SELECT transform_version FROM jobs") == 0 and scalar(engine, "SELECT description FROM jobs") == "d"
    with engine.begin() as connection:
        connection.execute(text("UPDATE jobs SET transform_version = 1, experience_level = 'unknown', "
                                "source_fields = '{\"observed\": {\"experience_level\": \"mid\"}}'"))
    alembic(url, "downgrade", "0007_ingestion_audit")
    assert scalar(engine, "SELECT experience_level FROM jobs") == "mid"
    assert scalar(engine, "SELECT count(*) FROM saved_jobs") == 1
    alembic(url, "upgrade", "head")
