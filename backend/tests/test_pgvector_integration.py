import os

import pytest
from sqlalchemy import create_engine, text


@pytest.mark.skipif(not os.getenv("PGVECTOR_TEST_DATABASE_URL"), reason="PGVECTOR_TEST_DATABASE_URL is not configured")
def test_pgvector_extension_and_vector_column():
    engine = create_engine(os.environ["PGVECTOR_TEST_DATABASE_URL"])
    with engine.connect() as connection:
        assert connection.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first() is not None
        column_type = connection.execute(text("SELECT data_type FROM information_schema.columns WHERE table_name='jobs' AND column_name='embedding_vector'")).scalar_one()
        assert column_type == "USER-DEFINED"
