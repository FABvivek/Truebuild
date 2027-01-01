"""Starts the TrueBuild web app."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.db import database_status

APP_DIR = Path(__file__).parent

app = FastAPI(title="TrueBuild")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")


@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(request, "home.html")


@app.get("/health")
def health():
    # Describes the settings, but never shows the token or database address.
    return {
        "status": "ok",
        "github_token_set": bool(settings.github_token),
        "database": database_status(),
    }
