"""The tech stack list: exact matches, links, copied files, and no effect on the score."""

import time

import pytest
from fastapi.testclient import TestClient

from app import cache, github_client, reports, sessions
from app.errors import AppError
from app.main import app
from app.tech_stack import GROUPS, LOOKUP, MAX_FILES, choose_files, find_in_file, find_tech_stack
from tests.test_reports import COPIES, NO_COPIES, URL, make_data


@pytest.fixture
def texts(monkeypatch):
    """Path -> text, used in place of reading files from GitHub."""
    texts = {}

    def get_text(full_name, sha):
        if isinstance(texts[sha], Exception):
            raise texts[sha]
        return texts[sha]

    monkeypatch.setattr(github_client, "get_file_text", get_text)
    return texts


def with_files(texts, **changes):
    """Repo data that also has these files. Each path is used as its SHA too."""
    data = make_data() | changes
    data["files"] = data["files"] + [{"path": path, "sha": path, "size": 50} for path in texts]
    return data


def copied_from(*paths):
    return COPIES | {"matches": [{"path": p, "source_path": p, "sha": p} for p in paths]}


def names(path, text):
    return {name for _, name in find_in_file(path, text)}


def items(stack):
    return {item["name"]: item for group in stack["groups"] for item in group["items"]}


# Reading each kind of file


@pytest.mark.parametrize(
    "path, text, expected",
    [
        ("requirements.txt", "FastAPI==1.0\npsycopg[binary]>=3\n# django\n-r flask\nscikit_learn ; python_version>'3'", {"FastAPI", "PostgreSQL", "scikit-learn"}),
        ("requirements-dev.txt", "pytest~=9.0  # tests", {"pytest"}),
        ("pyproject.toml", '[project]\ndependencies = ["flask>=3"]\n[project.optional-dependencies]\ndb = ["redis"]\n[dependency-groups]\ndev = ["pytest", {include-group = "x"}]', {"Flask", "Redis", "pytest"}),
        ("pyproject.toml", '[tool.poetry.dependencies]\npython = "^3.11"\ndjango = "*"\n[tool.poetry.group.dev.dependencies]\nruff = "*"', {"Django", "Ruff"}),
        ("package.json", '{"name": "vue", "dependencies": {"react": "1", "@angular/core": "1"}, "devDependencies": {"vite": "1"}}', {"React", "Angular", "Vite"}),
        ("pom.xml", "<project><parent><groupId>org.springframework.boot</groupId></parent><!-- <dependency><groupId>junit</groupId></dependency> --><dependency><groupId>org.postgresql</groupId><exclusions><exclusion><groupId>com.h2database</groupId></exclusion></exclusions></dependency></project>", {"Spring Boot", "PostgreSQL"}),
        ("build.gradle", "plugins { id 'org.springframework.boot' version '3' }\n// implementation 'junit:junit:4'\nmaven { url 'https://repo.test' }\nimplementation \"org.postgresql:postgresql:42\"\nimplementation group: 'org.projectlombok', name: 'lombok'", {"Spring Boot", "PostgreSQL", "Lombok"}),
        ("Dockerfile", "# FROM mysql\nFROM --platform=linux/amd64 node:22 AS redis\nFROM redis\nRUN echo postgres", {"Docker", "Node.js"}),
        ("docker-compose.yml", "services:\n  db:\n    image: 'postgres:16'\n  x:\n    image: someone/redis\n  # image: mongo", {"Docker Compose", "PostgreSQL"}),
    ],
)
def test_reads_each_kind_of_file(path, text, expected):
    assert names(path, text) == expected


def test_parts_of_words_and_unknown_packages_do_not_match():
    assert names("requirements.txt", "flask-login\nmy-django\nfastapi.extra\nredis2\nunknown") == set()
    assert names("package.json", '{"dependencies": {"react-icons": "1", "preact": "1", "nextra": "1"}}') == set()
    assert names("requirements.txt", "express") == set()  # That is a JavaScript package


def test_every_name_in_the_list_has_a_known_group():
    assert {group for group, _ in LOOKUP.values()} == set(GROUPS)


