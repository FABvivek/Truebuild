"""GitHub sign-in, the backup key check, choosing repos and sign-out, with GitHub's answers faked."""

import re
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from app import github_client, key_checks
from app.config import settings
from app.db import connect
from app.main import app

PROFILE_LINK = "https://github.com/test-user"


def make_repo(name, private=False):
    return {
        "full_name": f"test-user/{name}",
        "name": name,
        "html_url": f"https://github.com/test-user/{name}",
        "description": "<script>alert(1)</script>",
        "language": "Python",
        "fork": False,
        "pushed_at": "2027-01-01T00:00:00Z",
        "private": private,
    }


def new_browser():
    # https, because our cookies are only sent over HTTPS outside our own PC
    return TestClient(app, base_url="https://testserver", follow_redirects=False)


@pytest.fixture
def client():
    return new_browser()


class FakeGitHub:
    def __init__(self):
        self.calls = []
        self.tokens_used = []
        self.answers = {
            "/login/oauth/access_token": (200, {"access_token": "user-secret-token"}),
            "/user": (200, {"login": "test-user", "public_repos": 3}),
            "/users/test-user": (200, {"login": "test-user", "bio": None, "public_repos": 3}),
            "/users/test-user/repos": (
                200,
                [make_repo("one"), make_repo("two"), make_repo("three"), make_repo("hidden", True)],
            ),
        }

    def set_bio(self, bio):
        self.answers["/users/test-user"] = (200, {"login": "test-user", "bio": bio, "public_repos": 3})

    def request(self, method, url, headers, **options):
        self.tokens_used.append(headers.get("Authorization"))
        path = urlparse(url).path
        self.calls.append(path)
        status, body = self.answers[path]
        return httpx.Response(status, json=body)


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(github_client.http, "request", fake.request)
    return fake


def get_key(client):
    """Enter a profile link and return the key shown on the page."""
    response = client.post("/verify/start", data={"profile_link": PROFILE_LINK})
    assert response.headers["location"] == "/verify"
    return re.search(r"TB-[2-9A-Z]{8}", client.get("/verify").text).group()


def check(client):
    return client.post("/verify/check")


def start_login(client):
    """Click "Sign in with GitHub" and return the query that we send to GitHub."""
    response = client.get("/auth/login")
    assert response.headers["location"].startswith("https://github.com/login/oauth/authorize?")
    return parse_qs(urlparse(response.headers["location"]).query)


def sign_in(client):
    state = start_login(client)["state"][0]
    return client.get("/auth/callback", params={"code": "abc", "state": state})


# Sign in with GitHub


def test_login_sends_state_and_asks_for_no_scopes(client):
    query = start_login(client)
    assert query["state"][0] == client.cookies["oauth_state"]
    assert query["redirect_uri"] == ["https://testserver/auth/callback"]
    assert "scope" not in query


@pytest.mark.parametrize("name", ["github_client_id", "github_client_secret", "app_url", "github_token"])
def test_missing_settings_are_named(client, monkeypatch, name):
    monkeypatch.setattr(settings, name, "")
    response = client.get("/auth/login")
    assert response.status_code == 503
    assert f"Missing settings: {name.upper()}." in response.text
    assert 'href="/verify/start"' in response.text  # Offers the backup


def test_callback_rejects_wrong_or_missing_state(client, github):
    no_cookie = client.get("/auth/callback?code=abc&state=")
    start_login(client)
    wrong = client.get("/auth/callback?code=abc&state=wrong")
    for response in [no_cookie, wrong]:
        assert response.status_code == 400
        assert "invalid or has expired" in response.text
    assert "session" not in client.cookies
    assert github.calls == []


def test_cancelled_sign_in_is_explained(client, github):
    state = start_login(client)["state"][0]
    response = client.get(f"/auth/callback?error=access_denied&state={state}")
    assert "You cancelled" in response.text
    assert github.calls == []


@pytest.mark.parametrize(
    "path, status, body, message",
    [
        ("/login/oauth/access_token", 200, {"error": "bad_verification_code"}, "did not complete"),
        ("/login/oauth/access_token", 404, {}, "not set up correctly"),
        ("/user", 500, {}, "error (500)"),
        ("/user", 429, {}, "limit"),
    ],
)
def test_github_errors_during_sign_in_are_explained(client, github, path, status, body, message):
    github.answers[path] = (status, body)
    response = sign_in(client)
    assert response.status_code >= 400
    assert message in response.text
    assert "session" not in client.cookies


