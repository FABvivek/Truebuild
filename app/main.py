"""Starts the TrueBuild web app and serves its pages."""

import logging
from pathlib import Path

import psycopg
from fastapi import FastAPI, Form, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app import auth, github_client, key_checks, sessions
from app.config import settings
from app.db import database_status
from app.errors import AppError
from app.pages import templates
from app.repo_summary import summarize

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
    context = {"github_login": session["github_login"], "repo_names": session["selected_repos"]}
    return templates.TemplateResponse(request, "work.html", context)


@app.get("/work/{number}")
def show_repo_work(request: Request, number: int):
    """Return the card for the visitor's 1st or 2nd pick, never for any other repo."""
    session = sessions.get_session(request)
    if session is None:
        return Response(headers={"HX-Redirect": "/"})  # Tells HTMX to open the home page
    if not 1 <= number <= len(session["selected_repos"]):
        raise AppError("That repository is not one of your picks.", 404)

    name, login = session["selected_repos"][number - 1], session["github_login"]
    context = {"name": name, "github_login": login}
    try:
        context["summary"] = summarize(github_client.get_repo_data(name, login), login)
    except AppError as error:
        context["error"] = error.message  # Shown inside the card, with "Try again"
    return templates.TemplateResponse(request, "work_repo.html", context)


@app.get("/health")
def health():
    # Describes the settings, but never shows the token or database address.
    return {
        "status": "ok",
        "github_token_set": bool(settings.github_token),
        "database": database_status(),
    }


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
