"""Starts the TrueBuild web app and serves its pages."""

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app import auth, github_client, key_checks, reports, sessions
from app.config import settings
from app.db import database_status
from app.errors import AppError
from app.pages import templates
from app.samples import SAMPLES

APP_DIR = Path(__file__).parent
MAX_PICKS = 2

logger = logging.getLogger("uvicorn.error")

app = FastAPI(title="TrueBuild")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
app.include_router(auth.router)


@app.exception_handler(AppError)
def show_app_error(request: Request, error: AppError):
    # If GitHub failed during a check, the same key is still good for another try.
    can_retry = error.status_code >= 500 and key_checks.COOKIE_NAME in request.cookies
    # When either way of signing in fails, offer both ways to try again.
    offer_sign_in = request.url.path.startswith(("/auth", "/verify"))
    return templates.TemplateResponse(
        request,
        "error.html",
        {"message": error.message, "can_retry": can_retry, "offer_sign_in": offer_sign_in},
        status_code=error.status_code,
    )


@app.exception_handler(psycopg.Error)
def show_database_error(request: Request, error: psycopg.Error):
    # Log only the error type: the full message can include connection details.
    logger.error("Database error: %s", type(error).__name__)
    message = "We could not use our database just now. Please try again in a minute."
    if isinstance(error, (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn)):
        message = "Our database tables are missing or out of date. The site owner needs to run: python -m app.db"
    return templates.TemplateResponse(
        request, "error.html", {"message": message}, status_code=503
    )


@app.get("/")
def home(request: Request):
    # Only looks at whether the cookie exists, so this page never needs the database.
    has_session = sessions.COOKIE_NAME in request.cookies
    return templates.TemplateResponse(request, "home.html", {"has_session": has_session})


@app.get("/repos")
def choose_repos(request: Request, verified: bool = False):
    session = sessions.get_session(request)
    if session is None:
        return _back_to_sign_in()
    repos = github_client.get_public_repos(session["github_login"])
    return _repos_page(request, session, repos, session["selected_repos"], verified=verified)


@app.post("/repos")
def save_repos(request: Request, picked: list[str] = Form(default=[])):
    session = sessions.get_session(request)
    if session is None:
        return _back_to_sign_in()

    repos = github_client.get_public_repos(session["github_login"])
    picked = list(dict.fromkeys(picked))  # Remove repeats, keep the order
    if not 1 <= len(picked) <= MAX_PICKS:
        return _repos_page(request, session, repos, picked, "Pick 1 or 2 repositories.")
    # Never trust the form: each pick must be one of this user's public repos.
    if not set(picked) <= {repo["full_name"] for repo in repos}:
        message = "One of those repositories is not in your public list. Please pick again."
        return _repos_page(request, session, repos, [], message)

    sessions.save_selected_repos(request, picked)
    return RedirectResponse("/work", 303)


@app.get("/work")
def show_work(request: Request):
    """Open at once. The page then loads each repo from the route below."""
    session = sessions.get_session(request)
    if session is None:
        return _back_to_sign_in()
    if not session["selected_repos"]:
        return RedirectResponse("/repos", 303)
    repos = [
        {"name": name, "url": f"/work/{number}"}
        for number, name in enumerate(session["selected_repos"], start=1)
    ]
    context = {
        "candidate": session["github_login"],
        "repos": repos,
        "is_sample": False,
        "report_url": "/report",
        # The count comes from sign-in, so it can be older than the list they picked from.
        "public_repo_count": max(session["public_repo_count"], len(repos)),
    }
    return templates.TemplateResponse(request, "work.html", context)


@app.get("/work/{number}")
def show_repo_work(request: Request, number: int):
    """Return the report for the visitor's 1st or 2nd pick, never for any other repo."""
    session = sessions.get_session(request)
    if session is None:
        return Response(headers={"HX-Redirect": "/"})  # Tells HTMX to open the home page
    if not 1 <= number <= len(session["selected_repos"]):
        raise AppError("That repository is not one of your picks.", 404)

    name, login = session["selected_repos"][number - 1], session["github_login"]
    return _repo_card(request, name, login, lambda: github_client.get_repo_data(name, login))