def test_access_token_is_discarded(client, github, database, caplog):
    caplog.set_level("DEBUG")
    response = sign_in(client)
    assert response.headers["location"] == "/repos"
    page = client.get("/repos").text
    with connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE github_login = 'test-user'").fetchone()
    assert "user-secret-token" not in page + str(response.headers) + str(row) + caplog.text
    # The user's token is used once, for /user. The repo list uses the server's token.
    assert github.calls == ["/login/oauth/access_token", "/user", "/users/test-user/repos"]
    assert github.tokens_used == [
        None, "Bearer user-secret-token", "Bearer server-secret-token"
    ]


def test_session_cookie_is_protected_and_stored_as_a_hash(client, github, database):
    cookies = sign_in(client).headers.get_list("set-cookie")
    cookie = next(c for c in cookies if c.startswith("session="))
    for text in ["HttpOnly", "Secure", "SameSite=lax", "Max-Age=86400"]:
        assert text in cookie
    with connect() as conn:
        row = conn.execute(
            "SELECT token_hash, extract(epoch FROM expires_at - now()) AS seconds"
            " FROM sessions WHERE github_login = 'test-user'"
        ).fetchone()
    assert row["token_hash"] != client.cookies["session"]
    assert 86000 < row["seconds"] <= 86400


def test_public_repo_count_is_saved(client, github, database):
    sign_in(client)
    with connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE github_login = 'test-user'").fetchone()
    assert row["public_repo_count"] == 3
    assert "3 public repositories" in client.get("/repos").text


# Backup: starting a key check


def test_keys_are_random_and_well_formed():
    keys = {key_checks.new_key() for _ in range(200)}
    assert len(keys) == 200
    assert all(re.fullmatch(r"TB-[2-9A-HJKMNP-Z]{8}", key) for key in keys)


@pytest.mark.parametrize(
    "link",
    [
        "https://github.com/test-user",
        "http://www.github.com/test-user/",
        "  github.com/test-user?tab=repositories ",
        "https://GitHub.com/test-user#readme",
    ],
)
def test_profile_links_are_accepted(client, database, link):
    response = client.post("/verify/start", data={"profile_link": link})
    assert response.headers["location"] == "/verify"
    assert "<strong>test-user</strong>" in client.get("/verify").text


@pytest.mark.parametrize(
    "link",
    [
        "",
        "test-user",
        "https://github.com/",
        "https://github.com/test-user/repo",
        "https://github.com/-dash",
        "https://github.com/" + "a" * 40,
        "https://example.com/test-user",
        "https://github.com.example.com/test-user",
        "https://example.com/?x=github.com/test-user",
    ],
)
def test_other_links_are_refused(client, link):
    response = client.post("/verify/start", data={"profile_link": link})
    assert response.status_code == 400
    assert "not a GitHub profile link" in response.text


def test_key_check_explains_missing_server_token(client, monkeypatch):
    monkeypatch.setattr(settings, "github_token", "")
    response = client.post("/verify/start", data={"profile_link": PROFILE_LINK})
    assert response.status_code == 503
    assert "GITHUB_TOKEN" in response.text


def test_database_down_is_explained(client, monkeypatch):
    monkeypatch.setattr(settings, "database_url", "postgresql://u:p@127.0.0.1:1/none")
    response = client.post("/verify/start", data={"profile_link": PROFILE_LINK})
    assert response.status_code == 503
    assert "database" in response.text


def test_key_page_shows_steps(client, database):
    key = get_key(client)
    page = client.get("/verify").text
    for text in [key, "Copy key", "https://github.com/settings/profile", "Check my profile"]:
        assert text in page


# Checking the key


@pytest.mark.parametrize("bio", ["{key}", "I build things. {key}, hello!"])
def test_correct_key_signs_in(client, github, database, bio):
    github.set_bio(bio.format(key=get_key(client)))
    response = check(client)
    assert response.headers["location"] == "/repos?verified=1"
    page = client.get("/repos?verified=1").text
    assert "You can now remove it" in page
    assert "server-secret-token" not in page + str(response.headers)
    assert set(github.tokens_used) == {"Bearer server-secret-token"}


@pytest.mark.parametrize("bio", [None, "", "TB-22222222", "{key}X", "X{key}", "{lower}"])
def test_wrong_key_is_refused_and_can_be_retried(client, github, database, bio):
    key = get_key(client)
    github.set_bio(bio and bio.format(key=key, lower=key.lower()))
    response = check(client)
    assert "GitHub may take a minute to update" in response.text
    assert "session" not in client.cookies

    github.set_bio(key)  # GitHub has now updated. The same key still works.
    assert check(client).status_code == 303


