"""Four checks on a repo: copied files, fork, code dump and commit share.

Each check returns a flag with a level, a plain reason and a link to the evidence.
Levels are "red", "amber", "green", "not_completed" (we could not tell) and
"too_small" (there is too little to judge). A flag is a reason to look closer,
not proof of anything, so each reason also gives a likely innocent explanation.

How the copied files check works: Git gives every file a "blob SHA" based only on its contents, so two identical
files always have the same SHA, whatever they are called. Comparing SHAs finds
exact copies without downloading any code. An edited copy has a different SHA,
so this can miss copied work, and a match does not say why the files match.

To try it: python -m app.authenticity aman
           python -m app.authenticity OWNER/REPO
"""

import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from app import cache, github_client
from app.errors import AppError
from app.samples import SAMPLES

AMBER_PERCENT = 20
RED_PERCENT = 50
MAX_SOURCES = 5  # How many possible originals we compare
MIN_FILES = 3  # With fewer files, one match would change the result too much

FORK_FEW_COMMITS = 3  # Fewer than this counts as "almost no commits"
DUMP_PERCENT = 80  # One commit must add more than this share of the lines
DUMP_MIN_LINES = 200  # The repo must have more lines than this
MIN_COMMIT_SHARE = 30

LICENCE_NAMES = ("license", "licence", "copying", "notice", "unlicense")
LOCK_NAMES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "bun.lockb", "go.sum"}
GENERATED_FOLDERS = {"dist", "build", "out", "target", "coverage", "__pycache__", ".next", ".nuxt"}
GENERATED_ENDINGS = (".min.js", ".min.css", ".map", ".pyc", ".snap", "_pb2.py", ".pb.go", ".g.dart")
LIBRARY_FOLDERS = {
    "node_modules", "vendor", "venv", ".venv", "env", "site-packages", "bower_components",
    "third_party", "pods", ".yarn",
}
LIBRARY_FILES = re.compile(r"(jquery|bootstrap|htmx|lodash|d3|vue|react)([.-][\w.-]*)?\.(js|css)")


# Comparing files. These functions make no network calls.


def is_own_code(path):
    """Leave out files that are the same in many projects, or that nobody wrote by hand."""
    path = PurePosixPath(path.lower())
    folders = set(path.parts[:-1])
    return not (
        path.name.startswith(LICENCE_NAMES)
        or path.name in LOCK_NAMES
        or path.name.endswith(".lock")
        or folders & GENERATED_FOLDERS
        or path.name.endswith(GENERATED_ENDINGS)
        or folders & LIBRARY_FOLDERS
        or LIBRARY_FILES.fullmatch(path.name)
    )


def is_comparable(file):
    return file["size"] > 0 and is_own_code(file["path"])


def match_files(files, source_files):
    """Return a pair of paths for each of our files that is also in the source repo."""
    source_paths = {}
    for file in source_files:
        source_paths.setdefault(file["sha"], []).append(file["path"])

    pairs = []
    for file in files:
        same = source_paths.get(file["sha"])
        if same:
            # If the source has several identical files, prefer the one with the same path.
            source_path = file["path"] if file["path"] in same else same[0]
            pairs.append({"path": file["path"], "source_path": source_path, "sha": file["sha"]})
    return pairs


def level_for(percent):
    if percent >= RED_PERCENT:
        return "red"
    if percent >= AMBER_PERCENT:
        return "amber"
    return "green"


# Finding possible originals and comparing them


def check_copied_files(data):
    """Compare a repo, as returned by github_client, with its possible originals.

    "level" is one of:
    - "red" or "amber": many files match an older repo
    - "green": we compared everything we planned to, and few files match
    - "not_completed": something failed, so we cannot say that few files match
    - "too_small": there are not enough files to compare
    """
    details = data["details"]
    cache_key = f"copies:v2:{details['full_name'].lower()}:{details['pushed_at']}"
    result = cache.get(cache_key)
    if result is None:
        result = _compare_with_originals(data)
        if not result["problems"]:  # Try again next time if something failed
            cache.save(cache_key, result)
    return result


