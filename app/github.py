"""Calls to GitHub. Every failure becomes an AppError with a clear message."""

import httpx

from app.config import settings
from app.errors import AppError

MAX_REPOS = 100  # The most GitHub returns in one page


class NotFound(AppError):
    pass


def _send(method, url, **options):
    try:
        response = httpx.request(method, url, timeout=10, **options)
    except httpx.TimeoutException:
        raise AppError("GitHub took too long to answer. Please try again.", 504)
    except httpx.RequestError:
        raise AppError("We could not reach GitHub. Please try again.", 502)

    if response.status_code == 401:
        raise AppError("GitHub did not accept this server's access. Please try again later.", 503)
    if response.status_code == 404:
        raise NotFound("GitHub could not find that page or user.", 404)
    if response.status_code == 429 or (
        response.status_code == 403
        and (
            response.headers.get("x-ratelimit-remaining") == "0"
            or "retry-after" in response.headers
        )
    ):
        raise AppError("GitHub's request limit was reached. Please try again later.", 503)
    if response.status_code != 200:
        raise AppError(f"GitHub returned an error ({response.status_code}). Please try again.", 502)

    try:
        return response.json()
    except ValueError:
        raise AppError("GitHub sent an answer we could not read. Please try again.", 502)


def _api_get(path, params=None, token=None):
    """Call the GitHub API with the server's token, unless another one is given."""
    token = token or settings.github_token
    if not token:
        raise AppError("This server is missing its GITHUB_TOKEN setting.", 503)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    return _send("GET", f"https://api.github.com{path}", headers=headers, params=params)


def get_signed_in_user(code, redirect_uri):
    """Swap GitHub's one-time code for the login name of the person signing in.

    The access token exists only inside this function. We never return, store or log it.
    """
    try:
        data = _send(
            "POST",
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
    except NotFound:
        raise AppError("GitHub sign-in is not set up correctly on this server.", 503)
    # GitHub answers 200 even when the code is wrong or expired.
    if "access_token" not in data:
        raise AppError("GitHub did not complete the sign-in. Please try again.")
    user = _api_get("/user", token=data["access_token"])
    return {"login": user["login"], "public_repos": user["public_repos"]}


def get_profile(login):
    """Read a profile straight from GitHub. Never cache this: the bio must be current."""
    try:
        profile = _api_get(f"/users/{login}")
    except NotFound:
        raise AppError(f"GitHub has no profile called {login}. Check your profile link.", 404)
    return {
        "login": profile["login"],
        "bio": profile["bio"] or "",
        "public_repos": profile["public_repos"],
    }


def get_public_repos(login):
    """Return the user's own public repos, most recently updated first."""
    repos = _api_get(
        f"/users/{login}/repos",
        {"type": "owner", "sort": "pushed", "per_page": MAX_REPOS},
    )
    return [
        {
            "full_name": repo["full_name"],
            "name": repo["name"],
            "url": repo["html_url"],
            "description": repo["description"],
            "language": repo["language"],
            "fork": repo["fork"],
            "updated": (repo["pushed_at"] or "")[:10],
        }
        for repo in repos
        if not repo["private"]
    ]
