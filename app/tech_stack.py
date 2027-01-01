"""Lists the languages, frameworks, databases and tools found in a repo's files.

This is information only. Nothing here is used by the score, the status or the flags.
We read dependency and Docker files as plain text, and never run anything from a repo.
"""

import json
import re
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from app import cache, github_client
from app.authenticity import is_own_code
from app.errors import AppError

MAX_FILES = 8
MAX_FILE_SIZE = 500_000  # Bytes

GROUPS = ["Languages", "Frameworks", "Databases", "Tools"]

# The fixed list. Only these names can appear on the page, and a package must match exactly.
# "python", "npm" and "docker" are package or image names. "java" also matches group IDs.
# Python names are written in lower case with hyphens. "github" is the language name on GitHub.
TECH = [
    *[
        ("Languages", name, {"github": [name]})
        for name in [
            "Python", "JavaScript", "TypeScript", "Java", "Kotlin", "C", "C++", "C#", "Go", "Rust",
            "PHP", "Ruby", "Swift", "Dart", "Scala", "R", "Elixir", "Lua", "Shell", "PowerShell",
            "HTML", "CSS", "SCSS", "Vue", "Svelte", "Jupyter Notebook",
        ]
    ],
    ("Frameworks", "FastAPI", {"python": ["fastapi"]}),
    ("Frameworks", "Django", {"python": ["django"]}),
    ("Frameworks", "Django REST framework", {"python": ["djangorestframework"]}),
    ("Frameworks", "Flask", {"python": ["flask"]}),
    ("Frameworks", "Starlette", {"python": ["starlette"]}),
    ("Frameworks", "Streamlit", {"python": ["streamlit"]}),
    ("Frameworks", "PyTorch", {"python": ["torch"]}),
    ("Frameworks", "TensorFlow", {"python": ["tensorflow"]}),
    ("Frameworks", "LangChain", {"python": ["langchain"], "npm": ["langchain"]}),
    ("Frameworks", "React", {"npm": ["react"]}),
    ("Frameworks", "React Native", {"npm": ["react-native"]}),
    ("Frameworks", "Next.js", {"npm": ["next"]}),
    ("Frameworks", "Vue", {"npm": ["vue"]}),
    ("Frameworks", "Nuxt", {"npm": ["nuxt"]}),
    ("Frameworks", "Angular", {"npm": ["@angular/core"]}),
    ("Frameworks", "Svelte", {"npm": ["svelte"]}),
    ("Frameworks", "Express", {"npm": ["express"]}),
    ("Frameworks", "NestJS", {"npm": ["@nestjs/core"]}),
    ("Frameworks", "Fastify", {"npm": ["fastify"]}),
    ("Frameworks", "HTMX", {"npm": ["htmx.org"]}),
    ("Frameworks", "Tailwind CSS", {"npm": ["tailwindcss"]}),
    ("Frameworks", "Bootstrap", {"npm": ["bootstrap"]}),
    ("Frameworks", "Spring Boot", {"java": ["org.springframework.boot"]}),
    ("Frameworks", "Spring", {"java": ["org.springframework"]}),
    ("Frameworks", "Quarkus", {"java": ["io.quarkus", "io.quarkus.platform"]}),
    ("Databases", "PostgreSQL", {
        "python": ["psycopg", "psycopg2", "psycopg2-binary", "asyncpg"],
        "npm": ["pg", "postgres"], "java": ["org.postgresql"], "docker": ["postgres"],
    }),
    ("Databases", "MySQL", {
        "python": ["mysqlclient", "pymysql", "mysql-connector-python"],
        "npm": ["mysql", "mysql2"], "java": ["com.mysql", "mysql"], "docker": ["mysql"],
    }),
    ("Databases", "MariaDB", {"python": ["mariadb"], "npm": ["mariadb"], "java": ["org.mariadb.jdbc"], "docker": ["mariadb"]}),
    ("Databases", "MongoDB", {
        "python": ["pymongo", "motor", "mongoengine"],
        "npm": ["mongodb", "mongoose"], "java": ["org.mongodb"], "docker": ["mongo"],
    }),
    ("Databases", "Redis", {"python": ["redis"], "npm": ["redis", "ioredis"], "java": ["redis.clients"], "docker": ["redis"]}),
    ("Databases", "SQLite", {"python": ["aiosqlite"], "npm": ["sqlite3", "better-sqlite3"], "java": ["org.xerial"]}),
    ("Databases", "H2", {"java": ["com.h2database"]}),
    ("Databases", "Elasticsearch", {"python": ["elasticsearch"], "npm": ["@elastic/elasticsearch"], "docker": ["elasticsearch"]}),
    ("Databases", "Supabase", {"python": ["supabase"], "npm": ["@supabase/supabase-js"]}),
    ("Databases", "Firebase", {"python": ["firebase-admin"], "npm": ["firebase", "firebase-admin"]}),
    ("Tools", "Docker", {"file": ["Dockerfile"]}),
    ("Tools", "Docker Compose", {"file": ["docker-compose"]}),
    ("Tools", "SQLAlchemy", {"python": ["sqlalchemy"]}),
    ("Tools", "Alembic", {"python": ["alembic"]}),
    ("Tools", "Pydantic", {"python": ["pydantic"]}),
    ("Tools", "Jinja2", {"python": ["jinja2"]}),
    ("Tools", "HTTPX", {"python": ["httpx"]}),
    ("Tools", "Requests", {"python": ["requests"]}),
    ("Tools", "Celery", {"python": ["celery"]}),
    ("Tools", "NumPy", {"python": ["numpy"]}),
    ("Tools", "pandas", {"python": ["pandas"]}),
    ("Tools", "scikit-learn", {"python": ["scikit-learn"]}),
    ("Tools", "pytest", {"python": ["pytest"]}),
    ("Tools", "Ruff", {"python": ["ruff"]}),
    ("Tools", "Uvicorn", {"python": ["uvicorn"]}),
    ("Tools", "Gunicorn", {"python": ["gunicorn"]}),
    ("Tools", "Vite", {"npm": ["vite"]}),
    ("Tools", "webpack", {"npm": ["webpack"]}),
    ("Tools", "ESLint", {"npm": ["eslint"]}),
    ("Tools", "Jest", {"npm": ["jest"]}),
    ("Tools", "Vitest", {"npm": ["vitest"]}),
    ("Tools", "Cypress", {"npm": ["cypress"]}),
    ("Tools", "Playwright", {"python": ["playwright"], "npm": ["playwright", "@playwright/test"]}),
    ("Tools", "Prisma", {"npm": ["prisma", "@prisma/client"]}),
    ("Tools", "Redux", {"npm": ["redux", "@reduxjs/toolkit"]}),
    ("Tools", "Socket.IO", {"python": ["python-socketio"], "npm": ["socket.io", "socket.io-client"]}),
    ("Tools", "Hibernate", {"java": ["org.hibernate", "org.hibernate.orm"]}),
    ("Tools", "JUnit", {"java": ["junit", "org.junit.jupiter"]}),
    ("Tools", "Lombok", {"java": ["org.projectlombok"]}),
    ("Tools", "RabbitMQ", {"java": ["com.rabbitmq"], "docker": ["rabbitmq"]}),
    ("Tools", "Nginx", {"docker": ["nginx"]}),
    ("Tools", "Node.js", {"docker": ["node"]}),
]