def _compare_with_originals(data):
    files = [file for file in data["files"] if is_comparable(file)]
    result = {
        "level": "too_small",
        "percent": None,
        "files_compared": len(files),
        "matches": [],
        "source": None,
        "repos_compared": [],
        "problems": [],
    }
    if len(files) < MIN_FILES:
        return result

    sources, problems = _find_possible_originals(data["details"])
    best = {"source": None, "matches": []}
    for source, source_files, problem in _read_files(sources):
        if problem:
            problems.append(problem)
        if source_files is None:
            continue
        result["repos_compared"].append(source["full_name"])
        matches = match_files(files, source_files)
        # Only "more than", so that a tie keeps the earlier one: the fork parent or oldest repo.
        if len(matches) > len(best["matches"]):
            best = {"source": source, "matches": matches}

    # Rounded down, so that the number we show always agrees with the level.
    percent = len(best["matches"]) * 100 // len(files)
    level = level_for(percent)
    if level == "green" and problems:
        level = "not_completed"  # A check that failed must never look like a pass
    return result | best | {"level": level, "percent": percent, "problems": problems}


def _find_possible_originals(details):
    """Return older repos by other people: the fork parent, then those with a similar name."""
    owner, name = details["full_name"].lower().split("/")
    problems = []
    try:
        found = github_client.search_older_repos(name, details["created_at"])
    except AppError as error:
        found = []
        problems.append(f"The search for similar repositories failed. {error.message}")

    # Prefer exactly the same name, then the most stars.
    found.sort(key=lambda repo: (repo["full_name"].lower().split("/")[1] != name, -repo["stars"]))
    parent = details["parent"]
    if parent:
        found = [parent] + [repo for repo in found if repo["full_name"] != parent["full_name"]]

    sources = [
        {
            "full_name": repo["full_name"],
            "url": repo["url"],
            "created_at": repo["created_at"],
            "stars": repo["stars"],  # For display only
            "updated": repo["updated"],
            "is_fork_parent": repo is parent,
        }
        for repo in found
        if repo["created_at"] < details["created_at"]
        and repo["full_name"].lower().split("/")[0] != owner  # Reusing your own work is fine
    ][:MAX_SOURCES]
    sources.sort(key=lambda repo: (not repo["is_fork_parent"], repo["created_at"]))
    return sources, problems


def _read_files(sources):
    """Return (source, files, problem) for each source, in the same order."""

    def read(source):
        name = source["full_name"]
        try:
            files, cut_short = github_client.get_newest_files(name)
        except AppError as error:
            return source, None, f"{name} could not be compared. {error.message}"
        problem = f"{name} is too large to compare every file." if cut_short else None
        return source, files, problem

    with ThreadPoolExecutor(max_workers=MAX_SOURCES) as pool:
        return list(pool.map(read, sources))


# The flags. These make no network calls.


def run_checks(data, copied):
    """Return one flag for each of the four checks. copied comes from check_copied_files."""
    return [
        copied_files_flag(copied, data),
        fork_flag(data),
        code_dump_flag(data),
        commit_share_flag(data),
    ]


def _flag(check, level, reason, evidence_url):
    return {"check": check, "level": level, "reason": reason, "evidence_url": evidence_url}


def _commits_read(data):
    """Say which commits we looked at, because we only read the newest 200."""
    read, total = len(data["commits"]), data["total_commits"]
    return f"the newest {read} of {total} commits" if total > read else "all commits"


def copied_files_flag(result, data):
    repo_url, source = data["details"]["url"], result["source"]
    url = source["url"] if source else repo_url
    count = f"{len(result['matches'])} of {result['files_compared']} files ({result['percent']}%)"

    if result["level"] == "too_small":
        reason = f"Fewer than {MIN_FILES} files can be compared, so we did not judge this."
    elif result["level"] == "not_completed":
        reason = "This check could not be completed. " + " ".join(result["problems"])
    elif source is None:
        reason = f"We compared {len(result['repos_compared'])} older repositories and no files match."
    else:
        reason = f"{count} are identical to files in the older repository {source['full_name']}."
        if source["is_fork_parent"]:
            reason += " This repository is a fork of it, so matching files are expected."
        elif result["level"] != "green":
            reason += " This can also happen with a shared template, or work moved between accounts."
    return _flag("Copied files", result["level"], reason, url)


