"""Two ways to sign in, and sign out.

1. Sign in with GitHub (the main way).
2. Put a one-time key in your GitHub bio (the backup, offered when sign-in fails).
"""

import re
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from app import github_client, key_checks, sessions
from app.config import settings
from app.errors import AppError
from app.pages import templates

STATE_COOKIE = "oauth_state"
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
# Matches github.com/name, with or without https://, www., a final slash or ?tab=...
PROFILE_LINK = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com/([a-z0-9][a-z0-9-]{0,38})/?(?:[?#].*)?",
    re.IGNORECASE,
)

router = APIRouter()


def _set_cookie(request, response, name, value, max_age):
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,  # JavaScript cannot read it
        samesite="lax",  # Not sent with forms posted from other sites
        secure=request.url.hostname not in LOCAL_HOSTS,  # HTTPS only, except on our own PC
    )


# 1. Sign in with GitHub


def _callback_url():
    return settings.app_url.rstrip("/") + "/auth/callback"


@router.get("/auth/login")
def login(request: Request):
    names = ["GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "APP_URL", "GITHUB_TOKEN"]
    missing = [name for name in names if not getattr(settings, name.lower())]
    if missing:
        raise AppError(f"GitHub sign-in is not set up yet. Missing settings: {', '.join(missing)}.", 503)

    # GitHub sends this random value back, which shows that the sign-in
    # started in this same browser.
    state = secrets.token_urlsafe(32)
    # We send no "scope", so GitHub only lets us read public data.
    query = urlencode(
        {
            "client_id": settings.github_client_id,
            "redirect_uri": _callback_url(),
            "state": state,
        }
    )
    response = RedirectResponse(f"https://github.com/login/oauth/authorize?{query}", 303)
    _set_cookie(request, response, STATE_COOKIE, state, 10 * 60)
    return response


@router.get("/auth/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    expected = request.cookies.get(STATE_COOKIE, "")
    if not expected or not secrets.compare_digest(expected.encode(), state.encode()):
        raise AppError("This sign-in link is invalid or has expired. Please sign in again.")
    if error == "access_denied":
        raise AppError("You cancelled the GitHub sign-in. Nothing was saved.")
    if error or not code:
        raise AppError("GitHub did not complete the sign-in. Please try again.")

    user = github_client.get_signed_in_user(code, _callback_url())
    return _start_session(request, user, "/repos")


@router.post("/auth/logout")
def logout(request: Request):
    sessions.delete_session(request)
    response = RedirectResponse("/", 303)
    response.delete_cookie(sessions.COOKIE_NAME)
    return response


# 2. Backup: a key in the GitHub bio


@router.get("/verify/start")
def enter_profile_link(request: Request):
    return templates.TemplateResponse(request, "verify_start.html")


@router.post("/verify/start")
def start_check(request: Request, profile_link: str = Form(default="")):
    link = PROFILE_LINK.fullmatch(profile_link.strip())
    if link is None:
        raise AppError(
            "That is not a GitHub profile link. It should look like https://github.com/octocat."
        )
    username = link.group(1)
    if not settings.github_token:
        raise AppError("This server is missing its GITHUB_TOKEN setting.", 503)

    browser_token = request.cookies.get(key_checks.COOKIE_NAME) or secrets.token_urlsafe(32)
    key_checks.start(browser_token, username)

    response = RedirectResponse("/verify", 303)
    _set_cookie(
        request, response, key_checks.COOKIE_NAME, browser_token, key_checks.KEY_MINUTES * 60
    )
    return response


@router.get("/verify")
def show_key(request: Request):
    check = key_checks.get(request.cookies.get(key_checks.COOKIE_NAME, ""))
    return _verify_page(request, check)


@router.post("/verify/check")
def check_profile(request: Request):
    browser_token = request.cookies.get(key_checks.COOKIE_NAME, "")
    check = key_checks.use_attempt(browser_token)
    profile = github_client.get_profile(check["github_login"])
    if not key_checks.key_in_bio(check["key"], profile["bio"]):
        return _verify_page(request, check, not_found=True)

    key_checks.delete(browser_token)  # Each key works only once
    return _start_session(request, profile, "/repos?verified=1")


def _start_session(request, user, next_page):
    """Both ways of signing in end here, with the same kind of session."""
    sessions.delete_session(request)  # Replace any earlier session in this browser
    session_token = sessions.create_session(user["login"], user["public_repos"])
    response = RedirectResponse(next_page, 303)
    _set_cookie(
        request, response, sessions.COOKIE_NAME, session_token, sessions.SESSION_SECONDS
    )
    response.delete_cookie(STATE_COOKIE)
    response.delete_cookie(key_checks.COOKIE_NAME)
    return response


def _verify_page(request, check, not_found=False):
    return templates.TemplateResponse(
        request,
        "verify.html",
        {
            "check": check,
            "attempts_left": key_checks.MAX_ATTEMPTS - check["attempts"],
            "not_found": not_found,
        },
    )
