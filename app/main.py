"""Starts the TrueBuild web app."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import settings

APP_DIR = Path(__file__).parent

app = FastAPI(title="TrueBuild")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")


@app.get("/")
def home(request: Request):
    return templates.TemplateResponse(request, "home.html")


@app.get("/health")
def health():
    # Says whether a token is set, but never shows the token itself.
    return {"status": "ok", "github_token_set": bool(settings.github_token)}
