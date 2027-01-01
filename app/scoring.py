"""Scores the evidence for a candidate's own work in one repo, out of 100.

Own files (50) + work over time (25) + quality (25). It works the same way for every
programming language. Only files that the candidate changed, and that do not match an
older repo, can earn points. The score says how much evidence there is, not how good
the person is.

To try it: python -m app.scoring aman
           python -m app.scoring OWNER/REPO
"""

import re
import sys
from collections import Counter
from pathlib import PurePosixPath

from app.authenticity import check_copied_files, is_own_code, load_repo, run_checks
from app.code_lines import CODE_FILES, NOTEBOOK, count_meaningful_lines
from app.errors import AppError

POINTS_PER_FILE, MAX_FILE_POINTS = 10, 50
POINTS_PER_DAY, MAX_DAY_POINTS = 5, 25
MIN_LINES = 10  # For a meaningful file, and for an active day
QUALITY_POINTS = {"tests": 10, "README with setup steps": 5, "dependency file": 5, "CI": 5}
STRONG, ATTENTION = 65, 35

COPIED = "Flagged: copied or suspicious work"
NO_CODE = "No code to score"

# All of these are matched against names in lower case, except TEST_CLASSES.
DEPENDENCY_FILES = re.compile(
    r"requirements[\w.-]*\.txt|pyproject\.toml|pipfile|setup\.py|setup\.cfg|environment\.ya?ml"  # Python
    r"|package\.json|deno\.jsonc?"  # JavaScript
    r"|cargo\.toml|go\.mod|composer\.json|gemfile|.+\.gemspec|pubspec\.yaml"
    r"|pom\.xml|build\.gradle(\.kts)?|build\.sbt"  # Java, Kotlin, Scala
    r"|.+\.(cs|fs)proj|cmakelists\.txt|makefile|conanfile\.(txt|py)|vcpkg\.json|platformio\.ini"  # .NET, C, C++
    r"|package\.swift|podfile|mix\.exs|description|renv\.lock|.+\.cabal|stack\.yaml|project\.toml|foundry\.toml"
)
CI_FILES = r"\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|\.circleci/config\.yml|\.travis\.yml|azure-pipelines\.yml|jenkinsfile"
CONFIG_FILES = r"(conf|config|settings)\.\w+|setup\.(py|js|ts)|.+\.config\.\w+|\..+rc\.\w+|.+\.gradle\.kts"
GENERATED_FILES = re.compile(
    r"\.(g|designer|generated|freezed|pb)\.\w+$|[._]generated\.\w+$|assemblyinfo\.cs$|(^|/)\.ipynb_checkpoints/"
    r"|(^|/)(ios|macos|linux|windows)/(runner|runnertests|flutter)/"  # Made by "flutter create"
)
DOC_FOLDERS = {"doc", "docs"}
TEST_FILES = r"test_.+\.\w+|.+_(test|spec)\.\w+|.+\.(test|spec)\.\w+"
TEST_CLASSES = r"(\w*(Test|Tests|Spec)|Test[A-Z]\w*)\.\w+"  # UserTest.java, but not Latest.java
TEST_FOLDERS = {"test", "tests", "__tests__", "spec", "specs"}
NOT_TESTS = {".html", ".htm", ".css", ".scss", ".sass", ".less", ".sql"}  # Usually sample data
RUST_TEST = re.compile(r"^\+\s*#\[(\w+::)*test\b", re.MULTILINE)  # Rust keeps tests beside the code
SETUP_STEPS = re.compile(
    r"^#+ .*\b(set ?up|install|installation|getting started|how to run|quick ?start)\b"
    r"|\b(pip3? install|poetry install|uv sync|npm (install|ci|start|run)|yarn install|pnpm install"
    r"|docker[ -]compose up|python3? (-m )?\w|node \w+|uvicorn \w|flask run)"
    # Some of these are also English words, so they must start a line or follow ` or $.
    r"|(^|[`$])[ \t]*(cargo (run|build|install|test)|go (run|build|get|install|test|mod)\b|composer install"
    r"|(\./)?mvnw? \w|(\./)?gradlew? \w|bundle install|gem install|dotnet (run|build|restore|test)|cmake "
    r"|flutter (run|pub)|dart (run|pub)|swift (run|build)|mix deps\.get|sbt \w|(stack|cabal) (build|run)"
    r"|php artisan|rails s|Rscript \w|docker (build|run)|make([ \t]+[\w-]+)?[ \t]*(`|$))",
    re.IGNORECASE | re.MULTILINE,
)