# The same list the other way round: ("python", "fastapi") -> ("Frameworks", "FastAPI")
LOOKUP = {
    (source, package): (group, name)
    for group, name, packages in TECH
    for source, names in packages.items()
    for package in names
}
ORDER = [(group, name) for group, name, _ in TECH]


# The main function


def find_tech_stack(data, copied):
    """Return the items in each group. copied comes from check_copied_files."""
    chosen, skipped = choose_files(data["files"])
    files = _read_files(data, chosen)
    copied_paths = {match["path"] for match in copied["matches"]}

    found = {}  # (group, name) -> the file to link to
    for file in files:
        file = file | {"is_copied": file["path"] in copied_paths}
        for item in file["found"] or []:
            item = tuple(item)
            # Link to the candidate's own file if there is one, and a copied file if not.
            if item not in found or (found[item]["is_copied"] and not file["is_copied"]):
                found[item] = file

    groups = {group: [] for group in GROUPS}
    groups["Languages"] = _list_languages(data["languages"] or {})
    for group, name in sorted(found, key=ORDER.index):
        file = found[(group, name)]
        groups[group].append({"name": name, "path": file["path"], "is_copied": file["is_copied"]})

    return {
        "groups": [{"name": name, "items": items} for name, items in groups.items() if items],
        "problems": _list_problems(data, files, skipped),
    }


