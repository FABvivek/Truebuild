"""The score, every status, and which lines count. Needs no network or database."""

import pytest

from app.code_lines import count_meaningful_lines
from app.scoring import score_repo, skill_of

README = {"path": "README.md", "text": "# Demo\n## Setup\npip install -r requirements.txt"}
NOT_COPIED = {"matches": []}


def patch_adding(lines):
    return "@@ -0,0 +1 @@\n" + "\n".join(f"+{line}" for line in lines)


def code(count, name="x"):
    return [f"{name}_{number} = {number}" for number in range(count)]


def change(path, lines=None, patch=None, status="modified", sha=None):
    patch = patch or patch_adding(code(12, path) if lines is None else lines)
    return {"path": path, "sha": sha or f"sha-{path}", "status": status, "lines_added": 12, "patch": patch}


def commit(*files, day=1, by_candidate=True, merge=False):
    return {
        "by_candidate": by_candidate,
        "is_merge": merge,
        "url": f"https://github.com/me/demo/commit/{day}",
        "message": f"Work on day {day}",
        "authored_at": f"2026-12-{day:02}T10:00:00Z",
        "files": list(files),
    }


def score(commits, copied=NOT_COPIED, flags=(), readme=None, paths=None):
    if paths is None:
        paths = {file["path"] for item in commits for file in item["files"] or []}
    data = {"commits": commits, "files": [{"path": path} for path in paths], "readme": readme}
    return score_repo(data, copied, list(flags))


def flag(level, check="Code dump"):
    return {"check": check, "level": level, "reason": f"Why it is {level}.", "evidence_url": "https://github.com/"}


def strong_repo():
    """5 files over 5 days, plus every quality item: 100 points."""
    commits = [commit(change(f"app/part{day}.py"), day=day) for day in range(1, 5)]
    extras = [change(path, ["x"]) for path in ("README.md", "requirements.txt", ".github/workflows/ci.yml")]
    return commits + [commit(change("tests/test_app.py"), *extras, day=5)]


# Statuses


def test_strong_evidence():
    result = score(strong_repo(), readme=README)
    assert (result["score"], result["status"]) == (100, "Strong evidence")
    assert "50 for 5 own files, 25 for 5 active days and 25 for quality" in result["reason"]


def test_needs_attention():
    result = score([commit(change(f"{name}.py"), day=1) for name in "abc"])
    assert (result["score"], result["status"]) == (35, "Needs attention")  # 30 + 5
    assert "Not found: tests, README with setup steps, dependency file, CI." in result["reason"]


def test_too_little_evidence():
    result = score([commit(change("a.py"))])
    assert (result["score"], result["status"]) == (15, "Flagged: too little evidence")
    assert "not that the person lacks the skill" in result["reason"]


@pytest.mark.parametrize("levels", [["red"], ["amber", "amber"], ["red", "green"]])
def test_flagged_whatever_the_score(levels):
    result = score(strong_repo(), flags=[flag(level) for level in levels], readme=README)
    assert result["score"] == 100
    assert result["status"] == "Flagged: copied or suspicious work"
    assert f"Why it is {levels[0]}." in result["reason"]


def test_one_amber_flag_is_mentioned_but_does_not_decide():
    result = score(strong_repo(), flags=[flag("amber"), flag("green")], readme=README)
    assert result["status"] == "Strong evidence"
    assert "Why it is amber." in result["reason"]


def test_unfinished_check_is_mentioned():
    result = score(strong_repo(), flags=[flag("not_completed", "Copied files")], readme=README)
    assert "Not completed: Copied files" in result["reason"]


@pytest.mark.parametrize(
    "files, days, status",
    [
        (5, 3, "Strong evidence"),  # 50 + 15 = 65
        (5, 2, "Needs attention"),  # 50 + 10 = 60
        (3, 1, "Needs attention"),  # 30 + 5 = 35
        (2, 2, "Flagged: too little evidence"),  # 20 + 10 = 30
    ],
)
def test_status_limits(files, days, status):
    commits = [commit(change(f"{n}.py"), day=min(n, days - 1) + 1) for n in range(files)]
    assert score(commits)["status"] == status


# Work that should not earn points


def test_daily_readme_edits_earn_nothing():
    commits = [commit(change("README.md", ["A new sentence."] * 20), day=day) for day in range(1, 29)]
    result = score(commits, readme=README)
    assert (result["score"], result["status"]) == (0, "Flagged: too little evidence")
    assert result["activity"] == "28 commits, 0 days with meaningful code changes"


def test_daily_readme_edits_add_nothing_to_real_work():
    work = [commit(change("a.py"), day=1)]
    edits = [commit(change("README.md", ["Hi."] * 20), day=day) for day in range(2, 20)]
    assert score(work + edits)["score"] == score(work)["score"]


def test_whitespace_only_edits_earn_nothing():
    old, new = code(20), [f"    {line}  " for line in code(20)]
    patch = "@@ -1,20 +1,20 @@\n" + "\n".join([f"-{x}" for x in old] + [f"+{x}" for x in new])
    result = score([commit(change("a.py", patch=patch), day=day) for day in range(1, 6)])
    assert (result["score"], result["skills"][0]["active_days"]) == (0, 0)


