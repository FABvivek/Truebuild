"""Sign-in sessions, stored in Postgres.

The browser's cookie holds a random session token, and we store only its hash.
We never store a GitHub access token.
"""

import hashlib
import secrets

from psycopg.types.json import Jsonb

from app.db import connect

COOKIE_NAME = "session"
SESSION_SECONDS = 24 * 60 * 60


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(github_login, public_repo_count):
    """Save a new session and return the token for the cookie."""
    token = secrets.token_urlsafe(32)
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= now()")
        conn.execute(
            "INSERT INTO sessions (token_hash, github_login, public_repo_count, expires_at)"
            " VALUES (%s, %s, %s, now() + make_interval(secs => %s))",
            [hash_token(token), github_login, public_repo_count, SESSION_SECONDS],
        )
    return token


def get_session(request):
    """Return the visitor's session, or None if they are not signed in."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    with connect() as conn:
        return conn.execute(
            "SELECT github_login, public_repo_count, selected_repos FROM sessions"
            " WHERE token_hash = %s AND expires_at > now()",
            [hash_token(token)],
        ).fetchone()


def save_selected_repos(request, repo_names):
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET selected_repos = %s WHERE token_hash = %s",
            [Jsonb(repo_names), hash_token(request.cookies[COOKIE_NAME])],
        )


def delete_session(request):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        with connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = %s", [hash_token(token)])
