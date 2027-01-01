"""The tech stack list: exact matches, links, copied files, and no effect on the score."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from app import cache, github_client, reports, sessions
from app.errors import AppError
from app.main import app
from app.tech_stack import GROUPS, MAX_FILES, TECH, choose_files, find_in_file, find_tech_stack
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
    return {name for _, name in find_in_file(path, text)["found"]}


def others(path, text):
    return [name for _, name in find_in_file(path, text)["other"]]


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
        ("pom.xml", "<project><parent><groupId>org.springframework.boot</groupId></parent><!-- <dependency><groupId>junit</groupId><artifactId>junit</artifactId></dependency> --><dependency><groupId>org.postgresql</groupId><artifactId>postgresql</artifactId><exclusions><exclusion><groupId>com.h2database</groupId></exclusion></exclusions></dependency></project>", {"Spring Boot", "PostgreSQL"}),
        ("build.gradle", "plugins { id 'org.springframework.boot' version '3' }\n// implementation 'junit:junit:4'\nmaven { url 'https://repo.test' }\ndependencies {\n  implementation(\"org.postgresql:postgresql:42\") { exclude group: 'junit', module: 'junit' }\n  compileOnly group: 'org.projectlombok', name: 'lombok'\n}", {"Spring Boot", "PostgreSQL", "Lombok"}),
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


CARGO = """
[dependencies]
serde = { version = "1", features = ["derive"] }
web = { package = "axum", version = "0.8" }
shared = { workspace = true }
my-tokio = "1"
[dev-dependencies]
tokio = "1"
[build-dependencies]
tonic = "0.12"
[workspace.dependencies]
sqlx = "0.8"
[target.'cfg(unix)'.dependencies]
clap = "4"
"""
GO_MOD = """module example.com/demo
go 1.23
require github.com/gin-gonic/gin v1.10.0
require (
\tgithub.com/labstack/echo/v4 v4.13.0
\tgithub.com/spf13/cobra v1.8.0 // indirect
\tgithub.com/acme/tool/v2 v2.0.0 // used by the command line
\tgorm.io/gorm v1.25.0 // indirect; kept
)
replace github.com/go-chi/chi => ../chi
"""
KOTLIN_GRADLE = """
plugins { id("io.micronaut.application") version "4" }
val address = "localhost:8080"
dependencies {
    implementation("org.springframework.boot:spring-boot-starter-security")
    implementation(platform("org.springframework.cloud:spring-cloud-dependencies:$version"))
    testImplementation("org.mockito:mockito-core:5")
    implementation("com.acme:tool:1")
}
"""
CSPROJ = """<Project Sdk="Microsoft.NET.Sdk.Web"><ItemGroup>
<PackageReference Include="microsoft.entityframeworkcore" Version="9" />
<PackageReference Version="1" Include="Acme.Tool" />
<!-- <PackageReference Include="OpenAI" /> -->
</ItemGroup></Project>"""
PUBSPEC = """name: demo
dependencies:
  flutter:
    sdk: flutter
  sqflite: ^2.0.0
  acme_tool:
    git:
      url: https://example.com
# dev
dev_dependencies:
  lints: ^5.0.0
flutter:
  uses-material-design: true
