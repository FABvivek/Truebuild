"""The score, every status, and which lines count. Needs no network or database."""

import json

import pytest

from app.code_lines import count_meaningful_lines, count_notebook_lines
from app.scoring import is_code, is_test, score_repo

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


def score(commits, copied=NOT_COPIED, flags=(), readme=None, paths=None, notebooks=None):
    if paths is None:
        paths = {file["path"] for item in commits for file in item["files"] or []}
    data = {"commits": commits, "files": [{"path": path} for path in paths], "readme": readme, "notebooks": notebooks or {}}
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
    result = score(commits, readme=README, paths=["README.md", "app.py"])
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
    assert (result["score"], result["breakdown"]["days"]) == (0, [])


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
    "path",
    [
        "docs/conf.py", "setup.py", "app/config.py", "vite.config.js", ".eslintrc.js", "node_modules/a.js", "a.md",
        "data.json", "ci.yml", "Cargo.lock", "logo.svg", "sales.csv", "build.gradle.kts", "Package.swift", "Cargo.toml",
        "vendor/x.go", "api.pb.go", "Form1.Designer.cs", "windows/runner/main.cpp", ".ipynb_checkpoints/a.ipynb",
    ],
)
def test_docs_config_data_and_libraries_are_not_code(path):
    assert not is_code(path)


# Work over time


def test_several_small_fixes_on_one_day_add_up_to_one_active_day():
    fixes = [commit(change("a.py", code(3, f"fix{n}"))) for n in range(4)]  # 12 lines in total
    result = score(fixes)
    assert len(result["breakdown"]["days"]) == 1
    assert result["activity"] == "4 commits, 1 day with meaningful code changes"
    assert "small" not in result["reason"].lower()


def test_small_fixes_spread_too_thin_are_not_active_days():
    fixes = [commit(change("a.py", code(9, f"fix{day}")), day=day) for day in range(1, 4)]
    result = score(fixes)
    assert result["breakdown"]["days"] == []
    assert result["breakdown"]["file_points"] == 10  # But the file itself has 27 lines


def test_days_and_files_are_capped():
    result = score([commit(change(f"{day}.py"), day=day) for day in range(1, 12)])
    assert (result["breakdown"]["file_points"], result["breakdown"]["day_points"]) == (50, 25)


# Skills and quality


def test_mixed_languages_share_one_score():
    files = [change("a.py"), change("web/a.js"), change("web/b.tsx"), change("main.go"), change("package.json", ["{}"])]
    result = score([commit(*files, day=1)])
    assert result["score"] == 50  # 4 files, 1 day and a dependency file
    assert "The project scored 50 out of 100" in result["reason"]


def test_each_quality_item():
    def quality(path, readme=None):
        return score([commit(change("a.py"), change(path, ["x"]))], readme=readme)["breakdown"]["quality_points"]

    assert quality("tests/test_a.py") == 10
    assert quality("tests/conftest.py") == 0  # Only helps other tests
    assert quality("README.md", README) == 5
    assert quality("README.md", {"path": "README.md", "text": "# Demo\nMy project."}) == 0
    assert quality("pyproject.toml") == 5
    assert quality(".github/workflows/test.yml") == 5
    assert quality("package.json") == 5


def test_quality_files_by_someone_else_do_not_count():
    commits = [commit(change("a.py")), commit(change("tests/test_a.py"), by_candidate=False)]
    assert score(commits)["breakdown"]["quality_points"] == 0


RUST = ["use std::io;", "/// Doc comment", "/* note */", *[f"let x{n} = {n};" for n in range(11)]]
JAVA = ["/**", " * Doc", " */", *[f"int x{n} = {n};" for n in range(12)]]
CPP = ["#include <map>", "// note", *[f"int x{n} = {n};" for n in range(11)]]
HTML = ["<!-- note -->", *[f"<p>{n}</p>" for n in range(12)]]
CSS = ["/* note */", *[f"#id{n} {{ top: 0 }}" for n in range(12)]]


