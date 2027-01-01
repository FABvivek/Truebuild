"""Recruiter reports: building, saving, sharing and the compare page."""

import re
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app import github_client, reports, sessions
from app.db import connect
from app.errors import AppError
from app.main import app

URL = "https://github.com/test-user/demo"
SOURCE = {
    "full_name": "someone/earlier", "url": "https://github.com/someone/earlier", "stars": 1234,
    "updated": "2023-05-06", "created_at": "2020-01-01T00:00:00Z", "is_fork_parent": False,
}
NO_COPIES = {
    "level": "green", "percent": 0, "files_compared": 5, "matches": [], "source": None,
    "repos_compared": ["a/b"], "problems": [],
}
COPIES = NO_COPIES | {
    "level": "red", "percent": 60, "source": SOURCE,
    "matches": [{"path": "app/old one.py", "source_path": "src/old.py", "sha": "old-sha"}],
}


def make_data(stars=0, name="test-user/demo", message="Add <b>notes</b>"):
    paths = ["app/notes.py", "tests/test_notes.py", "app/old one.py"]
    files = [
        {"path": path, "sha": "old-sha" if "old" in path else path, "status": "added", "lines_added": 12,
         "patch": "@@ -0,0 +1,12 @@\n" + "\n".join(f"+{path[0]}{n} = {n}" for n in range(12))}
        for path in paths
    ]
    return {
        "details": {
            "full_name": name, "url": f"https://github.com/{name}", "stars": stars, "is_fork": False,
            "parent": None, "description": None, "language": "Python", "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-12-31T00:00:00Z",
            "pushed_at": "2026-12-20T00:00:00Z",
        },
        "files": [{"path": path, "sha": path, "size": 10} for path in paths],
        "readme": None,
        "languages": {"Python": 100},
        "notebooks": {},
        "commits": [{
            "sha": "abc123", "url": f"{URL}/commit/abc123", "message": message, "author_login": "test-user",
            "author_email": "private@example.com", "authored_at": "2026-12-20T10:00:00Z",
            "lines_added": 36, "is_merge": False, "by_candidate": True, "files": files,
        }],
        "total_commits": 1,
        "is_empty": False,
        "warnings": [],
    }


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def github(monkeypatch):
    """What the fake GitHub and copied-files check return. Tests can change it."""
    fake = {"data": make_data(), "copied": NO_COPIES}
    monkeypatch.setattr(github_client, "get_repo_data", lambda name, login: fake["data"])
    monkeypatch.setattr(github_client, "get_sample_data", lambda sample_id: fake["data"])
    monkeypatch.setattr(reports, "check_copied_files", lambda data: fake["copied"])
    return fake


@pytest.fixture
def session(monkeypatch):
    session = {"github_login": "test-user", "selected_repos": ["test-user/demo"], "public_repo_count": 12}
    monkeypatch.setattr(sessions, "get_session", lambda request: session)
    return session


@pytest.fixture
def saved(monkeypatch):
    """Keep reports in a dict instead of the database."""
    saved = {}

    def save(owner, report):
        share_id = f"share-{len(saved) + 1}"
        now = datetime(2027, 1, 1, tzinfo=timezone.utc)
        saved[share_id] = {"profile": report, "created_at": now, "expires_at": now}
        return share_id

    monkeypatch.setattr(reports, "save_report", save)
    monkeypatch.setattr(reports, "get_report", saved.__getitem__)
    monkeypatch.setattr(reports, "find_recent_report", lambda owner: None)
    return saved


def open_report(client):
    response = client.post("/report")
    assert response.status_code == 303
    page = client.get(response.headers["location"])
    assert page.status_code == 200
    return page.text


# Evidence


def test_every_point_and_flag_links_to_github(github):
    github["copied"] = COPIES
    repo = reports.build_repo(make_data())
    points = repo["breakdown"]
    assert {file["url"] for file in points["own_files"]} == {
        f"{URL}/blob/abc123/app/notes.py", f"{URL}/blob/abc123/tests/test_notes.py"
    }
    assert points["days"][0]["commits"] == [{"url": f"{URL}/commit/abc123", "message": "Add <b>notes</b>"}]
    assert points["quality_found"] == [
        {"name": "tests", "path": "tests/test_notes.py", "url": f"{URL}/blob/abc123/tests/test_notes.py",
         "points": 10}
    ]
    assert len(repo["flags"]) == 4
    assert all(flag["evidence_url"].startswith("https://github.com/") for flag in repo["flags"])
    assert repo["matches"][0]["url"] == f"{URL}/blob/abc123/app/old%20one.py"
    assert repo["matches"][0]["source_url"] == "https://github.com/someone/earlier/blob/HEAD/src/old.py"


