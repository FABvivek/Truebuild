import pytest

from app.config import settings


@pytest.fixture(autouse=True)
def ignore_real_settings(monkeypatch):
    """Keep tests away from the real token and database in .env."""
    monkeypatch.setattr(settings, "github_token", "")
    monkeypatch.setattr(settings, "database_url", "")