@pytest.mark.parametrize(
    "path, lines, manifest, setup",
    [
        ("src/main.rs", RUST, "Cargo.toml", "cargo run"),
        ("src/main/java/App.java", JAVA, "pom.xml", "./mvnw package"),
        ("src/main.cpp", CPP, "CMakeLists.txt", "make all"),
        ("main.go", code(12), "go.mod", "$ go run ."),
        ("Program.cs", code(12), "App.csproj", "dotnet run"),
        ("lib/main.dart", code(12), "pubspec.yaml", "flutter run"),
        ("app/User.php", code(12), "composer.json", "composer install"),
        ("app/user.rb", code(12), "Gemfile", "bundle install"),
        ("App.kt", code(12), "build.gradle", "./gradlew run"),
        ("main.c", code(12), "Makefile", "make"),
    ],
)
def test_common_languages_get_the_same_points(path, lines, manifest, setup):
    readme = {"path": "README.md", "text": f"# Demo\n```\n{setup}\n```"}
    files = [change(path, lines), change(manifest, ["x"]), change("README.md", ["x"])]
    points = score([commit(*files)], readme=readme)["breakdown"]
    assert points["own_files"] == [{"path": path, "lines": 12}]
    assert list(points["quality_found"]) == ["README with setup steps", "dependency file"]
    assert points["score"] == 25


def test_setup_words_in_normal_sentences_do_not_count():
    readme = {"path": "README.md", "text": "We make sure that you go get coffee.\nMake it better."}
    result = score([commit(change("a.go"), change("README.md", ["x"]))], readme=readme)
    assert "README with setup steps" in result["breakdown"]["quality_missing"]


def test_html_and_css_count_as_code():
    result = score([commit(change("index.html", HTML), change("style.css", CSS))])
    assert [file["lines"] for file in result["breakdown"]["own_files"]] == [12, 12]
    assert result["score"] == 25


@pytest.mark.parametrize(
    "path, expected",
    [
        ("src/test/java/UserCheck.java", True), ("UserServiceTest.java", True), ("Api/UserTests.cs", True),
        ("user_test.go", True), ("spec/user_spec.rb", True), ("widget_test.dart", True), ("AppSpec.scala", True),
        ("Latest.java", False), ("contest.py", False), ("tests/page.html", False), ("tests/data.json", False),
    ],
)
def test_finds_tests_in_common_languages(path, expected):
    assert is_test(path) is expected


@pytest.mark.parametrize("attribute, points", [("#[test]", 10), ("    #[tokio::test]", 10), ("#[testing]", 0), ("// #[test]", 0)])
def test_finds_tests_inside_rust_files(attribute, points):
    lines = [*code(12), attribute, "fn works() {}"]
    assert score([commit(change("src/lib.rs", lines))])["breakdown"]["quality_points"] == points


# Notebooks


def test_notebook_uses_its_code_now_and_the_days_of_its_commits():
    commits = [commit(change("study.ipynb", ["a very long output"] * 500), day=day) for day in (1, 2, 3)]
    result = score(commits, notebooks={"study.ipynb": 30})
    assert result["breakdown"]["own_files"] == [{"path": "study.ipynb", "lines": 30}]
    assert (result["score"], len(result["breakdown"]["days"])) == (25, 3)


def test_small_copied_or_unreadable_notebooks_earn_nothing():
    work = [commit(change("study.ipynb"))]
    assert score(work, notebooks={"study.ipynb": 9})["score"] == 0
    copied = {"matches": [{"path": "study.ipynb", "source_path": "x.ipynb", "sha": "1"}]}
    assert score(work, notebooks={"study.ipynb": 30}, copied=copied)["score"] == 0
    unread = score(work, notebooks={"study.ipynb": None})
    assert unread["score"] == 0
    assert "We could not read 1 notebook, so the real score may be higher." in unread["notes"]


def test_only_code_cells_are_counted():
    cells = [
        {"cell_type": "markdown", "source": ["# Title\n", "text"]},
        {"cell_type": "code", "source": ["# note\n", "a = 1\n", "\n", "b = 2"], "outputs": [{"text": ["1\n"] * 99}]},
        {"cell_type": "code", "source": '"""doc"""\nc = 3', "outputs": []},
    ]
    assert count_notebook_lines(json.dumps({"cells": cells, "metadata": {"x": ["y"] * 50}})) == 3


