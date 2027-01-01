"""Builds a recruiter report from the real checks and score, and saves it in Postgres.

A report is a snapshot: it is made once, saved under a random share ID, and not changed.
"""

import secrets
from urllib.parse import quote

from psycopg.types.json import Jsonb

from app import github_client
from app.authenticity import check_copied_files, run_checks
from app.db import connect
from app.errors import AppError
from app.samples import SAMPLES
from app.scoring import score_repo

REPORT_DAYS = 30
SAMPLE_REUSE_MINUTES = 60  # Visitors share one sample report for this long
MATCHES_SHOWN = 10


# Building


def create_report(login, repo_names, public_repo_count):
    """Check and save the repos a signed-in person picked. Return the share ID."""
    repos = [build_repo(github_client.get_repo_data(name, login)) for name in repo_names]
    report = {
        "candidate": login,
        "is_sample": False,
        # The count comes from sign-in, so it can be older than the list they picked from.
        "public_repo_count": max(public_repo_count, len(repos)),
        "repos": repos,
    }
    return save_report(login, report)


def get_sample_report(sample_id):
    """Return the share ID and report of a sample, making a new one if the last is old."""
    owner = f"sample:{sample_id}"  # GitHub logins cannot contain a colon
    saved = find_recent_report(owner)
    if saved:
        return saved["share_id"], saved["profile"]
    report = {
        "candidate": SAMPLES[sample_id]["name"],
        "is_sample": True,
        "public_repo_count": None,  # Samples are made up, so there is no real account to count
        "repos": [build_repo(github_client.get_sample_data(sample_id))],
    }
    return save_report(owner, report), report


def build_repo(data):
    """Run the checks and the score, and add a GitHub link to everything we claim."""
    copied = check_copied_files(data)
    flags = run_checks(data, copied)
    details = data["details"]
    url = details["url"]
    # Link to the version we read, so the link still shows the same code later.
    version = data["commits"][0]["sha"] if data["commits"] else "HEAD"

    def link(path):
        return file_url(url, version, path)

    result = score_repo(data, copied, flags)
    for skill in result["skills"]:
        skill["own_files"] = [file | {"url": link(file["path"])} for file in skill["own_files"]]
        skill["quality_found"] = [
            {"name": name, "path": path, "url": link(path)}
            for name, path in skill["quality_found"].items()
        ]

    source = copied["source"]
    return result | {
        "name": details["full_name"],
        "url": url,
        "is_fork": details["is_fork"],
        # Shown on the page only. score_repo ran above and does not use them.
        "stars": details["stars"],
        "updated": (details["pushed_at"] or "")[:10],
        "flags": flags,
        "source": source,
        "match_count": len(copied["matches"]),
        "matches": [
            {
                "path": match["path"],
                "url": link(match["path"]),
                "source_path": match["source_path"],
                "source_url": file_url(source["url"], "HEAD", match["source_path"]),
            }
            for match in copied["matches"][:MATCHES_SHOWN]
        ],
        "warnings": data["warnings"],
    }


def file_url(repo_url, version, path):
    return f"{repo_url}/blob/{version}/{quote(path)}"


# Saving


def save_report(owner, report):
    share_id = secrets.token_urlsafe(16)  # 128 random bits, so it cannot be guessed
    with connect() as conn:
        conn.execute("DELETE FROM recruiter_profiles WHERE expires_at <= now()")
        conn.execute(
            "INSERT INTO recruiter_profiles (share_id, github_login, profile, expires_at)"
            " VALUES (%s, %s, %s, now() + make_interval(days => %s))",
            [share_id, owner, Jsonb(report), REPORT_DAYS],
        )
    return share_id


def get_report(share_id):
    """Return the saved row: the report, and when it was made and expires."""
    with connect() as conn:
        row = conn.execute(
            "SELECT profile, created_at, expires_at FROM recruiter_profiles"
            " WHERE share_id = %s AND expires_at > now()",
            [share_id],
        ).fetchone()
    if row is None:
        raise AppError("We could not find this report. The link may be wrong or may have expired.", 404)
    return row


def find_recent_report(owner):
    with connect() as conn:
        return conn.execute(
            "SELECT share_id, profile FROM recruiter_profiles WHERE github_login = %s"
            " AND expires_at > now() AND created_at > now() - make_interval(mins => %s)"
            " ORDER BY created_at DESC LIMIT 1",
            [owner, SAMPLE_REUSE_MINUTES],
        ).fetchone()