def test_page_shows_links_but_no_emails_or_raw_html(client, github, session, saved):
    page = open_report(client)
    for link in [f"{URL}/blob/abc123/app/notes.py", f"{URL}/commit/abc123", f"{URL}/commits"]:
        assert f'href="{link}"' in page
    assert "private@example.com" not in page + str(saved)
    assert "<b>" not in page


def test_code_by_someone_else_is_said_clearly(client, github, session, saved):
    github["data"]["commits"][0]["by_candidate"] = False
    assert "has code, but we found none by the candidate" in open_report(client)


# Which repos were chosen


def test_says_how_many_repos_were_chosen(client, github, session, saved):
    sentence = "The candidate chose 1 of their 12 public repos. The others were not checked."
    assert sentence in open_report(client)
    session["public_repo_count"] = 1
    page = open_report(client)
    assert "The candidate chose 1 of their 1 public repo, so none were left out." in page
    assert "The others were not checked" not in page


def test_page_keeps_the_college_and_stars_lines(client, github, session, saved):
    page = open_report(client)
    assert "College not shown: judge the work" in page
    assert "Stars show popularity, not skill." in page


# Stars


def test_star_count_is_hidden_when_zero(client, github, session, saved):
    page = open_report(client)
    assert "<dt>Last push</dt><dd>2026-12-20</dd>" in page
    assert "<dt>Stars</dt>" not in page
    assert not re.search(r"\d stars?<", page)
    github["data"] = make_data(stars=1)
    assert "<dt>Stars</dt><dd>1</dd>" in open_report(client)


def test_zero_stars_are_shown_next_to_the_earlier_repo(client, github, session, saved):
    github["copied"] = COPIES
    page = open_report(client)
    assert "<span>0 stars</span>" in page
    assert "<span>1,234 stars</span>" in page
    assert "Last updated 2023-05-06" in page


@pytest.mark.parametrize("copied", [NO_COPIES, COPIES])
def test_stars_never_change_the_result(github, copied):
    github["copied"] = copied
    few, many = (reports.build_repo(make_data(stars=stars)) for stars in (0, 90_000))
    assert few.pop("stars") != many.pop("stars")
    assert few == many


# The one-sentence reason


@pytest.mark.parametrize(
    "status, levels, sentence",
    [
        ("Strong evidence", ["green"], "Scored 75 out of 100."),
        ("Strong evidence", ["amber"], "Scored 75 out of 100, but the check0 check raised a flag."),
        ("Strong evidence", ["not_completed"], "Scored 75 out of 100, but the check0 check could not be completed."),
        ("Strong evidence", ["amber", "not_completed"], "Scored 75 out of 100, but the check0 check raised a flag, and the check1 check could not be completed."),
        ("Flagged: copied or suspicious work", ["red", "amber"], "Reason 0, and the check1 check also raised a flag."),
        ("Flagged: copied or suspicious work", ["red"] * 3, "Reason 0, and the check1 and check2 checks also raised flags."),
        ("Flagged: copied or suspicious work", ["red"], "Reason 0."),
    ],
)
def test_summary_is_one_sentence_that_hides_nothing(status, levels, sentence):
    flags = [
        {"check": f"Check{n}", "level": level, "reason": f"Reason {n}. More detail."}
        for n, level in enumerate(levels)
    ]
    result = {"status": status, "reason": "Scored 75 out of 100. Not found: CI."}
    assert reports.summarize_result(result, flags) == sentence


# Making and opening reports


def test_new_report_shows_its_share_link_only_to_its_maker(client, github, session, saved):
    page = open_report(client)
    assert "https://testserver/p/share-1" in page
    assert "https://testserver/p/share-1" not in client.get("/p/share-1").text


def test_report_needs_sign_in_and_picks(client, github, session, saved, monkeypatch):
    session["selected_repos"] = []
    assert client.post("/report").headers["location"] == "/repos"
    monkeypatch.setattr(sessions, "get_session", lambda request: None)
    assert client.post("/report").headers["location"] == "/"
    assert saved == {}


def test_nothing_is_saved_when_github_fails(client, github, session, saved, monkeypatch):
    def fail(name, login):
        raise AppError("GitHub's request limit was reached.", 503)

    monkeypatch.setattr(github_client, "get_repo_data", fail)
    response = client.post("/report")
    assert response.status_code == 503
    assert "request limit was reached" in response.text
    assert saved == {}


def test_sample_report_says_not_verified_and_gives_no_repo_total(client, github, saved):
    page = client.get(client.post("/samples/aman/report").headers["location"]).text
    assert "Sample profile, ownership not verified" in page
    assert "This sample covers 1 demo repo." in page
    assert "The candidate chose" not in page
    assert client.post("/samples/ravi/report").status_code == 404


