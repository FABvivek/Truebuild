# TrueBuild

Turns a candidate's real GitHub work into a skill profile a recruiter can check in under 2 minutes.

**Status:** in development. The home page and `/health` work. GitHub sign-in and the sample profiles are not built yet.

## Setup (Windows PowerShell)

Needs Python 3.11 or newer.

```powershell
git clone https://github.com/FABvivek/Truebuild.git
cd Truebuild
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
.venv\Scripts\python -m uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. The app starts without a GitHub token. To add one, put it in `.env`.

Run the tests:

```powershell
.venv\Scripts\python -m pytest
```

## Deploy on Render

- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Environment variables: `GITHUB_TOKEN`, and `PYTHON_VERSION` set to `3.11.7`

## Known limits

- No GitHub analysis exists yet, so the app cannot assess anyone.
- All three home page buttons are marked "Coming soon" and do nothing.
- Nothing is saved yet. SQLite is planned.

## Stack

FastAPI, Jinja2 and httpx. HTMX and SQLite will be added when a feature needs them.

## AI tools used

- Claude Code: planning before the event, and help writing codes.