# Sorting files into kinds


def is_code(path):
    """Leave out docs, config, libraries, generated files, and everything that is not code."""
    parts = PurePosixPath(path.lower())
    return (
        (parts.suffix in CODE_FILES or parts.suffix == NOTEBOOK)
        and is_own_code(path)
        and not DOC_FOLDERS & set(parts.parts[:-1])
        and not re.fullmatch(CONFIG_FILES, parts.name)
        and not DEPENDENCY_FILES.fullmatch(parts.name)
        and not GENERATED_FILES.search(path.lower())
    )


def is_test(path):
    parts = PurePosixPath(path.lower())
    if not is_code(path) or parts.suffix in NOT_TESTS:
        return False
    in_folder = TEST_FOLDERS & set(parts.parts[:-1]) and parts.name not in ("__init__.py", "conftest.py")
    return bool(
        in_folder
        or re.fullmatch(TEST_FILES, parts.name)
        or re.fullmatch(TEST_CLASSES, PurePosixPath(path).name)
    )


# Scoring


def score_repo(data, copied, flags):
    """Return the score, status and reasons for one repo. Makes no network calls.

    copied comes from check_copied_files, and flags from run_checks.
    """
    commits = [c for c in data["commits"] if c["by_candidate"] and not c["is_merge"]]
    copied_paths = {match["path"] for match in copied["matches"]}
    copied_shas = {match["sha"] for match in copied["matches"]}
    current_paths = {file["path"] for file in data["files"]}

    lines_per_file, lines_per_day = Counter(), Counter()
    commits_per_day = {}  # Day -> {commit link: message}
    notebook_days = set()
    changed_paths, rust_tests = set(), set()
    unread_notebooks = set()
    unreadable = 0
    for commit in commits:
        day = commit["authored_at"][:10]
        for file in commit["files"] or []:
            path = file["path"]
            if path in copied_paths or file["sha"] in copied_shas or file["status"] == "removed":
                continue  # Copied files earn nothing
            changed_paths.add(path)
            if not is_code(path):
                continue
            if path.lower().endswith(NOTEBOOK):
                # A notebook's patch is full of outputs, so we use the code in it now.
                lines = data["notebooks"].get(path)
                if lines is None and path in current_paths:
                    unread_notebooks.add(path)
                lines_per_file[path] = lines or 0
                if lines_per_file[path] >= MIN_LINES:
                    notebook_days.add(day)
                    commits_per_day.setdefault(day, {})[commit["url"]] = commit["message"]
                continue
            if file["patch"] is None:
                unreadable += file["lines_added"] > 0
                continue
            lines = count_meaningful_lines(file["patch"], path)
            lines_per_file[path] += lines
            # Small commits on the same day add up, and are never a problem.
            lines_per_day[day] += lines
            if lines:
                commits_per_day.setdefault(day, {})[commit["url"]] = commit["message"]
            if path.lower().endswith(".rs") and RUST_TEST.search(file["patch"]):
                rust_tests.add(path)

    own_paths = changed_paths & current_paths  # Still in the repo
    files = [
        {"path": path, "lines": lines}
        for path, lines in lines_per_file.most_common()  # Biggest first
        if lines >= MIN_LINES and path in own_paths
    ]
    days = [
        {
            "date": day,
            "lines": lines_per_day[day],  # Without notebooks
            "commits": [{"url": url, "message": text} for url, text in commits_per_day[day].items()],
        }
        for day in sorted(commits_per_day)
        if lines_per_day[day] >= MIN_LINES or day in notebook_days
    ]

    breakdown = None  # Stays None when the repo has no code at all
    if files or any(is_code(path) for path in current_paths):
        breakdown = _add_points(files, days, own_paths, rust_tests, data["readme"])
    wrote_code = lines_per_file.total() > 0 or unreadable > 0 or bool(unread_notebooks)
    status, reason = _decide_status(breakdown, wrote_code, flags)
    return {
        "score": breakdown["score"] if breakdown else None,
        "status": status,
        "reason": reason,
        "activity": f"{_count(len(commits), 'commit')}, {_count(len(days), 'day')} with meaningful code changes",
        "breakdown": breakdown,
        "notes": _list_notes(commits, unreadable, len(unread_notebooks), len(copied_paths)),
    }


