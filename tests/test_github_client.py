"""Reading one repo from GitHub, with GitHub's answers faked."""

import base64
import time
from urllib.parse import urlparse

import httpx
import pytest

from app import github_client
from app.config import settings
from app.db import connect
from app.errors import AppError

REPO = "test-user/demo"


def make_commit(number, login="test-user", parents=1):
    return {
        "oid": f"commit-{number}",
        "url": f"https://github.com/{REPO}/commit/commit-{number}",
        "messageHeadline": f"Change {number}",
        "authoredDate": "2027-01-01T10:00:00Z",
        "committedDate": "2027-01-01T10:05:00Z",
        "additions": number,
        "parents": {"totalCount": parents},
        "author": {"email": "dev@example.com", "user": {"login": login} if login else None},
    }


class FakeGitHub:
    def __init__(self):
        self.calls = []
        self.commits = [make_commit(1)]  # None means the repo is empty
        self.details = {
            "full_name": REPO,
            "html_url": f"https://github.com/{REPO}",
            "description": "A demo",
            "language": "Python",
            "stargazers_count": 7,
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2027-01-02T00:00:00Z",
            "pushed_at": "2027-01-01T00:00:00Z",
            "fork": False,
            "private": False,
        }
        self.tree = {
            "truncated": False,
            "tree": [
                {"path": "app", "type": "tree", "sha": "folder-sha"},
                {"path": "app/main.py", "type": "blob", "sha": "blob-sha", "size": 42},
            ],
        }
        self.readme = None
        self.languages = {"Python": 900, "HTML": 100}
        self.replies = {}  # Path -> response to send instead of the normal one

    def request(self, method, url, headers, **options):
        assert headers["Authorization"] == "Bearer server-secret-token"
        path = urlparse(url).path
        self.calls.append(path)
        if path in self.replies:
            return self.replies[path]
        if path == "/graphql":
            return httpx.Response(200, json=self.commit_page(options["json"]["variables"]))
        if path == f"/repos/{REPO}":
            return httpx.Response(200, json=self.details)
        if path == f"/repos/{REPO}/languages":
            return httpx.Response(200, json=self.languages)
        if path == f"/repos/{REPO}/readme":
            if self.readme is None:
                return httpx.Response(404, json={})
            content = base64.encodebytes(self.readme.encode()).decode()
            return httpx.Response(200, json={"path": "README.md", "content": content})
        if "/git/trees/" in path:
            return httpx.Response(200, json=self.tree)
        files = [
            {"filename": "app/main.py", "sha": "blob-sha", "status": "added", "additions": 1, "patch": "+hi"},
            {"filename": "logo.png", "sha": "png-sha", "status": "added", "additions": 0},
        ]
        return httpx.Response(200, json={"files": files})

    def commit_page(self, variables):
        branch = None
        if self.commits is not None:
            start = int(variables["after"] or 0)
            end = start + variables["count"]
            branch = {
                "target": {
                    "tree": {"oid": "tree-sha"},
                    "history": {
                        "totalCount": len(self.commits),
                        "pageInfo": {"hasNextPage": end < len(self.commits), "endCursor": str(end)},
                        "nodes": self.commits[start:end],
                    },
                }
            }
        return {"data": {"repository": {"defaultBranchRef": branch}}}


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(github_client.http, "request", fake.request)
    return fake


def read():
    return github_client.get_repo_data(REPO, "test-user")


def read_error():
    with pytest.raises(AppError) as caught:
        read()
    return caught.value


def test_reads_details_files_and_commits(github):
    data = read()
    assert data["details"]["stars"] == 7
    assert data["details"]["updated_at"] == "2027-01-02T00:00:00Z"
    assert data["details"]["parent"] is None
    assert data["files"] == [{"path": "app/main.py", "sha": "blob-sha", "size": 42}]
    assert data["warnings"] == []

    commit = data["commits"][0]
    assert commit["message"] == "Change 1"
    assert commit["author_login"] == "test-user"
    assert commit["author_email"] == "dev@example.com"
    assert commit["authored_at"] == "2027-01-01T10:00:00Z"
    assert commit["lines_added"] == 1
    assert [file["patch"] for file in commit["files"]] == ["+hi", None]


def test_reads_fork_parent(github):
    github.details["fork"] = True
    github.details["parent"] = {
        "full_name": "someone/original",
        "html_url": "https://github.com/someone/original",
        "created_at": "2020-01-01T00:00:00Z",
        "stargazers_count": 5,
        "pushed_at": "2024-02-03T00:00:00Z",
    }
    parent = read()["details"]["parent"]
    assert parent["full_name"] == "someone/original"
    assert (parent["stars"], parent["updated"]) == (5, "2024-02-03")


def test_limits_commits_and_commits_with_files(github):
    github.commits = [make_commit(n) for n in range(1, 251)]
    data = read()
    assert len(data["commits"]) == 200
    assert len({commit["sha"] for commit in data["commits"]}) == 200
    assert sum(commit["files"] is not None for commit in data["commits"]) == 50
    assert data["warnings"] == ["Only the newest 200 of 250 commits were read."]


def test_reads_files_only_for_the_candidates_own_commits(github):
    github.commits = [
        make_commit(1, "Test-User"),  # GitHub names ignore capitals
        make_commit(2, "someone-else"),
        make_commit(3, None),  # Not linked to any GitHub account
        make_commit(4, "test-user", parents=2),  # A merge
    ]
    commits = read()["commits"]
    assert [commit["files"] is not None for commit in commits] == [True, False, False, False]
    assert commits[2]["author_login"] is None


def test_reads_readme_if_there_is_one(github):
    assert read()["readme"] is None
    github.readme = "# Demo\nRun \x00 it"
    assert read()["readme"] == {"path": "README.md", "text": "# Demo\nRun  it"}


