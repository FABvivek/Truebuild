"""The page that shows what we read from GitHub. Needs no database."""

import pytest
from fastapi.testclient import TestClient

from app import github_client, sessions
from app.errors import AppError
from app.main import app
from app.repo_summary import summarize


def make_commit(login, lines=10, is_merge=False, files=(), message="Add <b>login</b>"):
    return {
        "sha": "abc",
        "url": "https://github.com/test-user/demo/commit/abc",
        "message": message,
        "author_login": login,
        "author_email": "private@example.com",
        "authored_at": "2027-01-01T10:00:00Z",
        "committed_at": "2027-01-01T10:00:00Z",
        "lines_added": lines,
        "is_merge": is_merge,
        "by_candidate": (login or "").lower() == "test-user",
        "files": files if files is None else list(files),
    }


def make_data(commits, **changes):
    data = {
        "details": {
            "full_name": "test-user/demo",
            "url": "https://github.com/test-user/demo",
            "description": None,
            "language": "Python",
            "stars": 7,
            "pushed_at": "2027-01-01T00:00:00Z",
            "is_fork": False,
            "parent": None,
        },
        "is_empty": False,
        "files": [{"path": "app/main.py", "sha": "1", "size": 1}, {"path": "LICENSE", "sha": "2", "size": 1}],
        "commits": commits,
        "total_commits": len(commits),
        "warnings": [],
    }
    return data | changes


@pytest.fixture
def session(monkeypatch):
    session = {"github_login": "test-user", "selected_repos": ["test-user/demo"], "public_repo_count": 1}
    monkeypatch.setattr(sessions, "get_session", lambda request: session)
    return session


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


def show(client, monkeypatch, data):
    monkeypatch.setattr(github_client, "get_repo_data", lambda name, login: data)
    response = client.get("/work/1")
    assert response.status_code == 200
    return response.text


def test_summary_separates_whose_commits_they_are():
    commits = [
        make_commit("Test-User", 10),
        make_commit("test-user", 500, is_merge=True),
        make_commit("someone-else", 99),
        make_commit(None, 99),
    ]
    summary = summarize(make_data(commits))
    assert summary["own_commits"] == 2
    assert summary["other_commits"] == 1
    assert summary["unlinked_commits"] == 1
    assert summary["own_lines_added"] == 10  # Merges are not counted twice
    assert len(summary["recent_commits"]) == 1
    assert dict(summary["file_types"]) == {".py": 1, "no extension": 1}


def test_page_opens_without_waiting_for_github(client, session, monkeypatch):
    def fail(*args):
        raise AssertionError("The page must not wait for GitHub")

    monkeypatch.setattr(github_client, "get_repo_data", fail)
    page = client.get("/work").text
    assert 'hx-get="/work/1"' in page
    assert "Reading from GitHub" in page


def test_card_shows_facts_but_no_emails_or_raw_html(client, session, monkeypatch):
    files = [{"path": "app/main.py", "lines_added": 10}]
    card = show(client, monkeypatch, make_data([make_commit("test-user", 1234, files=files)]))
    for text in ["test-user/demo", "1,234", "app/main.py", "1 changed file", "2027-01-01"]:
        assert text in card
    assert "private@example.com" not in card
    assert "<b>" not in card


def test_card_says_when_something_was_not_read(client, session, monkeypatch):
    data = make_data([make_commit("test-user", files=None)], warnings=["Some files were not read."])
    card = show(client, monkeypatch, data)
    assert "Changed files were not read" in card
    assert "Some files were not read." in card


def test_card_for_empty_repo_and_for_no_own_commits(client, session, monkeypatch):
    empty = show(client, monkeypatch, make_data([], is_empty=True, files=[]))
    assert "This repository is empty" in empty
    no_commits = show(client, monkeypatch, make_data([make_commit("someone-else")]))
    assert "no commits linked to test-user" in no_commits


def test_github_error_is_shown_in_the_card(client, session, monkeypatch):
    def fail(name, login):
        raise AppError("GitHub's request limit was reached.", 503)

    monkeypatch.setattr(github_client, "get_repo_data", fail)
    response = client.get("/work/1")
    assert response.status_code == 200  # HTMX only shows successful answers
    assert "request limit was reached" in response.text
    assert "Try again" in response.text


@pytest.mark.parametrize("number", [0, 2])
def test_only_picked_repos_can_be_read(client, session, number):
    assert client.get(f"/work/{number}").status_code == 404


def test_visitors_without_picks_or_sign_in_are_sent_back(client, session, monkeypatch):
    session["selected_repos"] = []
    assert client.get("/work").headers["location"] == "/repos"
    monkeypatch.setattr(sessions, "get_session", lambda request: None)
    assert client.get("/work").headers["location"] == "/"
    assert client.get("/work/1").headers["HX-Redirect"] == "/"
