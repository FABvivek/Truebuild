"""One-time keys that prove a visitor controls a GitHub account.

Each key belongs to one browser and one username, and is stored in Postgres.
The browser's cookie holds a random token, and we store only its hash.
"""

import re
import secrets

from app.db import connect
from app.errors import AppError
from app.sessions import hash_token

COOKIE_NAME = "key_check"
KEY_MINUTES = 15
MAX_ATTEMPTS = 10
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # No 0/O or 1/I/L, which look alike


def new_key():
    return "TB-" + "".join(secrets.choice(ALPHABET) for _ in range(8))


def key_in_bio(key, bio):
    """True only for the whole key, not for part of a longer word."""
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(key)}(?![A-Za-z0-9])", bio) is not None


def start(browser_token, github_login):
    """Save a new key for this browser, replacing any earlier one."""
    with connect() as conn:
        conn.execute("DELETE FROM key_checks WHERE expires_at <= now()")
        # A new key keeps the old attempt count, so asking for one is no way
        # around the limit. Once the limit is reached, the old key must expire.
        saved = conn.execute(
            "INSERT INTO key_checks (browser_hash, github_login, key, expires_at)"
            " VALUES (%s, %s, %s, now() + make_interval(mins => %s))"
            " ON CONFLICT (browser_hash) DO UPDATE SET"
            " github_login = EXCLUDED.github_login, key = EXCLUDED.key,"
            " expires_at = EXCLUDED.expires_at"
            " WHERE key_checks.attempts < %s"
            " RETURNING key",
            [hash_token(browser_token), github_login, new_key(), KEY_MINUTES, MAX_ATTEMPTS],
        ).fetchone()
    if saved is None:
        raise _too_many_attempts()


def get(browser_token):
    """Return this browser's key, or explain that it has expired."""
    with connect() as conn:
        check = conn.execute(
            "SELECT github_login, key, attempts,"
            " ceil(extract(epoch FROM expires_at - now()) / 60)::int AS minutes_left"
            " FROM key_checks WHERE browser_hash = %s AND expires_at > now()",
            [hash_token(browser_token)],
        ).fetchone()
    if check is None:
        raise AppError("Your key has expired or was not found. Enter your GitHub profile link to get a new one.")
    return check


def use_attempt(browser_token):
    """Count one attempt, then return the key. Refuse if none are left."""
    with connect() as conn:
        counted = conn.execute(
            "UPDATE key_checks SET attempts = attempts + 1"
            " WHERE browser_hash = %s AND expires_at > now() AND attempts < %s"
            " RETURNING key",
            [hash_token(browser_token), MAX_ATTEMPTS],
        ).fetchone()
    check = get(browser_token)  # Explains an expired key
    if counted is None:
        raise _too_many_attempts()
    return check


def delete(browser_token):
    with connect() as conn:
        conn.execute("DELETE FROM key_checks WHERE browser_hash = %s", [hash_token(browser_token)])


def _too_many_attempts():
    return AppError(f"Too many checks. Please wait {KEY_MINUTES} minutes, then get a new key.", 429)