@pytest.mark.parametrize("path", ["pom.xml", "build.gradle", "requirements.txt", "compose.yaml", "Dockerfile"])
def test_odd_files_do_not_slow_us_down(path):
    start = time.perf_counter()
    for piece in ["<dependency>", "<!--", "/*", "'a", "a.", " ", "\n", "image:", "group "]:
        find_in_file(path, piece * (200_000 // len(piece)))
    assert time.perf_counter() - start < 5


# Choosing files


def test_uses_subfolders_but_skips_libraries_and_stops_at_eight():
    paths = [f"apps/app{n}/package.json" for n in range(9)] + [
        "requirements.txt", "node_modules/react/package.json", "dist/package.json", "venv/requirements.txt", "my-package.json",
    ]
    chosen, skipped = choose_files([{"path": path} for path in paths])
    assert len(chosen) == MAX_FILES == 8
    assert chosen[0]["path"] == "requirements.txt"  # Nearest the top first
    assert skipped == 2
    assert all(file["path"].startswith("apps/") for file in chosen[1:])


# The result


def test_languages_show_percentages_from_the_list_only(texts):
    data = with_files(texts, languages={"HTML": 90, "Python": 8_900, "Brainfuck": 1_010, "CSS": 1})
    languages = find_tech_stack(data, NO_COPIES)["groups"][0]["items"]
    assert languages == [
        {"name": "Python", "percent": "89.0%"},
        {"name": "HTML", "percent": "0.9%"},
        {"name": "CSS", "percent": "under 0.1%"},
    ]


def test_marks_copied_files_and_prefers_the_candidates_own(texts):
    texts |= {"requirements.txt": "flask\nredis", "api/requirements.txt": "redis"}
    found = items(find_tech_stack(with_files(texts), copied_from("requirements.txt")))
    assert found["Flask"]["is_copied"] is True
    assert found["Redis"] == {"name": "Redis", "path": "api/requirements.txt", "is_copied": False}


@pytest.mark.parametrize("bad", [AppError("GitHub failed.", 502), "{not json", "[1]", '{"dependencies": 5}', "[" * 100_000])
def test_unreadable_file_is_mentioned_and_not_cached(texts, monkeypatch, bad):
    saved = []
    monkeypatch.setattr(cache, "save", lambda key, value: saved.append(key))
    texts |= {"package.json": bad, "requirements.txt": "flask"}
    stack = find_tech_stack(with_files(texts), NO_COPIES)
    assert "Flask" in items(stack)
    assert stack["problems"] == ["We could not read package.json."]
    assert saved == []


def test_very_large_file_is_not_read(texts):
    data = with_files({})
    data["files"].append({"path": "package.json", "sha": "big", "size": 10_000_000})
    assert find_tech_stack(data, NO_COPIES)["problems"] == ["We could not read package.json."]


# No effect on the score


@pytest.mark.parametrize("copied", [NO_COPIES, COPIES])
def test_score_is_the_same_with_and_without_a_tech_stack(texts, monkeypatch, copied):
    monkeypatch.setattr(reports, "check_copied_files", lambda data: copied)
    texts |= {"package.json": '{"dependencies": {"react": "1"}}', "Dockerfile": "FROM postgres"}
    data = with_files(texts)
    with_stack = reports.build_repo(data)
    monkeypatch.setattr(reports, "find_tech_stack", lambda data, copied: {"groups": [], "problems": []})
    without = reports.build_repo(data)
    assert "React" in items(with_stack.pop("tech_stack"))
    assert items(without.pop("tech_stack")) == {}
    assert with_stack == without  # Score, status, flags and everything else


# The page


def show(monkeypatch, data, copied):
    session = {"github_login": "test-user", "selected_repos": ["test-user/demo"], "public_repo_count": 1}
    monkeypatch.setattr(sessions, "get_session", lambda request: session)
    monkeypatch.setattr(github_client, "get_repo_data", lambda name, login: data)
    monkeypatch.setattr(reports, "check_copied_files", lambda data: copied)
    return TestClient(app).get("/work/1").text


def test_page_links_each_item_and_escapes_paths(texts, monkeypatch):
    texts |= {"<b>x/requirements.txt": "flask"}
    page = show(monkeypatch, with_files(texts), copied_from("<b>x/requirements.txt"))
    assert f'href="{URL}/blob/abc123/%3Cb%3Ex/requirements.txt" target="_blank" rel="noopener">Flask</a>' in page
    assert "From a copied file" in page
    assert "<b>" not in page
    assert "Found in the project&#39;s files." in page or "Found in the project's files." in page
    assert "does not affect the score" in page
    assert "may be incomplete" not in page


def test_page_says_when_the_list_may_be_incomplete(texts, monkeypatch):
    page = show(monkeypatch, with_files(texts, languages=None), NO_COPIES)
    assert "This list may be incomplete." in page
    assert "We found nothing from our list" in page
