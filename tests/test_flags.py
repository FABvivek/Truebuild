"""The fork, code dump and commit share flags, and the reasons shown. Needs no network."""

import pytest

from app import authenticity
from app.authenticity import code_dump_flag, commit_share_flag, copied_files_flag, fork_flag, run_checks

REPO_URL = "https://github.com/candidate/demo"
PARENT = {"full_name": "upstream/demo", "url": "https://github.com/upstream/demo", "created_at": "2020-01-01T00:00:00Z"}


def make_commit(lines=10, by="candidate", merge=False, files=None, number=0):
    """by is "candidate", "other" or None for a commit not linked to any account."""
    return {
        "url": f"{REPO_URL}/commit/{number}",
        "author_login": by,
        "by_candidate": by == "candidate",
        "lines_added": lines,
        "is_merge": merge,
        "files": files,
    }


def make_data(commits, is_fork=False, parent=None, total=None):
    return {
        "details": {"full_name": "candidate/demo", "url": REPO_URL, "is_fork": is_fork, "parent": parent},
        "commits": commits,
        "total_commits": total or len(commits),
        "files": [],
    }


def commits_by(own=0, others=0, unknown=0):
    return (
        [make_commit() for _ in range(own)]
        + [make_commit(by="other") for _ in range(others)]
        + [make_commit(by=None) for _ in range(unknown)]
    )


# Fork


@pytest.mark.parametrize("own, level", [(0, "red"), (2, "red"), (3, "amber"), (40, "amber")])
def test_fork_level_depends_on_own_commits(own, level):
    flag = fork_flag(make_data(commits_by(own=own, others=50), is_fork=True, parent=PARENT))
    assert flag["level"] == level
    assert "upstream/demo" in flag["reason"]
    assert f"{own or 'no'} commits" in flag["reason"]
    assert flag["evidence_url"] == PARENT["url"]


def test_merges_do_not_count_as_own_work_in_a_fork():
    commits = [make_commit(merge=True) for _ in range(5)] + commits_by(own=1)
    flag = fork_flag(make_data(commits, is_fork=True, parent=PARENT))
    assert flag["level"] == "red"
    assert "only 1 commit in" in flag["reason"]


def test_fork_with_a_deleted_parent_links_to_the_repo():
    flag = fork_flag(make_data(commits_by(own=5), is_fork=True))
    assert (flag["level"], flag["evidence_url"]) == ("amber", REPO_URL)


def test_not_a_fork():
    assert fork_flag(make_data(commits_by(own=1)))["level"] == "green"


# Code dump


@pytest.mark.parametrize(
    "sizes, level",
    [
        ([810, 190], "amber"),  # 81%
        ([800, 200], "green"),  # Exactly 80% is not over 80%
        ([201], "amber"),
        ([200], "too_small"),  # Exactly 200 lines is not over 200
        ([], "too_small"),
    ],
)
def test_code_dump_limits(sizes, level):
    commits = [make_commit(lines, number=n) for n, lines in enumerate(sizes)]
    assert code_dump_flag(make_data(commits))["level"] == level


def test_code_dump_links_to_the_big_commit_and_says_who_made_it():
    flag = code_dump_flag(make_data([make_commit(50, number=1), make_commit(9000, number=2)]))
    assert flag["evidence_url"].endswith("/commit/2")
    assert "by the candidate added 9,000 of 9,050 lines (99%)" in flag["reason"]

    flag = code_dump_flag(make_data([make_commit(9000, by="other")]))
    assert "someone else" in flag["reason"]


def test_big_lock_file_is_not_a_code_dump():
    setup = make_commit(5010, files=[
        {"path": "package-lock.json", "lines_added": 5000},
        {"path": "src/app.js", "lines_added": 10},
    ])
    assert code_dump_flag(make_data([setup, make_commit(150), make_commit(150)]))["level"] == "green"


def test_merges_do_not_count_in_a_code_dump():
    commits = [make_commit(9000, merge=True), make_commit(150), make_commit(150)]
    assert code_dump_flag(make_data(commits))["level"] == "green"


def test_cut_short_file_list_uses_the_commits_own_total():
    files = [{"path": f"{n}.py", "lines_added": 1} for n in range(300)]
    flag = code_dump_flag(make_data([make_commit(9000, files=files), make_commit(500)]))
    assert "9,000 of 9,500" in flag["reason"]


# Commit share


@pytest.mark.parametrize(
    "own, others, unknown, level",
    [
        (29, 71, 0, "amber"),
        (30, 70, 0, "green"),
        (0, 10, 0, "amber"),
        (1, 0, 0, "green"),
        (30, 0, 70, "green"),  # Already enough without the unlinked ones
        (10, 80, 10, "amber"),  # Too few even if every unlinked commit is theirs
        (10, 40, 50, "not_completed"),  # The unlinked ones decide it
        (0, 0, 5, "not_completed"),
        (0, 0, 0, "too_small"),
    ],
)
def test_commit_share(own, others, unknown, level):
    flag = commit_share_flag(make_data(commits_by(own, others, unknown)))
    assert flag["level"] == level
    assert flag["evidence_url"] == f"{REPO_URL}/commits"


def test_commit_share_counts_unlinked_commits_once():
    flag = commit_share_flag(make_data(commits_by(own=10, others=40, unknown=50)))
    assert "10 of 100 commits (10%)" in flag["reason"]
    assert "Of the 100, 50 are not linked" in flag["reason"]


def test_commit_share_says_when_only_some_commits_were_read():
    flag = commit_share_flag(make_data(commits_by(own=200), total=900))
    assert "the newest 200 of 900 commits" in flag["reason"]


# Copied files, and all flags together


def copied(level, source=None, **changes):
    result = {
        "level": level, "percent": 60, "files_compared": 10, "matches": [{}] * 6,
        "source": source, "repos_compared": ["upstream/demo"], "problems": [],
    }
    return copied_files_flag(result | changes, make_data([]))


def test_copied_files_reasons():
    flag = copied("red", PARENT | {"is_fork_parent": False})
    assert "6 of 10 files (60%) are identical" in flag["reason"]
    assert "shared template" in flag["reason"]
    assert flag["evidence_url"] == PARENT["url"]

    assert "matching files are expected" in copied("red", PARENT | {"is_fork_parent": True})["reason"]
    assert "no files match" in copied("green")["reason"]
    assert "GitHub is down." in copied("not_completed", problems=["GitHub is down."])["reason"]
    assert "did not judge" in copied("too_small")["reason"]


def test_every_flag_has_a_level_reason_and_link(monkeypatch):
    result = {
        "level": "green", "percent": 0, "files_compared": 10, "matches": [],
        "source": None, "repos_compared": [], "problems": [],
    }
    monkeypatch.setattr(authenticity, "check_copied_files", lambda data: result)
    flags = run_checks(make_data(commits_by(own=3), is_fork=True, parent=PARENT))
    assert [flag["check"] for flag in flags] == ["Copied files", "Fork", "Code dump", "Commit share"]
    for flag in flags:
        assert flag["level"] in {"red", "amber", "green", "not_completed", "too_small"}
        assert flag["reason"].endswith(".")
        assert flag["evidence_url"].startswith("https://github.com/")
