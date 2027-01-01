"""Turns the raw GitHub data for one repo into the facts we show. No network calls here."""

from collections import Counter
from pathlib import PurePosixPath

COMMITS_SHOWN = 10
FILE_TYPES_SHOWN = 5


def summarize(data, candidate_login):
    login = candidate_login.lower()
    own, others, unlinked = [], 0, 0
    for commit in data["commits"]:
        if commit["author_login"] is None:
            unlinked += 1
        elif commit["author_login"].lower() == login:
            own.append(commit)
        else:
            others += 1

    # Merge commits repeat lines from other commits, so we do not count them twice.
    own_work = [commit for commit in own if not commit["is_merge"]]
    file_types = Counter(
        PurePosixPath(file["path"]).suffix.lower() or "no extension" for file in data["files"]
    )
    return {
        "details": data["details"],
        "is_empty": data["is_empty"],
        "warnings": data["warnings"],
        "file_count": len(data["files"]),
        "file_types": file_types.most_common(FILE_TYPES_SHOWN),
        "commits_read": len(data["commits"]),
        "own_commits": len(own),
        "other_commits": others,
        "unlinked_commits": unlinked,
        "own_lines_added": sum(commit["lines_added"] for commit in own_work),
        "recent_commits": own_work[:COMMITS_SHOWN],
        "own_work_count": len(own_work),
    }