def test_expired_key_is_refused(client, github, database):
    github.set_bio(get_key(client))
    with connect() as conn:
        conn.execute("UPDATE key_checks SET expires_at = now() WHERE github_login = 'test-user'")
    response = check(client)
    assert response.status_code == 400
    assert "expired" in response.text
    assert "session" not in client.cookies
    assert github.calls == []


def test_key_expires_after_15_minutes(client, database):
    get_key(client)
    with connect() as conn:
        row = conn.execute(
            "SELECT extract(epoch FROM expires_at - now()) AS seconds"
            " FROM key_checks WHERE github_login = 'test-user'"
        ).fetchone()
    assert 14 * 60 < row["seconds"] <= 15 * 60


def test_key_does_not_work_in_a_different_browser(client, github, database):
    first_key = get_key(client)
    github.set_bio(first_key)

    other = new_browser()
    assert "not found" in check(other).text  # It never asked for a key

    assert get_key(other) != first_key  # It gets its own key, which is not in the bio
    assert "We did not find the key" in check(other).text
    assert "session" not in other.cookies


def test_key_works_only_once(client, github, database):
    get_key(client)
    browser_token = client.cookies["key_check"]
    github.set_bio(key_checks.get(browser_token)["key"])
    assert check(client).status_code == 303
    client.cookies.set("key_check", browser_token)
    assert check(client).status_code == 400


def test_attempts_are_limited(client, github, database):
    get_key(client)
    for _ in range(key_checks.MAX_ATTEMPTS):
        assert "We did not find the key" in check(client).text
    assert check(client).status_code == 429
    assert len(github.calls) == key_checks.MAX_ATTEMPTS

    # Asking for a new key does not reset the limit.
    response = client.post("/verify/start", data={"profile_link": PROFILE_LINK})
    assert response.status_code == 429


def test_new_key_keeps_the_attempt_count(client, github, database):
    get_key(client)
    check(client)
    get_key(client)
    assert "Checks left: 9" in client.get("/verify").text


@pytest.mark.parametrize(
    "status, message",
    [(404, "no profile called"), (401, "did not accept"), (429, "limit"), (500, "error (500)")],
)
def test_github_errors_are_explained(client, github, database, status, message):
    get_key(client)
    github.answers["/users/test-user"] = (status, {})
    response = check(client)
    assert response.status_code >= 400
    assert message in response.text
    assert "session" not in client.cookies
    assert ("Go back to your key" in response.text) == (response.status_code >= 500)


# Choosing repos and signing out


def test_repos_without_sign_in_goes_home(client):
    assert client.get("/repos").headers["location"] == "/"


def test_repo_page_lists_only_public_repos_safely(client, github, database):
    sign_in(client)
    page = client.get("/repos").text
    assert "test-user/one" in page
    assert "test-user/hidden" not in page
    assert "<script>" not in page


@pytest.mark.parametrize("names", [["one"], ["one", "two"]])
def test_one_or_two_repos_can_be_saved(client, github, database, names):
    sign_in(client)
    picked = [f"test-user/{name}" for name in names]
    assert client.post("/repos", data={"picked": picked}).status_code == 303
    assert f"Saved: {', '.join(picked)}" in client.get("/repos").text


@pytest.mark.parametrize(
    "picked",
    [
        [],
        ["test-user/one", "test-user/two", "test-user/three"],
        ["someone-else/repo"],
        ["test-user/hidden"],
    ],
)
def test_other_choices_are_refused(client, github, database, picked):
    sign_in(client)
    assert client.post("/repos", data={"picked": picked}).status_code == 400
    assert "Saved:" not in client.get("/repos").text


def test_forks_are_labelled(client, github, database):
    sign_in(client)
    assert ">Fork<" not in client.get("/repos").text
    github.answers["/users/test-user/repos"][1][0]["fork"] = True
    assert client.get("/repos").text.count(">Fork<") == 1


def test_expired_session_is_refused(client, github, database):
    sign_in(client)
    with connect() as conn:
        conn.execute("UPDATE sessions SET expires_at = now() WHERE github_login = 'test-user'")
    assert client.get("/repos").headers["location"] == "/"


def test_sign_out_deletes_the_session(client, github, database):
    sign_in(client)
    old_token = client.cookies["session"]
    assert client.post("/auth/logout").headers["location"] == "/"
    assert "session" not in client.cookies
    # Even a saved copy of the old cookie no longer works.
    client.cookies.set("session", old_token)
    assert client.get("/repos").headers["location"] == "/"
