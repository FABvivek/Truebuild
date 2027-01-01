"""Looks for older repos that contain the same files as the candidate's repo.

Git gives every file a "blob SHA" based only on its contents, so two identical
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


def is_comparable(file):
    """Leave out files that are the same in many projects, or that nobody wrote by hand."""
    path = PurePosixPath(file["path"].lower())
    folders = set(path.parts[:-1])
    return not (
        file["size"] == 0
        or path.name.startswith(LICENCE_NAMES)
        or path.name in LOCK_NAMES
        or path.name.endswith(".lock")
        or folders & GENERATED_FOLDERS
        or path.name.endswith(GENERATED_ENDINGS)
        or folders & LIBRARY_FOLDERS
        or LIBRARY_FILES.fullmatch(path.name)
    )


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
    cache_key = f"copies:v1:{details['full_name'].lower()}:{details['pushed_at']}"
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


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m app.authenticity OWNER/REPO (or aman, or neha)")
    target = sys.argv[1]
    try:
        if target in SAMPLES:
            repo_data = github_client.get_sample_data(target)
        else:
            repo_data = github_client.get_repo_data(target, target.split("/")[0])
        check = check_copied_files(repo_data)
    except AppError as error:
        raise SystemExit(error.message)
    print(f"Level:           {check['level']}")
    print(f"Matching files:  {len(check['matches'])} of {check['files_compared']} ({check['percent']}%)")
    print(f"Possible source: {check['source']['full_name'] if check['source'] else 'none found'}")
    print(f"Repos compared:  {', '.join(check['repos_compared']) or 'none'}")
    print(f"Problems:        {check['problems'] or 'none'}")
    for pair in check["matches"][:5]:
        print(f"  {pair['path']}  =  {pair['source_path']}")