def fork_flag(data):
    details = data["details"]
    if not details["is_fork"]:
        return _flag("Fork", "green", "GitHub does not list this as a fork.", details["url"])

    parent = details["parent"]
    origin = f"a fork of {parent['full_name']}" if parent else "a fork"
    own = sum(commit["by_candidate"] and not commit["is_merge"] for commit in data["commits"])
    commits = f"{own or 'no'} {'commit' if own == 1 else 'commits'}"
    few = own < FORK_FEW_COMMITS
    reason = (
        f"This is {origin}, and the candidate made {'only ' if few and own else ''}{commits}"
        f" in {_commits_read(data)}. Most of the code may be other people's work."
        " Forking is a normal way to contribute to a project."
    )
    return _flag("Fork", "red" if few else "amber", reason, (parent or details)["url"])


def _own_lines(commit):
    """Count added lines, without lock files and other generated files when we can."""
    files = commit["files"]
    if files is None or len(files) >= github_client.MAX_FILES_PER_COMMIT:
        return commit["lines_added"]  # We do not have the full list of files
    return sum(file["lines_added"] for file in files if is_own_code(file["path"]))


def code_dump_flag(data):
    # Merge commits repeat lines from other commits, so they would be counted twice.
    sizes = [(_own_lines(commit), commit) for commit in data["commits"] if not commit["is_merge"]]
    total = sum(lines for lines, _ in sizes)
    if total <= DUMP_MIN_LINES:
        reason = f"Only {total} lines were added, which is too little to judge."
        return _flag("Code dump", "too_small", reason, data["details"]["url"])

    lines, biggest = max(sizes, key=lambda size: size[0])
    percent = lines * 100 // total
    if lines * 100 <= DUMP_PERCENT * total:
        reason = (
            f"The work is spread out. In {_commits_read(data)}, the biggest one"
            f" added {percent}% of the lines."
        )
        return _flag("Code dump", "green", reason, biggest["url"])

    author = "the candidate" if biggest["by_candidate"] else "someone else or an unknown account"
    reason = (
        f"One commit by {author} added {lines:,} of {total:,} lines ({percent}%), so there is"
        " little history of how the code was built. This can also happen when finished work is"
        " uploaded in one go."
    )
    return _flag("Code dump", "amber", reason, biggest["url"])


def commit_share_flag(data):
    url = data["details"]["url"] + "/commits"
    commits = [commit for commit in data["commits"] if not commit["is_merge"]]
    if not commits:
        return _flag("Commit share", "too_small", "There are no commits to look at.", url)

    total = len(commits)
    own = sum(commit["by_candidate"] for commit in commits)
    unknown = sum(
        commit["author_login"] is None and not commit["by_candidate"] for commit in commits
    )
    reason = f"The candidate made {own} of {total} commits ({own * 100 // total}%)"
    if total < data["total_commits"]:
        reason += f", looking at {_commits_read(data)} without merges"
    reason += "."
    if unknown:
        reason += f" Of the {total}, {unknown} are not linked to any GitHub account."

    # Unlinked commits may or may not be theirs, so we try both before deciding.
    if own * 100 >= MIN_COMMIT_SHARE * total:
        level = "green"
    elif (own + unknown) * 100 < MIN_COMMIT_SHARE * total:
        level = "amber"
        reason += " Most of the work was done by others, which is common in team projects."
    else:
        level = "not_completed"
        reason += " Some of those could be theirs, so we cannot tell their real share."
    return _flag("Commit share", level, reason, url)


def load_repo(target):
    """For the command line: read a sample by name, or a repo as its owner."""
    if target in SAMPLES:
        return github_client.get_sample_data(target)
    return github_client.get_repo_data(target, target.split("/")[0])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m app.authenticity OWNER/REPO (or aman, or neha)")
    try:
        repo_data = load_repo(sys.argv[1])
        flags = run_checks(repo_data, check_copied_files(repo_data))
    except AppError as error:
        raise SystemExit(error.message)
    for flag in flags:
        print(f"{flag['check']}: {flag['level'].upper()}")
        print(f"  {flag['reason']}")
        print(f"  {flag['evidence_url']}")