def test_copied_files_earn_nothing():
    copied = {"matches": [
        {"path": "a.py", "source_path": "a.py", "sha": "copied-a"},
        {"path": "new_name.py", "source_path": "b.py", "sha": "copied-b"},
    ]}
    files = [change("a.py"), change("old_name.py", sha="copied-b"), change("tests/test_own.py", ["x"])]
    result = score([commit(*files)], copied=copied)
    assert result["score"] == 0
    assert "2 files matching an older repository earned no points." in result["notes"]


def test_other_peoples_commits_merges_and_deleted_files_earn_nothing():
    commits = [
        commit(change("a.py"), by_candidate=False),
        commit(change("b.py"), merge=True),
        commit(change("c.py", status="removed")),
    ]
    assert score(commits)["score"] == 0


@pytest.mark.parametrize(
    "path", ["docs/conf.py", "setup.py", "app/config.py", "vite.config.js", ".eslintrc.js", "node_modules/a.js", "a.md"]
)
def test_docs_config_and_libraries_are_not_a_skill(path):
    assert skill_of(path) is None


# Work over time


def test_several_small_fixes_on_one_day_add_up_to_one_active_day():
    fixes = [commit(change("a.py", code(3, f"fix{n}"))) for n in range(4)]  # 12 lines in total
    result = score(fixes)
    assert result["skills"][0]["active_days"] == 1
    assert result["activity"] == "4 commits, 1 day with meaningful code changes"
    assert "small" not in result["reason"].lower()


def test_small_fixes_spread_too_thin_are_not_active_days():
    fixes = [commit(change("a.py", code(9, f"fix{day}")), day=day) for day in range(1, 4)]
    result = score(fixes)
    assert result["skills"][0]["active_days"] == 0
    assert result["skills"][0]["file_points"] == 10  # But the file itself has 27 lines


def test_days_and_files_are_capped():
    result = score([commit(change(f"{day}.py"), day=day) for day in range(1, 12)])
    assert (result["skills"][0]["file_points"], result["skills"][0]["day_points"]) == (50, 25)


# Skills and quality


def test_skills_are_scored_separately_and_the_best_is_the_main_score():
    files = [change("a.py"), change("web/a.js"), change("web/b.tsx"), change("package.json", ["{}"])]
    result = score([commit(*files)])
    assert {skill["skill"]: skill["score"] for skill in result["skills"]} == {"JavaScript": 30, "Python": 15}
    assert (result["main_skill"], result["score"]) == ("JavaScript", 30)


def test_each_quality_item():
    def quality(path, readme=None):
        return score([commit(change("a.py"), change(path, ["x"]))], readme=readme)["skills"][0]["quality_points"]

    assert quality("tests/test_a.py") == 10
    assert quality("tests/conftest.py") == 0  # Only helps other tests
    assert quality("README.md", README) == 5
    assert quality("README.md", {"path": "README.md", "text": "# Demo\nMy project."}) == 0
    assert quality("pyproject.toml") == 5
    assert quality(".github/workflows/test.yml") == 5
    assert quality("package.json") == 0  # That is for JavaScript


def test_quality_files_by_someone_else_do_not_count():
    commits = [commit(change("a.py")), commit(change("tests/test_a.py"), by_candidate=False)]
    assert score(commits)["skills"][0]["quality_points"] == 0


def test_repo_without_python_or_javascript():
    result = score([commit(change("main.go"))])
    assert (result["score"], result["main_skill"]) == (0, None)
    assert "no Python or JavaScript" in result["reason"]


def test_unread_work_is_mentioned():
    unread = commit() | {"files": None}
    large = change("big.py") | {"patch": None}
    notes = " ".join(score([unread, commit(large)], paths=["big.py"])["notes"])
    assert "did not read the code of 1 commit" in notes
    assert "too large for GitHub to show" in notes


# Counting lines


@pytest.mark.parametrize(
    "language, lines, count",
    [
        ("Python", ["a = 1", "", "   ", "# note", "b = 2  # kept"], 2),
        ("Python", ['"""One line."""', "a = 1"], 1),
        ("Python", ["def f():", '    """Start', "    more", '    """', "    return 1"], 2),
        ("Python", ['SQL = """', "SELECT 1", '"""', "a = 1"], 4),
        ("JavaScript", ["let a = 1;", "// note", "/* one", " * two", " */", "let b = 2;"], 2),
        ("JavaScript", ["/* short */", "{/* jsx */}", "<p>Hi</p>"], 1),
    ],
)
def test_comments_docstrings_and_blank_lines_do_not_count(language, lines, count):
    assert count_meaningful_lines(patch_adding(lines), language) == count


def test_rewritten_line_counts_once_and_moved_line_does_not_count():
    assert count_meaningful_lines("@@ -1 +1 @@\n-a = 1\n+a = 2", "Python") == 1
    assert count_meaningful_lines("@@ -1,2 +1,2 @@\n-a = 1\n b = 2\n+a = 1", "Python") == 0


def test_text_split_over_more_lines_does_not_count():
    assert count_meaningful_lines("@@ -1 +1,3 @@\n-f(a, b)\n+f(\n+    a,\n+    b)", "Python") == 0


def test_change_that_starts_inside_a_docstring():
    patch = '@@ -5,3 +5,5 @@\n more words\n+even more words\n """\n+a = 1\n b = 2'
    assert count_meaningful_lines(patch, "Python") == 1