def _list_languages(languages):
    """languages is GitHub's answer: the number of bytes written in each language."""
    total = sum(languages.values())
    return [
        {"name": name, "percent": f"{size * 100 / total:.1f}%" if size * 1000 >= total else "under 0.1%"}
        for name, size in sorted(languages.items(), key=lambda item: -item[1])
        if ("github", name) in LOOKUP and size > 0
    ]


def _list_problems(data, files, skipped):
    problems = []
    if data["languages"] is None:
        problems.append("GitHub's language list could not be read.")
    unread = [file["path"] for file in files if file["found"] is None]
    if unread:
        problems.append(f"We could not read {', '.join(unread)}.")
    if skipped:
        problems.append(f"We read {len(files)} of {len(files) + skipped} dependency and Docker files.")
    return problems


# Choosing and reading the files


def choose_files(files):
    """Return the files to read, nearest the top folder first, and how many we left out."""
    matching = [file for file in files if _reader_for(file["path"]) and is_own_code(file["path"])]
    matching.sort(key=lambda file: (file["path"].count("/"), file["path"]))
    return matching[:MAX_FILES], len(matching[MAX_FILES:])


def _read_files(data, chosen):
    """Return path and "found" for each file. "found" is None when it could not be read."""
    if not chosen:
        return []
    full_name = data["details"]["full_name"]
    cache_key = f"tech:v1:{full_name.lower()}:{data['commits'][0]['sha']}"
    files = cache.get(cache_key)
    if files is None:
        with ThreadPoolExecutor(max_workers=MAX_FILES) as pool:
            files = list(pool.map(lambda file: _read_file(full_name, file), chosen))
        if all(file["found"] is not None for file in files):  # Otherwise try again next time
            cache.save(cache_key, files)
    return files


def _read_file(full_name, file):
    found = None
    if file["size"] <= MAX_FILE_SIZE:
        try:
            text = github_client.get_file_text(full_name, file["sha"])
            found = find_in_file(file["path"], text)
        # A broken or unusual file must never stop the report.
        except (AppError, ValueError, TypeError, AttributeError, RecursionError):
            pass
    return {"path": file["path"], "found": found}


def find_in_file(path, text):
    """Return [group, name] for each package in this file that is in our list."""
    packages = _reader_for(path)(text)
    return [list(item) for item in dict.fromkeys(LOOKUP[p] for p in packages if p in LOOKUP)]


# One reader for each kind of file. Each returns pairs such as ("python", "fastapi").


def _reader_for(path):
    name = PurePosixPath(path.lower()).name
    return next((reader for pattern, reader in READERS if re.fullmatch(pattern, name)), None)


def _python_package(requirement):
    """'Psycopg[binary]>=3.1  # note' -> ('python', 'psycopg')"""
    match = re.match(r"\s*([A-Za-z0-9][\w.-]*)(?=$|[\s\[<>=!~;@,(#])", requirement)
    return ("python", re.sub(r"[-_.]+", "-", match[1]).lower()) if match else None


