"""The two sample candidates, and who is matched by email. Needs no database."""

import pytest
from fastapi.testclient import TestClient

from app import cache, github_client
from app.errors import AppError
from app.main import app
from app.samples import SAMPLES
from tests.test_github_client import FakeGitHub, make_commit

NOT_VERIFIED = "Sample profile, ownership not verified"


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def github(monkeypatch):
    """A fake GitHub that returns the same commits for every repo."""
    fake = FakeGitHub()
    real_request = fake.request

    def request(method, url, **options):
        for sample in SAMPLES.values():
            url = url.replace(sample["repo"], "test-user/demo")
        return real_request(method, url, **options)

    monkeypatch.setattr(github_client.http, "request", request)
    return fake


@pytest.fixture
def saved(monkeypatch):
    """Keep cached results in a dict, to see which keys are used."""
    saved = {}
    monkeypatch.setattr(cache, "get", saved.get)
    monkeypatch.setattr(cache, "save", saved.__setitem__)
    return saved


def commit_by(number, email, login=None):
    commit = make_commit(number, login)
    commit["author"]["email"] = email
    return commit


def mixed_commits():
    return [
        commit_by(1, "aman@example.com"),
        commit_by(2, "neha@example.com"),
        commit_by(3, "AMAN@example.com"),  # Not an exact match
        commit_by(4, "aman@example.com.evil.test"),
        commit_by(5, "other@example.com", "test-user"),
    ]


def own_lines(data):
    """Each fake commit adds as many lines as its number, so this shows which ones matched."""
    return [commit["lines_added"] for commit in data["commits"] if commit["by_candidate"]]


@pytest.mark.parametrize("sample_id, name, line", [("aman", "Aman", 1), ("neha", "Neha", 2)])
def test_sample_pages_work_without_sign_in(client, github, sample_id, name, line):
    github.commits = mixed_commits()
    page = client.get(f"/samples/{sample_id}")
    assert page.status_code == 200
    assert NOT_VERIFIED in page.text
    assert SAMPLES[sample_id]["repo"] in page.text
    assert f'hx-get="/samples/{sample_id}/repo"' in page.text

    card = client.get(f"/samples/{sample_id}/repo")
    assert card.status_code == 200
    assert f"Commits by {name}" in card.text
    assert f"Change {line}<" in card.text
    assert "@example.com" not in page.text + card.text


@pytest.mark.parametrize("sample_id, lines", [("aman", [1]), ("neha", [2])])
def test_samples_match_by_exact_email(github, sample_id, lines):
    github.commits = mixed_commits()
    data = github_client.get_sample_data(sample_id)
    assert own_lines(data) == lines
    # Changed files are read for the sample's own commits only.
    assert [c["lines_added"] for c in data["commits"] if c["files"] is not None] == lines


def test_signed_in_users_match_by_login_only(github):
    github.commits = mixed_commits()
    assert own_lines(github_client.get_repo_data("test-user/demo", "test-user")) == [5]
    # Even a sample's email, or its name, matches nothing here.
    for login in ["aman@example.com", "aman", "neha", ""]:
        github.commits = mixed_commits()[:4]
        assert own_lines(github_client.get_repo_data("test-user/demo", login)) == []


def test_each_candidate_has_separate_cached_data(github, saved, monkeypatch):
    # Put both samples on one repo, which is the case where a shared cache would mix them up.
    monkeypatch.setitem(SAMPLES["neha"], "repo", SAMPLES["aman"]["repo"])
    repo = SAMPLES["aman"]["repo"]
    for _ in range(2):  # The second round comes from the cache
        github.commits = mixed_commits()
        assert own_lines(github_client.get_sample_data("aman")) == [1]
        assert own_lines(github_client.get_sample_data("neha")) == [2]
        assert own_lines(github_client.get_repo_data(repo, "test-user")) == [5]
        assert own_lines(github_client.get_repo_data(repo, "aman")) == []
    assert len(saved) == 4


@pytest.mark.parametrize("path", ["/samples/ravi", "/samples/ravi/repo", "/samples/aman@example.com"])
def test_unknown_sample_is_explained(client, github, path):
    response = client.get(path)
    assert response.status_code == 404
    assert "We have no sample called" in response.text
    assert github.calls == []


def test_unknown_sample_name_is_shown_safely(client):
    assert "<b>" not in client.get("/samples/<b>x").text


def test_github_error_is_shown_on_a_sample(client, monkeypatch):
    def fail(sample_id):
        raise AppError("GitHub's request limit was reached.", 503)

    monkeypatch.setattr(github_client, "get_sample_data", fail)
    card = client.get("/samples/aman/repo")
    assert card.status_code == 200
    assert "request limit was reached" in card.text


def test_signed_in_page_has_no_sample_label(client, monkeypatch):
    session = {"github_login": "test-user", "selected_repos": ["test-user/demo"], "public_repo_count": 3}
    monkeypatch.setattr("app.sessions.get_session", lambda request: session)
    page = client.get("/work").text
    assert NOT_VERIFIED not in page
    assert 'hx-get="/work/1"' in page
