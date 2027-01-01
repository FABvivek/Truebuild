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

Open http://127.0.0.1:8000. The home page works without a GitHub token or a database. Add both settings to `.env` when you have them.

### Database (Neon Postgres)

1. Create a project on [Neon](https://neon.com) and open **Connect**.
2. Turn on **Connection pooling** and copy the connection string. Its host name contains `-pooler`.
3. Put it in `.env` as `DATABASE_URL`.
4. Create the tables. This is safe to run more than once:

```powershell
.venv\Scripts\python -m app.db
```

`/health` then shows `"database": "ok"`.

| Table | What it stores |
|---|---|
| `sessions` | Signed-in visitors, with a hash of the session token |
| `github_cache` | Saved GitHub API responses |
| `recruiter_profiles` | Finished skill profiles that recruiters open by link |

### Tests

```powershell
.venv\Scripts\python -m pytest
```

The table tests are skipped unless `TEST_DATABASE_URL` points to a Postgres database kept for testing. Do not use the live one.

## Deploy on Vercel

1. Import the GitHub repo in Vercel. It finds the FastAPI app in `app/main.py`, so no start command is needed.
2. Add the environment variables `DATABASE_URL` (the pooled string) and `GITHUB_TOKEN`.
3. Deploy, then open `/health`.

Local files do not persist on Vercel, so sessions, cached data and results belong in Postgres, never in memory or local files.

## Known limits

- No GitHub analysis exists yet, so the app cannot assess anyone.
- All three home page buttons are marked "Coming soon" and do nothing.
- The database tables exist, but no feature saves anything to them yet.
- If the database is down, the home page still loads, but features that need saved data will not work.
- Expired rows are not deleted automatically yet.

## Stack

FastAPI, Jinja2, httpx, and Postgres on Neon through psycopg. HTMX will be added when a feature needs it.

## AI tools used

- Claude Code: planning before the event, and help writing codes.