def _read_requirements(text):
    return [_python_package(line) for line in text.splitlines()]


def _read_pyproject(text):
    settings = tomllib.loads(text)
    project, tool = settings.get("project", {}), settings.get("tool", {})
    poetry = tool.get("poetry", {})
    lists = [
        project.get("dependencies", []),
        *project.get("optional-dependencies", {}).values(),
        *settings.get("dependency-groups", {}).values(),
        tool.get("uv", {}).get("dev-dependencies", []),
        # Poetry uses the package name as the key
        poetry.get("dependencies", {}),
        poetry.get("dev-dependencies", {}),
        *[group.get("dependencies", {}) for group in poetry.get("group", {}).values()],
    ]
    return [_python_package(item) for items in lists for item in items if isinstance(item, str)]


def _read_package_json(text):
    settings = json.loads(text)
    kinds = ["dependencies", "devDependencies", "peerDependencies", "optionalDependencies"]
    return [("npm", name) for kind in kinds for name in settings.get(kind, {})]


def _read_pom(text):
    # Plain text search, because parsing XML from strangers needs extra care.
    # dependencyManagement only sets versions, and exclusions are packages left out.
    for tag in ("dependencyManagement", "exclusions"):
        text = _without(text, f"<{tag}>", f"</{tag}>")
    text = _without(text, "<!--", "-->")
    blocks = _between(text, "<dependency>", "</dependency>") + _between(text, "<parent>", "</parent>")
    return [
        ("java", value.strip())
        for block in blocks
        for tag in ("groupId", "artifactId")
        for value in _between(block, f"<{tag}>", f"</{tag}>")
    ]


def _read_gradle(text):
    text = _without(text, "/*", "*/")
    text = re.sub(r"(?<!:)//.*", "", text)  # A comment, but not the // in https://
    packages = re.findall(r"""['"]([\w.-]+):[\w.-]+(?::[^'"\n]*)?['"]""", text)  # 'group:name:1.0'
    packages += re.findall(r"""\bgroup\s?[:=]\s?['"]([\w.-]+)['"]\s?,""", text)  # group: 'x', name: 'y'
    packages += re.findall(r"""\bid[ (]{1,2}['"]([\w.-]+)['"]""", text)  # Plugins
    return [("java", name) for name in packages]


def _read_dockerfile(text):
    found, stages = [("file", "Dockerfile")], set()
    for line in text.splitlines():
        words = [word for word in line.split() if not word.startswith("--")]
        if len(words) < 2 or words[0].upper() != "FROM":
            continue
        if words[1].lower() not in stages:  # FROM can also name an earlier build stage
            found.append(_docker_image(words[1]))
        if len(words) >= 4 and words[2].upper() == "AS":
            stages.add(words[3].lower())
    return found


def _read_compose(text):
    images = re.findall(r"""^[ \t]*image:[ \t]*["']?([^\s"'#]+)""", text, re.MULTILINE)
    return [("file", "docker-compose")] + [_docker_image(image) for image in images]


def _docker_image(image):
    """'docker.io/library/postgres:16' -> ('docker', 'postgres'). Other people's images keep their owner."""
    name = image.removeprefix("docker.io/").removeprefix("library/")
    return ("docker", re.split("[:@]", name)[0])


READERS = [
    (r"requirements.*\.txt", _read_requirements),
    (r"pyproject\.toml", _read_pyproject),
    (r"package\.json", _read_package_json),
    (r"pom\.xml", _read_pom),
    (r"build\.gradle", _read_gradle),
    (r"dockerfile(\..+)?", _read_dockerfile),
    (r"(docker-)?compose(\..+)?\.ya?ml", _read_compose),
]


def _between(text, start, end):
    """Return each piece of text between start and end."""
    return [part.split(end, 1)[0] for part in text.split(start)[1:] if end in part]


def _without(text, start, end):
    first, *parts = text.split(start)
    return first + "".join(part.split(end, 1)[1] for part in parts if end in part)
