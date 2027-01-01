"""These tests need a real Postgres database, set in TEST_DATABASE_URL."""

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app import db
from app.db import connect, create_tables, database_status
from app.main import app

pytestmark = pytest.mark.usefixtures("database")


def test_creating_tables_twice_is_safe():
    create_tables()
    assert database_status() == "ok"


def test_each_table_saves_and_returns_a_row():
    with connect() as conn:
        session = conn.execute(
            "INSERT INTO sessions (token_hash, github_login, expires_at)"
            " VALUES ('test-hash', 'test-user', now() + interval '1 hour')"
            " RETURNING github_login"
        ).fetchone()
        cached = conn.execute(
            "INSERT INTO github_cache (cache_key, data, expires_at)"
            " VALUES ('test-key', %s, now() + interval '1 hour') RETURNING data",
            [Jsonb({"repos": 2})],
        ).fetchone()
        saved = conn.execute(
            "INSERT INTO recruiter_profiles (share_id, github_login, profile, expires_at)"
            " VALUES ('test-id', 'test-user', %s, now() + interval '1 hour')"
            " RETURNING profile",
            [Jsonb({"skills": ["Python"]})],
        ).fetchone()
        conn.rollback()  # Leave nothing behind in the test database.

    assert session == {"github_login": "test-user"}
    assert cached == {"data": {"repos": 2}}
    assert saved == {"profile": {"skills": ["Python"]}}


def test_missing_tables_are_explained(monkeypatch):
    # An empty schema looks the same as a new database.
    def connect_without_tables():
        conn = connect()
        conn.execute("SET LOCAL search_path TO pg_temp")
        return conn

    monkeypatch.setattr(db, "connect", connect_without_tables)
    monkeypatch.setattr("app.key_checks.connect", connect_without_tables)
    assert database_status() == "tables missing"

    response = TestClient(app).get("/verify")
    assert response.status_code == 503
    assert "python -m app.db" in response.text
