"""Scores the evidence for Python and JavaScript skills in one repo, out of 100.

Own files (50) + work over time (25) + quality (25). Only files that the candidate
changed, and that do not match an older repo, can earn points. The score says how
much evidence there is, not how good the person is.

To try it: python -m app.scoring aman
           python -m app.scoring OWNER/REPO
"""

import re
import sys
from collections import Counter
from pathlib import PurePosixPath

from app.authenticity import check_copied_files, is_own_code, load_repo, run_checks
from app.code_lines import count_meaningful_lines
from app.errors import AppError

POINTS_PER_FILE, MAX_FILE_POINTS = 10, 50
POINTS_PER_DAY, MAX_DAY_POINTS = 5, 25
MIN_LINES = 10  # For a meaningful file, and for an active day
QUALITY_POINTS = {"tests": 10, "README with setup steps": 5, "dependency file": 5, "CI": 5}
STRONG, ATTENTION = 65, 35

SKILLS = {
    "Python": (".py",),
    "JavaScript": (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"),  # Includes TypeScript
}
DEPENDENCY_FILES = {
    "Python": r"requirements[\w.-]*\.txt|pyproject\.toml|pipfile|setup\.py|setup\.cfg|environment\.ya?ml",
    "JavaScript": r"package\.json",
}
CI_FILES = r"\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|\.circleci/config\.yml|\.travis\.yml|azure-pipelines\.yml|jenkinsfile"
CONFIG_FILES = r"(setup|conf|config|settings)\.(py|js|ts)|.+\.config\.\w+|\..+rc\.\w+"
DOC_FOLDERS = {"doc", "docs"}
TEST_FILES = r"test_.+\.py|.+_test\.py|.+\.(test|spec)\.\w+"
TEST_FOLDERS = {"test", "tests", "__tests__"}
SETUP_STEPS = re.compile(
    r"^#+ .*\b(set ?up|install|installation|getting started|how to run|quick ?start)\b"
    r"|\b(pip3? install|poetry install|uv sync|npm (install|ci|start|run)|yarn install|pnpm install"
    r"|docker[ -]compose up|python3? (-m )?\w|node \w+|uvicorn \w|flask run)",
    re.IGNORECASE | re.MULTILINE,
)


# Sorting files into kinds


def skill_of(path):
    """Return the skill a file shows, or None for docs, config, libraries and the rest."""
    parts = PurePosixPath(path.lower())
    if not is_own_code(path) or DOC_FOLDERS & set(parts.parts[:-1]):
        return None
    if re.fullmatch(CONFIG_FILES, parts.name):
        return None
    return next((skill for skill, endings in SKILLS.items() if parts.suffix in endings), None)


def is_test(path):
    parts = PurePosixPath(path.lower())
    in_folder = TEST_FOLDERS & set(parts.parts[:-1]) and parts.name not in ("__init__.py", "conftest.py")
    return bool(in_folder or re.fullmatch(TEST_FILES, parts.name))


# Scoring


def score_repo(data, copied, flags):
    """Return the score, status and reasons for one repo. Makes no network calls.

    copied comes from check_copied_files, and flags from run_checks.
    """
    commits = [c for c in data["commits"] if c["by_candidate"] and not c["is_merge"]]
    copied_paths = {match["path"] for match in copied["matches"]}
    copied_shas = {match["sha"] for match in copied["matches"]}

    lines_per_file = {skill: Counter() for skill in SKILLS}
    lines_per_day = {skill: Counter() for skill in SKILLS}
    commits_per_day = {skill: {} for skill in SKILLS}  # Day -> {commit link: message}
    changed_paths = set()
    unreadable = 0
    for commit in commits:
        for file in commit["files"] or []:
            path = file["path"]
            if path in copied_paths or file["sha"] in copied_shas or file["status"] == "removed":
                continue  # Copied files earn nothing
            changed_paths.add(path)
            skill = skill_of(path)
            if skill is None:
                continue
            if file["patch"] is None:
                unreadable += file["lines_added"] > 0
                continue
            lines = count_meaningful_lines(file["patch"], skill)
            lines_per_file[skill][path] += lines
            # Small commits on the same day add up, and are never a problem.
            day = commit["authored_at"][:10]
            lines_per_day[skill][day] += lines
            if lines:
                commits_per_day[skill].setdefault(day, {})[commit["url"]] = commit["message"]

    own_paths = changed_paths & {file["path"] for file in data["files"]}  # Still in the repo
    skills = []
    for skill in SKILLS:
        files = [
            {"path": path, "lines": lines}
            for path, lines in lines_per_file[skill].most_common()  # Biggest first
            if lines >= MIN_LINES and path in own_paths
        ]
        days = [
            {
                "date": day,
                "lines": lines,
                "commits": [
                    {"url": url, "message": message}
                    for url, message in commits_per_day[skill][day].items()
                ],
            }
            for day, lines in sorted(lines_per_day[skill].items())
            if lines >= MIN_LINES
        ]
        in_repo = any(skill_of(file["path"]) == skill for file in data["files"])
        if in_repo or files:
            skills.append(_score_skill(skill, files, days, own_paths, data["readme"]))
    skills.sort(key=lambda skill: -skill["score"])  # The best skill is the main score

    best = skills[0] if skills else None
    score = best["score"] if best else 0
    active_days = best["active_days"] if best else 0
    status, reason = _decide_status(score, best, flags)
    return {
        "score": score,
        "main_skill": best["skill"] if best else None,
        "status": status,
        "reason": reason,
        "activity": f"{_count(len(commits), 'commit')}, {_count(active_days, 'day')} with meaningful code changes",
        "skills": skills,
        "notes": _list_notes(commits, unreadable, len(copied_paths)),
    }


def _score_skill(skill, files, days, own_paths, readme):
    found = {}  # Quality item -> the file that shows it
    if files:  # Without own code, a README or CI file says nothing about this skill
        for path in sorted(own_paths, reverse=True):  # So the first in the alphabet is kept
            if is_test(path) and skill_of(path) == skill:
                found["tests"] = path
            if readme and path == readme["path"] and SETUP_STEPS.search(readme["text"]):
                found["README with setup steps"] = path
            if re.fullmatch(DEPENDENCY_FILES[skill], PurePosixPath(path.lower()).name):
                found["dependency file"] = path
            if re.fullmatch(CI_FILES, path.lower()):
                found["CI"] = path
        found = {name: found[name] for name in QUALITY_POINTS if name in found}

    file_points = min(len(files) * POINTS_PER_FILE, MAX_FILE_POINTS)
    day_points = min(len(days) * POINTS_PER_DAY, MAX_DAY_POINTS)
    quality_points = sum(QUALITY_POINTS[name] for name in found)
    return {
        "skill": skill,
        "score": file_points + day_points + quality_points,
        "file_points": file_points,
        "day_points": day_points,
        "quality_points": quality_points,
        "own_files": files,
        "active_days": len(days),
        "days": days,
        "quality_found": found,
        "quality_missing": [name for name in QUALITY_POINTS if name not in found],
    }


def _decide_status(score, best, flags):
    """Return the status and the reason for it. The first rule that fits wins."""
    raised = [flag for flag in flags if flag["level"] in ("red", "amber")]
    reds = sum(flag["level"] == "red" for flag in raised)
    if reds or len(raised) >= 2:
        reason = " ".join(f"{flag['check']}: {flag['reason']}" for flag in raised)
        return "Flagged: copied or suspicious work", reason

    reason = _explain_score(best)
    if raised:
        reason += f" One thing to check. {raised[0]['check']}: {raised[0]['reason']}"
    unfinished = [flag["check"] for flag in flags if flag["level"] == "not_completed"]
    if unfinished:
        reason += f" Not completed: {', '.join(unfinished)}, so this could change."

    if score >= STRONG:
        return "Strong evidence", reason
    if score >= ATTENTION:
        return "Needs attention", reason
    reason += " This means we could not see enough, not that the person lacks the skill."
    return "Flagged: too little evidence", reason


def _explain_score(best):
    if best is None:
        return "We found no Python or JavaScript code in this repository."
    if not best["own_files"]:
        return (
            f"We found no {best['skill']} files where the candidate wrote at least"
            f" {MIN_LINES} meaningful lines of their own."
        )
    reason = (
        f"{best['skill']} scored {best['score']} out of 100:"
        f" {best['file_points']} for {_count(len(best['own_files']), 'own file')},"
        f" {best['day_points']} for {_count(best['active_days'], 'active day')}"
        f" and {best['quality_points']} for quality"
    )
    reason += f" ({', '.join(best['quality_found'])})." if best["quality_found"] else "."
    if best["quality_missing"]:
        reason += f" Not found: {', '.join(best['quality_missing'])}."
    return reason


def _list_notes(commits, unreadable, copied_count):
    notes = []
    if copied_count:
        notes.append(f"{_count(copied_count, 'file')} matching an older repository earned no points.")
    unread = sum(commit["files"] is None for commit in commits)
    if unread:
        notes.append(f"We did not read the code of {_count(unread, 'commit')}, so the real score may be higher.")
    if unreadable:
        notes.append(f"{_count(unreadable, 'file change')} were too large for GitHub to show, and earned no points.")
    return notes


def _count(number, word):
    return f"{number} {word}{'' if number == 1 else 's'}"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m app.scoring OWNER/REPO (or aman, or neha)")
    try:
        repo = load_repo(sys.argv[1])
        copied_files = check_copied_files(repo)
    except AppError as error:
        raise SystemExit(error.message)
    result = score_repo(repo, copied_files, run_checks(repo, copied_files))
    print(f"{result['status']} ({result['score']}/100, {result['main_skill']})")
    print(result["activity"])
    print(f"Reason: {result['reason']}")
    for item in result["skills"]:
        print(f"  {item['skill']}: {item['score']} = {item['file_points']} + {item['day_points']} + {item['quality_points']}")
    for note in result["notes"]:
        print(f"Note: {note}")