def test_compare_page_uses_both_sample_reports(client, github, saved):
    page = client.get("/compare")
    assert page.status_code == 200
    assert len(saved) == 2
    for share_id, row in saved.items():
        assert f'href="/p/{share_id}"' in page.text
        assert f">{row['profile']['candidate']}</h2>" in page.text


def test_preview_pages_do_not_exist(client):
    assert client.get("/preview").status_code == 404


def test_report_when_database_is_down(client):
    response = client.get("/p/anything")
    assert response.status_code == 503
    assert "could not use our database" in response.text


# With a real database


def test_saved_report_opens_by_its_random_link(client, database, github, session):
    first, second = (client.post("/report").headers["location"] for _ in range(2))
    assert first != second
    share_id = re.fullmatch(r"/p/([\w-]{22})\?new=1", first).group(1)
    assert "app/notes.py" in client.get(f"/p/{share_id}").text


def test_wrong_and_expired_links_are_explained(client, database, github, session):
    share_id = reports.create_report("test-user", ["test-user/demo"], 12)
    with connect() as conn:
        conn.execute("UPDATE recruiter_profiles SET expires_at = now() WHERE share_id = %s", [share_id])
    for link in [share_id, "wrong"]:
        response = client.get(f"/p/{link}")
        assert response.status_code == 404
        assert "may have expired" in response.text


def test_report_with_one_score_for_each_language_still_opens(client, database, github):
    share_id, report = reports.get_sample_report("aman")
    repo = report["repos"][0]
    points = repo.pop("breakdown")
    repo |= {"main_skill": "Python", "skills": [points | {"skill": "Python"}]}
    with connect() as conn:
        old = Jsonb(report | {"version": 4})
        conn.execute("UPDATE recruiter_profiles SET profile = %s WHERE share_id = %s", [old, share_id])
    page = client.get(f"/p/{share_id}")
    assert page.status_code == 200
    assert "out of 100 for Python" in page.text
    assert "app/notes.py" in page.text
    assert reports.get_sample_report("aman")[0] != share_id  # Samples are made again


def test_report_without_code_opens_and_shows_no_number(client, database, github):
    github["data"]["files"] = [{"path": "README.md", "sha": "1", "size": 5}]
    github["data"]["commits"][0]["files"] = []
    share_id, _ = reports.get_sample_report("neha")
    page = client.get(f"/p/{share_id}").text
    assert "No code to score" in page
    assert "out of 100" not in page
    assert "No code to score" in client.get("/compare").text


def test_report_from_before_the_tech_stack_still_opens(client, database, github):
    share_id, report = reports.get_sample_report("aman")
    del report["repos"][0]["tech_stack"]
    old = Jsonb(report | {"version": 2})
    with connect() as conn:
        conn.execute("UPDATE recruiter_profiles SET profile = %s WHERE share_id = %s", [old, share_id])
    page = client.get(f"/p/{share_id}")
    assert page.status_code == 200
    assert "Project score" in page.text
    assert "Tech stack found" not in page.text
    assert reports.get_sample_report("aman")[0] != share_id  # New visitors get a new report


def test_report_from_before_other_packages_still_opens(client, database, github):
    share_id, report = reports.get_sample_report("aman")
    for key in ("other_packages", "other_hidden"):
        del report["repos"][0]["tech_stack"][key]
    with connect() as conn:
        old = Jsonb(report | {"version": 3})
        conn.execute("UPDATE recruiter_profiles SET profile = %s WHERE share_id = %s", [old, share_id])
    page = client.get(f"/p/{share_id}")
    assert page.status_code == 200
    assert "Tech stack found" in page.text
    assert "Other packages" not in page.text


def test_report_in_an_old_format_is_explained(client, database, github):
    share_id, _ = reports.get_sample_report("aman")
    with connect() as conn:
        conn.execute("UPDATE recruiter_profiles SET profile = profile - 'version' WHERE share_id = %s", [share_id])
    response = client.get(f"/p/{share_id}")
    assert response.status_code == 410
    assert "Please ask for a new link" in response.text
    assert reports.get_sample_report("aman")[0] != share_id


def test_sample_report_is_reused_for_an_hour(database, github):
    first, _ = reports.get_sample_report("aman")
    assert reports.get_sample_report("aman")[0] == first
    assert reports.get_sample_report("neha")[0] != first
    with connect() as conn:
        conn.execute("UPDATE recruiter_profiles SET created_at = now() - interval '61 minutes' WHERE share_id = %s", [first])
    assert reports.get_sample_report("aman")[0] != first
