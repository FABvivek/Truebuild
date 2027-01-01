"""Builds a recruiter report from the real checks and score, and saves it in Postgres.

A report is a snapshot: it is made once, saved under a random share ID, and not changed.
"""

import secrets
from urllib.parse import quote

from psycopg.types.json import Jsonb

from app import github_client, scoring
from app.authenticity import check_copied_files, run_checks
from app.db import connect
from app.errors import AppError
from app.repo_summary import summarize
from app.samples import SAMPLES
from app.tech_stack import find_tech_stack

REPORT_VERSION = 5  # Raise this when the saved report changes shape
OLDEST_VERSION = 2  # Our pages can still show reports from this version on
REPORT_DAYS = 30
SAMPLE_REUSE_MINUTES = 60  # Visitors share one sample report for this long
MATCHES_SHOWN = 10

# Flags first, then checks we could not finish, so neither is missed.
LEVEL_ORDER = ["red", "amber", "not_completed", "too_small", "green"]

# Shown next to the score, and taken from scoring.py so the two always agree.
RULES = {
    "points_per_file": scoring.POINTS_PER_FILE,
    "max_file_points": scoring.MAX_FILE_POINTS,
    "points_per_day": scoring.POINTS_PER_DAY,
    "max_day_points": scoring.MAX_DAY_POINTS,
    "max_quality_points": sum(scoring.QUALITY_POINTS.values()),
    "min_lines": scoring.MIN_LINES,
}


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

    result = scoring.score_repo(data, copied, flags)
    points = result["breakdown"]
    if points:  # None when there is no code to score
        points["own_files"] = [file | {"url": link(file["path"])} for file in points["own_files"]]
        points["quality_found"] = [
            {"name": name, "path": path, "url": link(path), "points": scoring.QUALITY_POINTS[name]}
            for name, path in points["quality_found"].items()
        ]

    # Worked out after the score, which never sees it.
    tech_stack = find_tech_stack(data, copied)
    for group in tech_stack["groups"]:
        for item in group["items"]:
            # Languages come from GitHub's count for the whole repo, not from one file.
            item["url"] = link(item["path"]) if "path" in item else url
    for package in tech_stack["other_packages"]:
        package["url"] = link(package["path"])

    flags.sort(key=lambda flag: LEVEL_ORDER.index(flag["level"]))
    source = copied["source"]
    return result | {
        "name": details["full_name"],
        "url": url,
        "is_fork": details["is_fork"],
        # Shown on the page only. score_repo ran above and does not use them.
        "stars": details["stars"],
        "updated": (details["pushed_at"] or "")[:10],
        "summary": summarize_result(result, flags),
        "flags": flags,
        "rules": RULES,
        "facts": summarize(data),
        "tech_stack": tech_stack,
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


def summarize_result(result, flags):
    """Say the main reason for the status in one sentence. flags must have the worst first."""
    raised = [flag for flag in flags if flag["level"] in ("red", "amber")]
    unfinished = [flag for flag in flags if flag["level"] == "not_completed"]
    if result["status"] == "Flagged: copied or suspicious work":
        sentence = _first_sentence(raised[0]["reason"])
        others = raised[1:]
        ending = f", and {_name_checks(others)} also raised {'a flag' if len(others) == 1 else 'flags'}"
    else:
        sentence = _first_sentence(result["reason"])
        others = raised
        ending = f", but {_name_checks(others)} raised a flag"
    if others:
        sentence += ending
    if unfinished:
        sentence += f"{', and' if others else ', but'} {_name_checks(unfinished)} could not be completed"
    return sentence + "."


def _first_sentence(text):
    return text.split(". ")[0].rstrip(".")


def _name_checks(flags):
    names = " and ".join(flag["check"].lower() for flag in flags)
    return f"the {names} {'check' if len(flags) == 1 else 'checks'}"


def file_url(repo_url, version, path):
    return f"{repo_url}/blob/{version}/{quote(path)}"


# Saving


def save_report(owner, report):
    report = report | {"version": REPORT_VERSION}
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
    if row["profile"].get("version", 1) < OLDEST_VERSION:
        raise AppError("This report was made by an older version of TrueBuild. Please ask for a new link.", 410)
    return row


def find_recent_report(owner):
    with connect() as conn:
        return conn.execute(
            "SELECT share_id, profile FROM recruiter_profiles WHERE github_login = %s"
            " AND profile->>'version' = %s"
            " AND expires_at > now() AND created_at > now() - make_interval(mins => %s)"
            " ORDER BY created_at DESC LIMIT 1",
            [owner, str(REPORT_VERSION), SAMPLE_REUSE_MINUTES],
        ).fetchone()
