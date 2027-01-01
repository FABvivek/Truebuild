import os

import pytest

from app.config import settings
from app.db import connect, create_tables


@pytest.fixture(autouse=True)
def ignore_real_settings(monkeypatch):
    """Keep tests away from the real secrets and database in .env."""
    monkeypatch.setattr(settings, "github_token", "server-secret-token")
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "github_client_id", "test-client-id")
    monkeypatch.setattr(settings, "github_client_secret", "test-client-secret")
    monkeypatch.setattr(settings, "app_url", "https://testserver")


@pytest.fixture
def database(ignore_real_settings, monkeypatch):
    """Use the Postgres test database, or skip the test if there is none."""
    url = os.getenv("TEST_DATABASE_URL", "")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    monkeypatch.setattr(settings, "database_url", url)
    create_tables()
    yield
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE github_login = 'test-user'")
        conn.execute("DELETE FROM recruiter_profiles WHERE github_login IN ('test-user', 'sample:aman', 'sample:neha')")
        conn.execute("DELETE FROM key_checks WHERE github_login = 'test-user'")
        conn.execute("DELETE FROM github_cache WHERE cache_key LIKE %s", ["%test-user%"])
