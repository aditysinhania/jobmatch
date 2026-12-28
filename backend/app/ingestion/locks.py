"""One ingestion run per source at a time.

PostgreSQL uses a session-level advisory lock on a dedicated connection, so it works across
processes and is released automatically if the process dies. SQLite (local development only)
falls back to an in-process lock.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import text

_local_locks: set[str] = set()


@contextmanager
def source_lock(bind, source_name: str) -> Iterator[bool]:
    if bind.dialect.name != "postgresql":
        if source_name in _local_locks:
            yield False
            return
        _local_locks.add(source_name)
        try:
            yield True
        finally:
            _local_locks.discard(source_name)
        return
    params = {"key": f"jobmatch:ingest:{source_name}"}
    with bind.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        acquired = connection.execute(text("SELECT pg_try_advisory_lock(hashtext(:key))"), params).scalar_one()
        try:
            yield acquired
        finally:
            if acquired:
                connection.execute(text("SELECT pg_advisory_unlock(hashtext(:key))"), params)
