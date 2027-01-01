from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

client = TestClient(app)


def test_home_page_shows_buttons_as_coming_soon():
    response = client.get("/")
    assert response.status_code == 200
    for label in ["Sign in with GitHub", "Try sample: Aman", "Try sample: Neha"]:
        assert f"{label} <span>Coming soon</span>" in response.text


def test_stylesheet_loads():
    assert client.get("/static/style.css").status_code == 200


def test_health_never_shows_the_token(monkeypatch):
    monkeypatch.setattr(settings, "github_token", "test-secret")
    response = client.get("/health")
    assert response.json() == {"status": "ok", "github_token_set": True}
    assert "test-secret" not in response.text