# Repos without code


def test_readme_only_repo_has_no_score():
    result = score([commit(change("README.md", ["Hi"] * 30)), commit(change("notes.txt"))], readme=README)
    assert (result["score"], result["breakdown"], result["status"]) == (None, None, "No code to score")
    assert "no code files" in result["reason"]


def test_copied_work_comes_before_no_code():
    result = score([commit(change("README.md"))], flags=[flag("red")])
    assert (result["score"], result["status"]) == (None, "Flagged: copied or suspicious work")


def test_unknown_extension_is_not_code():
    assert score([commit(change("main.xyz"))])["status"] == "No code to score"


def test_code_by_someone_else_is_said_clearly():
    result = score([commit(change("main.go"), by_candidate=False), commit(change("README.md"))])
    assert (result["score"], result["status"]) == (0, "Flagged: too little evidence")
    assert "has code, but we found none by the candidate" in result["reason"]


def test_unread_work_is_mentioned():
    unread = commit() | {"files": None}
    large = change("big.py") | {"patch": None}
    notes = " ".join(score([unread, commit(large)], paths=["big.py"])["notes"])
    assert "did not read the code of 1 commit" in notes
    assert "too large for GitHub to show" in notes


# Counting lines


@pytest.mark.parametrize(
    "path, lines, count",
    [
        ("a.py", ["a = 1", "", "   ", "# note", "b = 2  # kept"], 2),
        ("a.py", ['"""One line."""', "a = 1"], 1),
        ("a.py", ["def f():", '    """Start', "    more", '    """', "    return 1"], 2),
        ("a.py", ['SQL = """', "SELECT 1", '"""', "a = 1"], 4),
        ("a.js", ["let a = 1;", "// note", "/* one", " * two", " */", "let b = 2;"], 2),
        ("a.jsx", ["/* short */", "{/* jsx */}", "<p>Hi</p>"], 1),
        ("a.ts", ["x.replace(/.*/, '')", "const glob = 'src/**/*.ts'", "const b = 1"], 3),
        ("a.c", ["*count += 1;"], 1),
        ("a.c", ["* only a comment", "* still one"], 0),
        ("a.c", ["/* a */ int x;", "int y; /* start", "inside", "*/ int z;"], 3),
        ("a.java", ["end of a comment", "*/", "int a;"], 1),
        ("a.php", ["#[Route]", "# note", "// note", "$a = 1;"], 2),
        ("a.css", ["#menu {", "/* note */", "}"], 2),
        ("a.html", ["<!-- one", "two -->", "<p>Hi</p>"], 1),
        ("a.sql", ["-- note", "SELECT 1;"], 1),
        ("a.lua", ["--[[ one", "two", "]]", "-- note", "a = 1"], 1),
        ("a.hs", ["{- note -}", "-- note", "main = x"], 1),
        ("a.m", ["% note", "x = 1;"], 1),
        ("a.sh", ["#!/bin/sh", "echo hi"], 1),
        ("a.xyz", ["# a", "", "// b"], 2),  # Unknown comments, so only blank lines are left out
    ],
)
def test_comments_and_blank_lines_do_not_count(path, lines, count):
    assert count_meaningful_lines(patch_adding(lines), path) == count


def test_rewritten_line_counts_once_and_moved_line_does_not_count():
    assert count_meaningful_lines("@@ -1 +1 @@\n-a = 1\n+a = 2", "a.py") == 1
    assert count_meaningful_lines("@@ -1,2 +1,2 @@\n-a = 1\n b = 2\n+a = 1", "a.py") == 0


def test_text_split_over_more_lines_does_not_count():
    assert count_meaningful_lines("@@ -1 +1,3 @@\n-f(a, b)\n+f(\n+    a,\n+    b)", "a.py") == 0


def test_change_that_starts_inside_a_docstring():
    patch = '@@ -5,3 +5,5 @@\n more words\n+even more words\n """\n+a = 1\n b = 2'
    assert count_meaningful_lines(patch, "a.py") == 1
