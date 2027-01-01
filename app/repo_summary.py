"""Turns the raw GitHub data for one repo into the facts we show. No network calls here."""

from collections import Counter
from pathlib import PurePosixPath

COMMITS_SHOWN = 10
FILE_TYPES_SHOWN = 5
FILES_SHOWN = 20  # For each commit


def summarize(data):
    own, others, unlinked = [], 0, 0
    for commit in data["commits"]:
        if commit["by_candidate"]:
            own.append(commit)
        elif commit["author_login"] is None:
            unlinked += 1
        else:
            others += 1

    # Merge commits repeat lines from other commits, so we do not count them twice.
    own_work = [commit for commit in own if not commit["is_merge"]]
    file_types = Counter(
        PurePosixPath(file["path"]).suffix.lower() or "no extension" for file in data["files"]
    )
    details = data["details"]
    return {
        "description": details["description"],
        "language": details["language"],
        "parent": details["parent"],
        "is_empty": data["is_empty"],
        "file_count": len(data["files"]),
        "file_types": file_types.most_common(FILE_TYPES_SHOWN),
        "commits_read": len(data["commits"]),
        "own_commits": len(own),
        "other_commits": others,
        "unlinked_commits": unlinked,
        "own_lines_added": sum(commit["lines_added"] for commit in own_work),
        "recent_commits": [_shorten(commit) for commit in own_work[:COMMITS_SHOWN]],
        "own_work_count": len(own_work),
    }


def _shorten(commit):
    """Keep only what we show. This leaves out email addresses and the code itself."""
    files = commit["files"]  # None when they were not read
    return {
        "url": commit["url"],
        "message": commit["message"],
        "date": commit["authored_at"][:10],
        "lines_added": commit["lines_added"],
        "file_count": len(files or []),
        "files": files
        and [{"path": f["path"], "lines_added": f["lines_added"]} for f in files[:FILES_SHOWN]],
    }
