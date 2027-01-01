"""Finding possible originals and comparing files. Needs no network or database."""

import pytest

from app import authenticity, github_client
from app.authenticity import check_copied_files, is_comparable, level_for, match_files
from app.errors import AppError


def make_files(*shas, folder="src"):
    return [{"path": f"{folder}/{sha}.py", "sha": sha, "size": 10} for sha in shas]


def make_repo(name, created="2020-01-01T00:00:00Z", stars=0):
    return {"full_name": name, "url": f"https://github.com/{name}", "created_at": created, "stars": stars, "updated": "2024-01-01"}


def make_data(files, parent=None):
    return {
        "details": {
            "full_name": "candidate/demo",
            "created_at": "2026-01-01T00:00:00Z",
            "pushed_at": "2026-01-02T00:00:00Z",
            "parent": parent,
        },
        "files": files,
    }


class FakeGitHub:
    def __init__(self):
        self.found = []  # What the search returns
        self.files = {}  # Repo name -> files, or an error
        self.cut_short = False
        self.read = []

    def search(self, name, created_before):
        if isinstance(self.found, AppError):
            raise self.found
        return list(self.found)

    def get_files(self, full_name):
        self.read.append(full_name)
        files = self.files.get(full_name, [])
        if isinstance(files, AppError):
            raise files
        return files, self.cut_short