@app.get("/samples/{sample_id}")
def show_sample(request: Request, sample_id: str):
    """The same page as /work, for a made-up candidate. No sign-in needed."""
    sample = _find_sample(sample_id)
    repos = [{"name": sample["repo"], "url": f"/samples/{sample_id}/repo"}]
    report_url = f"/samples/{sample_id}/report"
    context = {"candidate": sample["name"], "repos": repos, "is_sample": True, "report_url": report_url}
    return templates.TemplateResponse(request, "work.html", context)


@app.get("/samples/{sample_id}/repo")
def show_sample_repo(request: Request, sample_id: str):
    sample = _find_sample(sample_id)
    return _repo_card(
        request, sample["repo"], sample["name"], lambda: github_client.get_sample_data(sample_id)
    )


@app.post("/report")
def create_report(request: Request):
    """Check the visitor's picks, save the result and open its share link."""
    session = sessions.get_session(request)
    if session is None:
        return _back_to_sign_in()
    if not session["selected_repos"]:
        return RedirectResponse("/repos", 303)
    share_id = reports.create_report(
        session["github_login"], session["selected_repos"], session["public_repo_count"]
    )
    return RedirectResponse(f"/p/{share_id}?new=1", 303)


@app.post("/samples/{sample_id}/report")
def open_sample_report(sample_id: str):
    _find_sample(sample_id)
    share_id, _ = reports.get_sample_report(sample_id)
    return RedirectResponse(f"/p/{share_id}", 303)


@app.get("/p/{share_id}")
def show_report(request: Request, share_id: str, new: bool = False):
    """The page a recruiter opens. No sign-in, and no calls to GitHub."""
    saved = reports.get_report(share_id)
    context = {
        "report": saved["profile"],
        "created_at": saved["created_at"],
        "expires_at": saved["expires_at"],
        "share_url": f"{settings.app_url.rstrip('/')}/p/{share_id}" if new else None,
    }
    return templates.TemplateResponse(request, "profile.html", context)


@app.get("/compare")
def compare_samples(request: Request):
    with ThreadPoolExecutor() as pool:  # Both at once, because each can take a while
        samples = list(pool.map(reports.get_sample_report, SAMPLES))
    return templates.TemplateResponse(request, "compare.html", {"samples": samples})


@app.get("/health")
def health():
    # Describes the settings, but never shows the token or database address.
    return {
        "status": "ok",
        "github_token_set": bool(settings.github_token),
        "database": database_status(),
    }


def _find_sample(sample_id):
    if sample_id not in SAMPLES:
        raise AppError(f'We have no sample called "{sample_id}". Try Aman or Neha on the home page.', 404)
    return SAMPLES[sample_id]


def _repo_card(request, name, candidate, read_data):
    """Real users and samples both end here, so they get the same checks and report."""
    context = {"name": name, "candidate": candidate}
    try:
        context["repo"] = reports.build_repo(read_data())
    except AppError as error:
        context["error"] = error.message  # Shown inside the card, with "Try again"
    return templates.TemplateResponse(request, "work_repo.html", context)


def _back_to_sign_in():
    response = RedirectResponse("/", 303)
    response.delete_cookie(sessions.COOKIE_NAME)
    return response


def _repos_page(request, session, repos, checked, error="", verified=False):
    return templates.TemplateResponse(
        request,
        "repos.html",
        {
            "github_login": session["github_login"],
            "public_repo_count": session["public_repo_count"],
            "repos": repos,
            "saved": session["selected_repos"],
            "checked": checked,
            "error": error,
            "verified": verified,
            "list_is_full": len(repos) >= github_client.MAX_REPOS,
        },
        status_code=400 if error else 200,
    )
