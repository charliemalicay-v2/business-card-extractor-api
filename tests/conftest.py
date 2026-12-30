import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, make_url, text

# Tests truncate tables, so they must never reach the development database. This has to run
# before anything imports app.config, which reads DATABASE_URL once at import time.
_TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/business_cards_test"
)
_TEST_DATABASE_NAME = make_url(_TEST_DATABASE_URL).database or ""
if not _TEST_DATABASE_NAME.endswith("_test"):
    raise pytest.UsageError(f"TEST_DATABASE_URL must name a database ending in '_test', got {_TEST_DATABASE_NAME!r}.")
os.environ["DATABASE_URL"] = _TEST_DATABASE_URL

from sqlalchemy.orm import Session  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.services.image_storage import ImageStorage  # noqa: E402
from app.services.image_storage.local_storage import LocalImageStorage  # noqa: E402


@pytest.fixture(scope="session")
def test_database():
    """Creates the test database if needed and migrates it to head."""
    server_url = make_url(_TEST_DATABASE_URL).set(database="postgres")
    engine = create_engine(server_url, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        exists = connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": _TEST_DATABASE_NAME}
        )
        if not exists:
            connection.execute(text(f'CREATE DATABASE "{_TEST_DATABASE_NAME}"'))
    engine.dispose()

    # A subprocess keeps Alembic's logging configuration out of the test process.
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=Path(__file__).parent.parent, check=True
    )


@pytest.fixture
def db_session(test_database):
    session: Session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.execute(text("TRUNCATE TABLE business_cards"))
        session.commit()
        session.close()


@pytest.fixture
def image_storage(tmp_path) -> ImageStorage:
    return LocalImageStorage(str(tmp_path))
