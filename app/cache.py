"""Saves GitHub results in Postgres for an hour, so we make fewer requests.

The cache only saves time. If the database is down, we carry on without it.
"""

import logging

import psycopg
from psycopg.types.json import Jsonb

from app.db import connect

CACHE_MINUTES = 60

logger = logging.getLogger("uvicorn.error")


def get(cache_key):
    """Return the saved data, or None if there is none or it is too old."""
    try:
        with connect() as conn:
            row = conn.execute(
                "SELECT data FROM github_cache WHERE cache_key = %s AND expires_at > now()",
                [cache_key],
            ).fetchone()
    except psycopg.Error as error:
        logger.warning("Could not read the cache: %s", type(error).__name__)
        return None
    return row["data"] if row else None


def save(cache_key, data):
    try:
        with connect() as conn:
            conn.execute("DELETE FROM github_cache WHERE expires_at <= now()")
            conn.execute(
                "INSERT INTO github_cache (cache_key, data, expires_at)"
                " VALUES (%s, %s, now() + make_interval(mins => %s))"
                " ON CONFLICT (cache_key) DO UPDATE SET data = EXCLUDED.data,"
                " fetched_at = now(), expires_at = EXCLUDED.expires_at",
                [cache_key, Jsonb(data), CACHE_MINUTES],
            )
    except psycopg.Error as error:
        logger.warning("Could not save to the cache: %s", type(error).__name__)