@pytest.fixture
def github(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(github_client, "search_older_repos", fake.search)
    monkeypatch.setattr(github_client, "get_newest_files", fake.get_files)
    return fake


TEN = [str(number) for number in range(10)]


@pytest.mark.parametrize(
    "path",
    [
        "LICENSE", "docs/licence.md", "COPYING", "package-lock.json", "web/yarn.lock", "poetry.lock",
        "go.sum", "dist/app.js", "static/app.min.js", "api/user_pb2.py", "node_modules/a/index.js",
        "vendor/lib.go", "static/jquery-3.7.1.js", "css/bootstrap.css",
    ],
)
def test_shared_files_are_ignored(path):
    assert not is_comparable({"path": path, "sha": "a", "size": 10})


@pytest.mark.parametrize(
    "path", ["app/main.py", "README.md", "src/builder.js", "app/licensing.py", "src/react_helpers.js", "d3_chart.js"]
)
def test_own_files_are_compared(path):
    assert is_comparable({"path": path, "sha": "a", "size": 10})


def test_empty_files_are_ignored():
    assert not is_comparable({"path": "app/__init__.py", "sha": "a", "size": 0})


@pytest.mark.parametrize(
    "percent, level", [(0, "green"), (19, "green"), (20, "amber"), (49, "amber"), (50, "red"), (100, "red")]
)
def test_levels(percent, level):
    assert level_for(percent) == level


def test_renamed_files_still_match():
    ours = [{"path": "new/name.py", "sha": "same", "size": 1}, {"path": "b.py", "sha": "two", "size": 1}]
    source = [
        {"path": "old.py", "sha": "same", "size": 1},
        {"path": "a.py", "sha": "two", "size": 1},
        {"path": "b.py", "sha": "two", "size": 1},
    ]
    assert match_files(ours, source) == [
        {"path": "new/name.py", "source_path": "old.py", "sha": "same"},
        {"path": "b.py", "source_path": "b.py", "sha": "two"},
    ]


@pytest.mark.parametrize("matching, level", [(1, "green"), (2, "amber"), (4, "amber"), (5, "red")])
def test_returns_percent_pairs_and_source(github, matching, level):
    github.found = [make_repo("someone/demo")]
    github.files["someone/demo"] = make_files(*TEN[:matching], folder="lib")
    result = check_copied_files(make_data(make_files(*TEN)))
    assert result["level"] == level
    assert result["percent"] == matching * 10
    assert result["source"]["full_name"] == "someone/demo"
    assert len(result["matches"]) == matching
    assert result["matches"][0] == {"path": "src/0.py", "source_path": "lib/0.py", "sha": "0"}


def test_percent_is_rounded_down_to_agree_with_the_level(github):
    shas = [str(number) for number in range(201)]
    github.found = [make_repo("someone/demo")]
    github.files["someone/demo"] = make_files(*shas[:100])  # 49.75%
    result = check_copied_files(make_data(make_files(*shas)))
    assert (result["percent"], result["level"]) == (49, "amber")


def test_ignored_files_do_not_count(github):
    licence = {"path": "LICENSE", "sha": "mit", "size": 10}
    github.found = [make_repo("someone/demo")]
    github.files["someone/demo"] = [licence]
    result = check_copied_files(make_data(make_files(*TEN) + [licence]))
    assert result["files_compared"] == 10
    assert (result["percent"], result["matches"], result["source"]) == (0, [], None)


def test_fork_parent_is_compared_even_with_another_name(github):
    parent = make_repo("upstream/original-name")
    github.files["upstream/original-name"] = make_files(*TEN)
    result = check_copied_files(make_data(make_files(*TEN), parent))
    assert result["source"]["full_name"] == "upstream/original-name"
    assert result["source"]["is_fork_parent"] is True


def test_newer_repos_and_own_repos_are_not_compared(github):
    github.found = [
        make_repo("someone/demo", created="2026-01-01T00:00:00Z"),  # Same time
        make_repo("someone/demo2", created="2026-05-01T00:00:00Z"),  # Newer
        make_repo("Candidate/demo-old"),  # Their own
    ]
    result = check_copied_files(make_data(make_files(*TEN)))
    assert github.read == []
    assert result["level"] == "green"


def test_best_match_wins_and_oldest_wins_a_tie(github):
    github.found = [
        make_repo("popular/demo", created="2022-01-01T00:00:00Z", stars=900),
        make_repo("oldest/demo", created="2019-01-01T00:00:00Z"),
        make_repo("partial/demo", created="2018-01-01T00:00:00Z"),
    ]
    github.files = {
        "popular/demo": make_files(*TEN),
        "oldest/demo": make_files(*TEN),
        "partial/demo": make_files(*TEN[:3]),
    }
    assert check_copied_files(make_data(make_files(*TEN)))["source"]["full_name"] == "oldest/demo"


def test_only_a_few_repos_are_compared_same_name_first(github):
    github.found = [make_repo(f"user{n}/demo-{n}", stars=100) for n in range(9)] + [make_repo("someone/demo")]
    check_copied_files(make_data(make_files(*TEN)))
    assert len(github.read) == authenticity.MAX_SOURCES
    assert "someone/demo" in github.read


def test_small_repo_is_not_judged(github):
    result = check_copied_files(make_data(make_files("a", "b")))
    assert (result["level"], result["percent"]) == ("too_small", None)
    assert github.read == []


def test_failed_search_never_looks_like_a_pass(github):
    github.found = AppError("GitHub's request limit was reached.", 503)
    result = check_copied_files(make_data(make_files(*TEN)))
    assert result["level"] == "not_completed"
    assert "request limit" in result["problems"][0]


def test_unreadable_source_never_looks_like_a_pass_but_keeps_other_matches(github):
    github.found = [make_repo("broken/demo"), make_repo("someone/demo")]
    github.files["broken/demo"] = AppError("GitHub returned an error (500).", 502)
    assert check_copied_files(make_data(make_files(*TEN)))["level"] == "not_completed"

    github.files["someone/demo"] = make_files(*TEN)
    result = check_copied_files(make_data(make_files(*TEN)))
    assert result["level"] == "red"
    assert result["repos_compared"] == ["someone/demo"]


def test_cut_short_file_list_never_looks_like_a_pass(github):
    github.found = [make_repo("huge/demo")]
    github.cut_short = True
    assert check_copied_files(make_data(make_files(*TEN)))["level"] == "not_completed"


def test_only_complete_results_are_cached(github, monkeypatch):
    saved = {}
    monkeypatch.setattr(authenticity.cache, "get", saved.get)
    monkeypatch.setattr(authenticity.cache, "save", saved.__setitem__)
    github.found = AppError("Down.", 502)
    check_copied_files(make_data(make_files(*TEN)))
    assert saved == {}

    github.found = [make_repo("someone/demo")]
    first = check_copied_files(make_data(make_files(*TEN)))
    assert check_copied_files(make_data(make_files(*TEN))) == first
    assert github.read == ["someone/demo"]  # The second result came from the cache
