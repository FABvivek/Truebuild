"""Connects to Postgres. Run `python -m app.db` once to create the tables."""

from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from app.config import settings

SCHEMA_FILE = Path(__file__).parent / "schema.sql"


def connect():
    """Open one short-lived connection. Use it as `with connect() as conn:`.

    Neon's pooler shares connections between requests, so we do not keep our
    own pool, and we turn off prepared statements, which belong to one connection.
    """
    if not settings.database_url:
        raise psycopg.OperationalError("DATABASE_URL is not set")
    return psycopg.connect(
        settings.database_url,
        connect_timeout=5,
        prepare_threshold=None,
        row_factory=dict_row,
    )


def create_tables():
    with connect() as conn:
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


def database_status():
    """Return "ok" or a short description of the problem, without raising an error."""
    if not settings.database_url:
        return "not configured"
    try:
        with connect() as conn:
            row = conn.execute("SELECT to_regclass('sessions') IS NOT NULL AS ready").fetchone()
        return "ok" if row["ready"] else "tables missing"
    except psycopg.Error:
        return "unavailable"


if __name__ == "__main__":
    try:
        create_tables()
    except psycopg.Error as error:
        # Show only the error type: the full message can include connection details.
        raise SystemExit(
            f"Could not create the tables ({type(error).__name__}). "
            "Check DATABASE_URL in .env and that the Neon database is running."
        )
    print("Tables are ready.")
