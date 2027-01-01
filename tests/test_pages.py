"""The look of the pages: fonts, safe defaults and what each page offers."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import github_client, sessions
from app.main import app

STATIC = Path("app/static")
CSS = (STATIC / "style.css").read_text(encoding="utf-8")


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


def test_fonts_are_ours_and_have_licences(client):
    fonts = re.findall(r'url\("(.+?)"\)', CSS)
    assert len(fonts) == 3
    for font in fonts:
        assert client.get(f"/static/{font}").content[:4] == b"wOF2"
        licence = STATIC / font.replace(".woff2", "-LICENSE.txt")
        assert "SIL Open Font License" in licence.read_text(encoding="utf-8")


def test_pages_load_nothing_from_other_sites(client):
    page = client.get("/").text
    assert not re.search(r'(src|<link[^>]+href)="https?:', page)
    assert "http" not in CSS


def test_logo_loads_on_every_page(client):
    link = re.search(r'<img src="(/static/logo\.svg\?v=\w{8})" alt=""', client.get("/samples/aman").text).group(1)
    response = client.get(link)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")


def test_motion_is_short_and_can_be_turned_off():
    assert all(int(ms) <= 400 for ms in re.findall(r"(\d+)ms", CSS))
    assert "prefers-reduced-motion: reduce" in CSS


def test_home_describes_the_samples_without_scores(client):
    page = client.get("/").text
    assert "older repository" in page and "several commits" in page
    assert "out of 100" not in page
    assert "Coming soon" not in page  # Everything shown there is built


def test_repo_search_stays_hidden_without_javascript(client, monkeypatch):
    session = {"github_login": "test-user", "selected_repos": [], "public_repo_count": 1}
    repo = {"full_name": "test-user/Demo", "name": "Demo", "url": "https://github.com/test-user/Demo",
            "description": "<b>Hi</b>", "language": None, "fork": False, "updated": ""}
    monkeypatch.setattr(sessions, "get_session", lambda request: session)
    monkeypatch.setattr(github_client, "get_public_repos", lambda login: [repo])
    page = client.get("/repos").text
    assert 'id="search-box" hidden' in page
    assert 'data-name="demo"' in page
    assert 'name="picked" value="test-user/Demo"' in page
    assert "<b>" not in page


@pytest.mark.parametrize("path", ["/samples/ravi", "/auth/callback", "/p/x"])
def test_each_error_has_one_main_action(client, path):
    page = client.get(path)
    assert page.status_code >= 400
    assert page.text.count("button primary") == 1


def test_loading_says_what_is_checked_and_shows_no_values(client):
    page = client.get("/samples/aman").text
    assert "Checking for copied files, forks, code dumps and commit share." in page
    assert "out of 100" not in page