def test_reads_languages_and_works_without_them(github):
    assert read()["languages"] == {"Python": 900, "HTML": 100}
    github.replies[f"/repos/{REPO}/languages"] = httpx.Response(500)
    data = read()
    assert data["languages"] is None
    assert len(data["commits"]) == 1


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_reads_a_file_in_common_encodings(github, encoding):
    content = base64.b64encode("fastapi==1.0".encode(encoding)).decode()
    github.replies[f"/repos/{REPO}/git/blobs/abc"] = httpx.Response(200, json={"content": content})
    assert github_client.get_file_text(REPO, "abc") == "fastapi==1.0"


def add_notebook(github, text):
    path = f"/repos/{REPO}"
    github.tree["tree"].append({"path": "study.ipynb", "type": "blob", "sha": "nb", "size": 9})
    changed = {"filename": "study.ipynb", "sha": "nb", "status": "added", "additions": 1, "patch": "+x"}
    github.replies[f"{path}/commits/commit-1"] = httpx.Response(200, json={"files": [changed]})
    content = base64.b64encode(text.encode()).decode()
    github.replies[f"{path}/git/blobs/nb"] = httpx.Response(200, json={"content": content})


def test_counts_notebook_code_and_survives_broken_ones(github):
    assert read()["notebooks"] == {}
    add_notebook(github, '{"cells": [{"cell_type": "code", "source": ["a = 1"], "outputs": []}]}')
    assert read()["notebooks"] == {"study.ipynb": 1}
    for broken in ["{", "[]", "{}", '{"cells": [5]}']:
        add_notebook(github, broken)
        assert read()["notebooks"] == {"study.ipynb": None}
    github.replies[f"/repos/{REPO}/git/blobs/nb"] = httpx.Response(500)
    assert read()["notebooks"] == {"study.ipynb": None}


def test_empty_repo(github):
    github.commits = None
    data = read()
    assert data["is_empty"] is True
    assert data["files"] == [] and data["commits"] == []
    assert not any("/git/trees/" in path for path in github.calls)


def test_private_repo_is_refused(github):
    github.details["private"] = True
    error = read_error()
    assert "is private" in error.message
    assert github.calls == [f"/repos/{REPO}"]  # Nothing else was read


def test_missing_repo_is_explained(github):
    github.replies[f"/repos/{REPO}"] = httpx.Response(404, json={})
    assert "may be private, renamed or deleted" in read_error().message


@pytest.mark.parametrize("name", ["demo", "a/b/c", "../user", "a/b?x=1", ""])
def test_invalid_names_never_reach_github(github, name):
    with pytest.raises(AppError):
        github_client.get_repo_data(name, "test-user")
    assert github.calls == []


@pytest.mark.parametrize(
    "response, wait",
    [
        (httpx.Response(429, headers={"retry-after": "120"}, json={}), "in about 2 min"),
        (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}, json={}), "later"),
        (httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"}), "later"),
    ],
)
def test_rate_limit_is_explained(github, response, wait):
    github.replies[f"/repos/{REPO}"] = response
    error = read_error()
    assert isinstance(error, github_client.RateLimited)
    assert f"Please try again {wait}." in error.message


def test_rate_limit_reset_time_is_used(github):
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 590)}
    github.replies[f"/repos/{REPO}"] = httpx.Response(403, headers=headers, json={})
    assert "in about 10 min" in read_error().message


def test_graphql_errors_are_explained(github):
    limited = {"errors": [{"type": "RATE_LIMITED"}]}
    github.replies["/graphql"] = httpx.Response(200, json=limited)
    assert isinstance(read_error(), github_client.RateLimited)

    broken = {"data": {"repository": None}, "errors": [{"type": "SOMETHING"}]}
    github.replies["/graphql"] = httpx.Response(200, json=broken)
    assert "could not read this repository's commits" in read_error().message


def test_unlisted_files_are_reported(github):
    github.tree["truncated"] = True
    assert "too large" in read()["warnings"][0]


def test_result_is_cached(github, database):
    first = read()
    calls = len(github.calls)
    assert read() == first
    assert len(github.calls) == calls  # No new requests

    with connect() as conn:
        conn.execute("UPDATE github_cache SET expires_at = now() WHERE cache_key LIKE %s", ["%test-user%"])
    read()
    assert len(github.calls) == calls * 2  # Too old, so it was fetched again


def test_failed_files_are_reported_and_not_cached(github, database):
    github.commits = [make_commit(1), make_commit(2)]
    github.replies[f"/repos/{REPO}/commits/commit-2"] = httpx.Response(500, json={})
    data = read()
    assert data["commits"][1]["files"] is None
    assert data["warnings"] == ["Changed files could not be read for 1 of 2 commits."]

    github.replies.clear()  # GitHub works again
    assert read()["warnings"] == []


def test_works_when_the_cache_database_is_down(github, monkeypatch):
    monkeypatch.setattr(settings, "database_url", "postgresql://u:p@127.0.0.1:1/none")
    assert len(read()["commits"]) == 1


def test_search_for_older_repos(github):
    item = {
        "full_name": "someone/demo",
        "html_url": "https://github.com/someone/demo",
        "created_at": "2020-01-01T00:00:00Z",
        "stargazers_count": 3,
        "pushed_at": "2024-02-03T00:00:00Z",
        "size": 10,
    }
    github.replies["/search/repositories"] = httpx.Response(200, json={"items": [item, item | {"size": 0}]})
    found = github_client.search_older_repos("demo", "2026-01-01T00:00:00Z")
    assert [repo["full_name"] for repo in found] == ["someone/demo"]
    assert (found[0]["stars"], found[0]["updated"]) == (3, "2024-02-03")
