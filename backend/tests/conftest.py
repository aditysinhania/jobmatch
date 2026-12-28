"""Unit tests run on SQLite; set DATABASE_URL to a PostgreSQL *test* database for integration.

No test touches the network or downloads a model.
"""
import os
import tempfile

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/jobmatch_test.db")

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.app.database import db as database
from backend.app.ingestion import service


def fake_vectors(texts):
    return [[0.1] * 384 for _ in texts]


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    monkeypatch.setattr(service, "embed_texts", fake_vectors)


@pytest.fixture
def db():
    name = database.engine.url.database or ""
    # These fixtures wipe every table, so refuse anything that is not clearly a test database.
    assert "test" in name, f"DATABASE_URL must point at a test database, not {name!r}"
    if database.IS_POSTGRES:
        with database.engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    database.Base.metadata.drop_all(database.engine)
    database.Base.metadata.create_all(database.engine)
    with Session(database.engine, expire_on_commit=False) as session:
        yield session