def _add_points(files, days, own_paths, rust_tests, readme):
    found = {}  # Quality item -> the file that shows it
    if files:  # Without own code, a README or CI file says nothing about the candidate's work
        for path in sorted(own_paths, reverse=True):  # So the first in the alphabet is kept
            if is_test(path) or path in rust_tests:
                found["tests"] = path
            if readme and path == readme["path"] and SETUP_STEPS.search(readme["text"]):
                found["README with setup steps"] = path
            if DEPENDENCY_FILES.fullmatch(PurePosixPath(path.lower()).name) and is_own_code(path):
                found["dependency file"] = path
            if re.fullmatch(CI_FILES, path.lower()):
                found["CI"] = path
        found = {name: found[name] for name in QUALITY_POINTS if name in found}

    file_points = min(len(files) * POINTS_PER_FILE, MAX_FILE_POINTS)
    day_points = min(len(days) * POINTS_PER_DAY, MAX_DAY_POINTS)
    quality_points = sum(QUALITY_POINTS[name] for name in found)
    return {
        "score": file_points + day_points + quality_points,
        "file_points": file_points,
        "day_points": day_points,
        "quality_points": quality_points,
        "own_files": files,
        "days": days,
        "quality_found": found,
        "quality_missing": [name for name in QUALITY_POINTS if name not in found],
    }


def _decide_status(breakdown, wrote_code, flags):
    """Return the status and the reason for it. The first rule that fits wins."""
    raised = [flag for flag in flags if flag["level"] in ("red", "amber")]
    reds = sum(flag["level"] == "red" for flag in raised)
    if reds or len(raised) >= 2:
        reason = " ".join(f"{flag['check']}: {flag['reason']}" for flag in raised)
        return COPIED, reason

    reason = _explain_score(breakdown, wrote_code)
    if raised:
        reason += f" One thing to check. {raised[0]['check']}: {raised[0]['reason']}"
    unfinished = [flag["check"] for flag in flags if flag["level"] == "not_completed"]
    if unfinished:
        reason += f" Not completed: {', '.join(unfinished)}, so this could change."

    if breakdown is None:
        return NO_CODE, reason
    if breakdown["score"] >= STRONG:
        return "Strong evidence", reason
    if breakdown["score"] >= ATTENTION:
        return "Needs attention", reason
    reason += " This means we could not see enough, not that the person lacks the skill."
    return "Flagged: too little evidence", reason


def _explain_score(breakdown, wrote_code):
    if breakdown is None:
        return "We found no code files that we can score in this repository."
    if not wrote_code:
        return "This repository has code, but we found none by the candidate in the commits we read."
    if not breakdown["own_files"]:
        return (
            "This repository has code, but we found no file where the candidate wrote at least"
            f" {MIN_LINES} meaningful lines of their own."
        )
    reason = (
        f"The project scored {breakdown['score']} out of 100:"
        f" {breakdown['file_points']} for {_count(len(breakdown['own_files']), 'own file')},"
        f" {breakdown['day_points']} for {_count(len(breakdown['days']), 'active day')}"
        f" and {breakdown['quality_points']} for quality"
    )
    found, missing = breakdown["quality_found"], breakdown["quality_missing"]
    reason += f" ({', '.join(found)})." if found else "."
    if missing:
        reason += f" Not found: {', '.join(missing)}."
    return reason


def _list_notes(commits, unreadable, unread_notebooks, copied_count):
    notes = []
    if copied_count:
        notes.append(f"{_count(copied_count, 'file')} matching an older repository earned no points.")
    unread = sum(commit["files"] is None for commit in commits)
    if unread:
        notes.append(f"We did not read the code of {_count(unread, 'commit')}, so the real score may be higher.")
    if unreadable:
        notes.append(f"{_count(unreadable, 'file change')} were too large for GitHub to show, and earned no points.")
    if unread_notebooks:
        notes.append(f"We could not read {_count(unread_notebooks, 'notebook')}, so the real score may be higher.")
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
    print(f"{result['status']} ({'no score' if result['score'] is None else str(result['score']) + '/100'})")
    print(result["activity"])
    print(f"Reason: {result['reason']}")
    parts = result["breakdown"]
    if parts:
        print(f"  {parts['score']} = {parts['file_points']} + {parts['day_points']} + {parts['quality_points']}")
    for note in result["notes"]:
        print(f"Note: {note}")