"""


@pytest.mark.parametrize(
    "path, text, expected, rest",
    [
        ("Cargo.toml", CARGO, {"Serde", "Axum", "Tokio", "gRPC", "SQLx", "Clap"}, ["my-tokio"]),
        ("go.mod", GO_MOD, {"Gin", "Echo"}, ["github.com/acme/tool"]),
        ("build.gradle.kts", KOTLIN_GRADLE, {"Micronaut", "Spring Boot", "Spring Security", "Spring Cloud", "Mockito"}, ["com.acme:tool"]),
        ("Pipfile", '[packages]\nDjango = "*"\nacme = "*"\n[dev-packages]\npytest = "*"\n[requires]\npython_version = "3.11"', {"Django", "pytest"}, ["acme"]),
        ("composer.json", '{"require": {"php": ">=8", "ext-json": "*", "laravel/framework": "^12", "acme/tool": "1"}, "require-dev": []}', {"Laravel"}, ["acme/tool"]),
        ("Gemfile", "source 'https://rubygems.org'\ngem 'rails', '~> 8'\n  gem(\"sinatra\")\n# gem 'pg'\ngem 'acme-tool'", {"Ruby on Rails", "Sinatra"}, ["acme-tool"]),
        ("src/Api.csproj", CSPROJ, {"ASP.NET Core", "Entity Framework Core"}, ["Acme.Tool"]),
        ("pubspec.yaml", PUBSPEC, {"Flutter", "SQLite"}, ["acme_tool", "lints"]),
    ],
)
def test_reads_the_newer_kinds_of_file(path, text, expected, rest):
    assert names(path, text) == expected
    assert others(path, text) == rest


def test_renamed_cargo_package_uses_its_real_name():
    text = '[dependencies]\naxum = { package = "acme", version = "1" }\nweb = { package = "rocket" }'
    assert names("Cargo.toml", text) == {"Rocket"}  # Not Axum, which is only a nickname here
    assert others("Cargo.toml", text) == ["acme"]


def test_indirect_go_modules_are_left_out():
    text = "require (\n github.com/spf13/cobra v1.8.0 // indirect\n)\nrequire gorm.io/gorm v1 // indirect"
    assert find_in_file("go.mod", text) == {"found": [], "other": []}


def test_every_group_in_the_list_is_shown():
    assert {group for group, _, _ in TECH} | {"Languages"} == set(GROUPS)
    moved = {name for group, name, _ in TECH if group == "AI and machine learning"}
    assert {"PyTorch", "TensorFlow", "LangChain", "scikit-learn"} <= moved


@pytest.mark.parametrize("path", ["pom.xml", "build.gradle", "requirements.txt", "compose.yaml", "Dockerfile", "go.mod", "Gemfile", "a.csproj", "pubspec.yaml"])
def test_odd_files_do_not_slow_us_down(path):
    start = time.perf_counter()
    for piece in ["<dependency>", "<!--", "/*", "'a", "a.", " ", "\n", "image:", "group ", "dependencies {", "{", "<PackageReference ", "<Project ", "gem "]:
        find_in_file(path, piece * (200_000 // len(piece)))
    assert time.perf_counter() - start < 5


# Choosing files


def test_uses_subfolders_but_skips_libraries_and_stops_at_twelve():
    paths = [f"apps/app{n}/package.json" for n in range(10, 23)] + [
        "requirements.txt", "node_modules/react/package.json", "dist/package.json", "venv/requirements.txt", "my-package.json",
    ]
    chosen, skipped = choose_files([{"path": path} for path in paths])
    assert len(chosen) == MAX_FILES == 12
    assert chosen[0]["path"] == "requirements.txt"  # Nearest the top first
    assert skipped == 2
    assert all(file["path"].startswith("apps/") for file in chosen[1:])


# The result


def test_every_language_is_shown_with_its_percentage(texts):
    data = with_files(texts, languages={"HTML": 90, "Python": 8_900, "Brainfuck": 1_010, "CSS": 1})
    languages = find_tech_stack(data, NO_COPIES)["groups"][0]["items"]
    assert languages == [
        {"name": "Python", "percent": "89.0%"},
        {"name": "Brainfuck", "percent": "10.1%"},
        {"name": "HTML", "percent": "0.9%"},
        {"name": "CSS", "percent": "under 0.1%"},
    ]


def test_marks_copied_files_and_prefers_the_candidates_own(texts):
    texts |= {"requirements.txt": "flask\nredis", "api/requirements.txt": "redis"}
    found = items(find_tech_stack(with_files(texts), copied_from("requirements.txt")))
    assert found["Flask"] == {"name": "Flask", "path": "requirements.txt", "is_copied": True}
    assert found["Redis"] == {"name": "Redis", "path": "api/requirements.txt", "is_copied": False}


def test_actions_and_terraform_come_from_the_file_list(texts):
    data = with_files({})
    for path in [".github/workflows/ci.yml", "infra/main.tf", "vendor/x.tf", "docs/workflows/a.yml"]:
        data["files"].append({"path": path, "sha": path, "size": 10})
    found = items(find_tech_stack(data, copied_from("infra/main.tf")))  # texts is empty, so nothing is read
    assert found["GitHub Actions"]["path"] == ".github/workflows/ci.yml"
    assert found["Terraform"] == {"name": "Terraform", "path": "infra/main.tf", "is_copied": True}


@pytest.mark.parametrize(
    "path, text",
    [
        ("Cargo.toml", "[dependencies"), ("Cargo.toml", 'dependencies = "tokio"'), ("Cargo.toml", "target = 5"),
        ("Pipfile", "packages = 5"), ("composer.json", '{"require": "laravel/framework"}'), ("pyproject.toml", "project = 1"),
    ],
)
def test_broken_files_are_mentioned(texts, path, text):
    texts[path] = text
    stack = find_tech_stack(with_files(texts), NO_COPIES)
    assert stack["problems"] == [f"We could not read {path}."]


@pytest.mark.parametrize("path", ["go.mod", "Gemfile", "a.csproj", "pubspec.yaml", "build.gradle.kts"])
def test_nonsense_in_plain_text_files_finds_nothing(path):
    assert find_in_file(path, "}}{{ <<<< ((( require\n:::\n\x00") == {"found": [], "other": []}


def test_other_packages_are_limited_and_counted(texts):
    texts |= {"requirements.txt": "\n".join(f"pkg{n}" for n in range(43)) + "\nflask\nPKG1", "a/requirements.txt": "pkg2"}
    stack = find_tech_stack(with_files(texts), NO_COPIES)
    assert len(stack["other_packages"]) == 40
    assert stack["other_packages"][0] == {"path": "requirements.txt", "is_copied": False, "name": "pkg0"}
    assert stack["other_hidden"] == 3  # Repeats and packages in our list are not counted


def test_names_no_package_could_have_are_left_out():
    unsafe = ["ok", "", "a\u0000b", "a\ud800b", "a\u202eb", "line\nbreak", "x" * 215]
    text = json.dumps({"dependencies": dict.fromkeys(unsafe, "1")})
    assert others("package.json", text) == ["ok"]


def test_says_when_files_were_skipped(texts):
    texts |= {f"app{n}/requirements.txt": "flask" for n in range(14)}
    problems = find_tech_stack(with_files(texts), NO_COPIES)["problems"]
    assert problems == ["We chose 12 of 14 dependency and Docker files, and skipped the rest."]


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
    texts |= {"package.json": '{"dependencies": {"react": "1"}}', "Dockerfile": "FROM postgres", "Cargo.toml": "[dependencies]\nacme = '1'"}
    data = with_files(texts)
    with_stack = reports.build_repo(data)
    monkeypatch.setattr(reports, "find_tech_stack", lambda data, copied: {"groups": [], "other_packages": [], "problems": []})
    without = reports.build_repo(data)
    assert "React" in items(with_stack.pop("tech_stack"))
    without.pop("tech_stack")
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


def test_other_packages_are_closed_escaped_and_linked(texts, monkeypatch):
    names = ["<script>alert(1)</script>", *[f"pkg{n}" for n in range(41)]]
    texts |= {"package.json": json.dumps({"dependencies": dict.fromkeys(names, "1")})}
    page = show(monkeypatch, with_files(texts), copied_from("package.json"))
    assert "<details>\n    <summary>Other packages</summary>" in page  # No "open", so it starts closed
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<script>" not in page
    assert f'href="{URL}/blob/abc123/package.json" target="_blank" rel="noopener">pkg0</a>' in page
    assert "and 2 more" in page


def test_page_says_when_the_list_may_be_incomplete(texts, monkeypatch):
    page = show(monkeypatch, with_files(texts, languages=None), NO_COPIES)
    assert "This list may be incomplete." in page
    assert "We found nothing from our list" in page
