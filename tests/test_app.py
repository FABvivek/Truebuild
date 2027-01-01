import re

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

client = TestClient(app)

# Nothing listens on port 1, so connecting always fails.
UNREACHABLE = "postgresql://user:db-password@127.0.0.1:1/none"


def test_home_page_shows_sign_in_and_marks_samples_as_coming_soon():
    response = client.get("/")
    assert response.status_code == 200
    assert 'href="/auth/login"' in response.text
    for label in ["Try sample: Aman", "Try sample: Neha"]:
        assert f"{label} <span>Coming soon</span>" in response.text


def test_stylesheet_link_has_a_version_and_loads():
    link = re.search(r'href="(/static/style\.css\?v=\w{8})"', client.get("/").text).group(1)
    assert client.get(link).status_code == 200


def test_home_page_loads_when_database_is_down(monkeypatch):
    monkeypatch.setattr(settings, "database_url", UNREACHABLE)
    assert client.get("/").status_code == 200


def test_health_reports_database_down_without_showing_secrets(monkeypatch):
    monkeypatch.setattr(settings, "github_token", "test-secret")
    monkeypatch.setattr(settings, "database_url", UNREACHABLE)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "github_token_set": True,
        "database": "unavailable",
    }
    assert "test-secret" not in response.text
    assert "db-password" not in response.text


def test_health_when_database_is_not_configured():
    assert client.get("/health").json()["database"] == "not configured"
