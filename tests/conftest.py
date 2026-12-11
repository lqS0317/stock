"""PostgreSQL test isolation."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest
from psycopg import sql
from dotenv import load_dotenv

from paper_observer.journal import store


load_dotenv(Path(__file__).resolve().parents[1] / ".env.postgres")
_TEST_URL = os.environ.get("PAPER_OBSERVER_TEST_DATABASE_URL", "")
_REAL_CONNECT = store.connect


@pytest.fixture(autouse=True)
def isolated_postgres(monkeypatch: pytest.MonkeyPatch):
    if not _TEST_URL:
        pytest.fail("PAPER_OBSERVER_TEST_DATABASE_URL is required")

    suffix = uuid4().hex
    paper_schema = f"test_paper_{suffix}"
    live_schema = f"test_live_{suffix}"
    admin = _REAL_CONNECT(_TEST_URL)
    admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(paper_schema)))
    admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(live_schema)))
    separator = "&" if "?" in _TEST_URL else "?"
    paper_url = (
        f"{_TEST_URL}{separator}options={quote(f'-csearch_path={paper_schema}')}"
    )
    live_url = (
        f"{_TEST_URL}{separator}options={quote(f'-csearch_path={live_schema}')}"
    )

    monkeypatch.setenv("PAPER_OBSERVER_DATABASE_URL", paper_url)
    monkeypatch.setenv("PAPER_OBSERVER_LIVE_DATABASE_URL", live_url)
    connections = []

    def test_connect(database_url: str | Path):
        value = str(database_url)
        if not value.startswith(("postgresql://", "postgres://")):
            value = paper_url
        elif value == _TEST_URL:
            value = paper_url
        conn = _REAL_CONNECT(value)
        connections.append(conn)
        return conn

    monkeypatch.setattr(store, "connect", test_connect)
    for database_url in (paper_url, live_url):
        conn = test_connect(database_url)
        store.init_db(conn)
    yield
    for conn in connections:
        conn.close()
    admin.execute(
        sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(paper_schema))
    )
    admin.execute(
        sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(live_schema))
    )
    admin.close()
