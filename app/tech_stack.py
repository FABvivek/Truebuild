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

MAX_FILES = 12
MAX_FILE_SIZE = 500_000  # Bytes
MAX_OTHER_PACKAGES = 40
MAX_NAME_LENGTH = 214  # The longest name npm allows

AI = "AI and machine learning"
GROUPS = ["Languages", "Frameworks", AI, "Databases", "Tools"]

# The fixed list: group, name to show, and the packages that mean it. A package must match
# exactly. "java" can be a whole group ID, or one package written as group:artifact.
# "build" is a build plugin, parent or SDK. "docker" is an image. "file" is a kind of file.
TECH = [
    ("Frameworks", "FastAPI", {"python": ["fastapi"]}),
    ("Frameworks", "Django", {"python": ["Django"]}),
    ("Frameworks", "Django REST framework", {"python": ["djangorestframework"]}),
    ("Frameworks", "Flask", {"python": ["Flask"]}),
    ("Frameworks", "Starlette", {"python": ["starlette"]}),
    ("Frameworks", "Streamlit", {"python": ["streamlit"]}),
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
    ("Frameworks", "Material UI", {"npm": ["@mui/material", "@material-ui/core"]}),
    ("Frameworks", "Three.js", {"npm": ["three"]}),
    ("Frameworks", "Spring Boot", {"java": ["org.springframework.boot"], "build": ["org.springframework.boot"]}),
    ("Frameworks", "Spring", {"java": ["org.springframework"]}),
    ("Frameworks", "Spring Security", {
        "java": ["org.springframework.security", "org.springframework.boot:spring-boot-starter-security"],
    }),
    ("Frameworks", "Spring Cloud", {"java": ["org.springframework.cloud"]}),
    ("Frameworks", "Spring Data JPA", {
        "java": ["org.springframework.data:spring-data-jpa", "org.springframework.boot:spring-boot-starter-data-jpa"],
    }),
    ("Frameworks", "Micronaut", {"java": ["io.micronaut"], "build": ["io.micronaut.application", "io.micronaut.platform"]}),
    ("Frameworks", "Quarkus", {"java": ["io.quarkus", "io.quarkus.platform"], "build": ["io.quarkus"]}),
    ("Frameworks", "Tokio", {"rust": ["tokio"]}),
    ("Frameworks", "Actix Web", {"rust": ["actix-web"]}),
    ("Frameworks", "Axum", {"rust": ["axum"]}),
    ("Frameworks", "Rocket", {"rust": ["rocket"]}),
    ("Frameworks", "Tauri", {"rust": ["tauri"], "npm": ["@tauri-apps/api"]}),
    ("Frameworks", "Bevy", {"rust": ["bevy"]}),
    ("Frameworks", "Gin", {"go": ["github.com/gin-gonic/gin"]}),
    ("Frameworks", "Echo", {"go": ["github.com/labstack/echo"]}),
    ("Frameworks", "Fiber", {"go": ["github.com/gofiber/fiber"]}),
    ("Frameworks", "Chi", {"go": ["github.com/go-chi/chi"]}),
    ("Frameworks", "Laravel", {"php": ["laravel/framework"]}),
    ("Frameworks", "Symfony", {"php": ["symfony/symfony", "symfony/framework-bundle"]}),
    ("Frameworks", "Ruby on Rails", {"ruby": ["rails"]}),
    ("Frameworks", "Sinatra", {"ruby": ["sinatra"]}),
    ("Frameworks", "ASP.NET Core", {
        "build": ["Microsoft.NET.Sdk.Web", "Microsoft.AspNetCore.App"], "dotnet": ["Microsoft.AspNetCore.OpenApi"],
    }),
    ("Frameworks", "Flutter", {"dart": ["flutter"]}),
    (AI, "PyTorch", {"python": ["torch"]}),
    (AI, "TensorFlow", {"python": ["tensorflow"], "npm": ["@tensorflow/tfjs"]}),
    (AI, "Keras", {"python": ["keras"]}),
    (AI, "scikit-learn", {"python": ["scikit-learn"]}),
    (AI, "XGBoost", {"python": ["xgboost"]}),
    (AI, "OpenCV", {"python": ["opencv-python", "opencv-python-headless", "opencv-contrib-python"]}),
    (AI, "Hugging Face Transformers", {"python": ["transformers"], "npm": ["@huggingface/transformers"]}),
    (AI, "Sentence Transformers", {"python": ["sentence-transformers"]}),
    (AI, "LangChain", {"python": ["langchain", "langchain-core"], "npm": ["langchain", "@langchain/core"]}),
    (AI, "LlamaIndex", {"python": ["llama-index", "llama-index-core"], "npm": ["llamaindex"]}),
    (AI, "OpenAI", {
        "python": ["openai"], "npm": ["openai"], "go": ["github.com/openai/openai-go"],
        "java": ["com.openai"], "dotnet": ["OpenAI"],
    }),
    (AI, "Anthropic", {
        "python": ["anthropic"], "npm": ["@anthropic-ai/sdk"],
        "go": ["github.com/anthropics/anthropic-sdk-go"], "java": ["com.anthropic"],
    }),
    ("Databases", "PostgreSQL", {
        "python": ["psycopg", "psycopg2", "psycopg2-binary", "asyncpg"], "npm": ["pg", "postgres"],
        "java": ["org.postgresql"], "docker": ["postgres"], "rust": ["tokio-postgres", "postgres"],
        "go": ["github.com/lib/pq", "github.com/jackc/pgx"], "ruby": ["pg"],
        "dotnet": ["Npgsql", "Npgsql.EntityFrameworkCore.PostgreSQL"],
    }),
    ("Databases", "pgvector", {"python": ["pgvector"], "npm": ["pgvector"], "rust": ["pgvector"], "docker": ["pgvector/pgvector"]}),
    ("Databases", "MySQL", {
        "python": ["mysqlclient", "PyMySQL", "mysql-connector-python"], "npm": ["mysql", "mysql2"],
        "java": ["com.mysql", "mysql"], "docker": ["mysql"], "go": ["github.com/go-sql-driver/mysql"], "ruby": ["mysql2"],
    }),
    ("Databases", "MariaDB", {"python": ["mariadb"], "npm": ["mariadb"], "java": ["org.mariadb.jdbc"], "docker": ["mariadb"]}),
    ("Databases", "MongoDB", {
        "python": ["pymongo", "motor", "mongoengine"], "npm": ["mongodb", "mongoose"], "java": ["org.mongodb"],
        "docker": ["mongo"], "rust": ["mongodb"], "go": ["go.mongodb.org/mongo-driver"],
    }),
    ("Databases", "Redis", {
        "python": ["redis"], "npm": ["redis", "ioredis"], "java": ["redis.clients"], "docker": ["redis"],
        "rust": ["redis"], "go": ["github.com/redis/go-redis", "github.com/go-redis/redis"], "ruby": ["redis"],
        "php": ["predis/predis"],
    }),
    ("Databases", "SQLite", {
        "python": ["aiosqlite"], "npm": ["sqlite3", "better-sqlite3"], "java": ["org.xerial"],
        "rust": ["rusqlite"], "go": ["github.com/mattn/go-sqlite3"], "ruby": ["sqlite3"], "dart": ["sqflite"],
    }),
    ("Databases", "H2", {"java": ["com.h2database"]}),
    ("Databases", "Elasticsearch", {"python": ["elasticsearch"], "npm": ["@elastic/elasticsearch"], "docker": ["elasticsearch"]}),
    ("Databases", "ChromaDB", {"python": ["chromadb"], "npm": ["chromadb"], "docker": ["chromadb/chroma"]}),
    ("Databases", "Pinecone", {"python": ["pinecone", "pinecone-client"], "npm": ["@pinecone-database/pinecone"]}),
    ("Databases", "Qdrant", {
        "python": ["qdrant-client"], "npm": ["@qdrant/js-client-rest"], "rust": ["qdrant-client"], "docker": ["qdrant/qdrant"],
    }),
    ("Databases", "FAISS", {"python": ["faiss-cpu", "faiss-gpu"]}),
    ("Databases", "Cassandra", {
        "python": ["cassandra-driver"], "npm": ["cassandra-driver"], "java": ["com.datastax.oss:java-driver-core"],
        "docker": ["cassandra"],
    }),
    ("Databases", "Neo4j", {"python": ["neo4j"], "npm": ["neo4j-driver"], "java": ["org.neo4j.driver"], "docker": ["neo4j"]}),
    ("Databases", "DynamoDB", {
        "python": ["pynamodb"], "npm": ["@aws-sdk/client-dynamodb", "@aws-sdk/lib-dynamodb"],
        "java": ["software.amazon.awssdk:dynamodb"], "rust": ["aws-sdk-dynamodb"],
        "go": ["github.com/aws/aws-sdk-go-v2/service/dynamodb"], "docker": ["amazon/dynamodb-local"],
    }),
    ("Databases", "Snowflake", {
        "python": ["snowflake-connector-python", "snowflake-sqlalchemy"], "npm": ["snowflake-sdk"],
        "java": ["net.snowflake:snowflake-jdbc"], "go": ["github.com/snowflakedb/gosnowflake"],
    }),
    ("Databases", "Supabase", {"python": ["supabase"], "npm": ["@supabase/supabase-js"]}),
    ("Databases", "Firebase", {"python": ["firebase-admin"], "npm": ["firebase", "firebase-admin"]}),
    ("Tools", "Docker", {"file": ["Dockerfile"]}),
    ("Tools", "Docker Compose", {"file": ["docker-compose"]}),
    ("Tools", "GitHub Actions", {"file": ["workflow"]}),
    ("Tools", "Terraform", {"file": ["terraform"]}),
    ("Tools", "SQLAlchemy", {"python": ["SQLAlchemy"]}),
    ("Tools", "Alembic", {"python": ["alembic"]}),
    ("Tools", "Pydantic", {"python": ["pydantic"]}),
    ("Tools", "Jinja2", {"python": ["Jinja2"]}),
    ("Tools", "HTTPX", {"python": ["httpx"]}),
    ("Tools", "Requests", {"python": ["requests"]}),
    ("Tools", "Celery", {"python": ["celery"]}),
    ("Tools", "NumPy", {"python": ["numpy"]}),
    ("Tools", "pandas", {"python": ["pandas"]}),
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
    ("Tools", "GraphQL", {
        "npm": ["graphql"], "python": ["graphene", "graphql-core", "strawberry-graphql"],
        "java": ["com.graphql-java:graphql-java"], "go": ["github.com/99designs/gqlgen"],
        "rust": ["async-graphql"], "ruby": ["graphql"],
    }),
    ("Tools", "Apollo", {"npm": ["@apollo/client", "@apollo/server", "apollo-server", "apollo-server-express"]}),
    ("Tools", "gRPC", {
        "go": ["google.golang.org/grpc"], "python": ["grpcio"], "npm": ["@grpc/grpc-js"], "rust": ["tonic"], "java": ["io.grpc"],
    }),
    ("Tools", "Apache Kafka", {
        "java": ["org.apache.kafka", "org.springframework.kafka"],
        "python": ["kafka-python", "confluent-kafka", "aiokafka"], "npm": ["kafkajs", "node-rdkafka"], "rust": ["rdkafka"],
        "go": ["github.com/segmentio/kafka-go", "github.com/IBM/sarama", "github.com/confluentinc/confluent-kafka-go"],
        "docker": ["apache/kafka"],
    }),
    ("Tools", "RabbitMQ", {"java": ["com.rabbitmq"], "docker": ["rabbitmq"]}),
    ("Tools", "Hibernate", {"java": ["org.hibernate", "org.hibernate.orm"]}),
    ("Tools", "MyBatis", {"java": ["org.mybatis", "org.mybatis.spring.boot"]}),
    ("Tools", "JUnit", {"java": ["junit", "org.junit.jupiter"]}),
    ("Tools", "Mockito", {"java": ["org.mockito"]}),
    ("Tools", "Lombok", {"java": ["org.projectlombok"]}),
    ("Tools", "Serde", {"rust": ["serde"]}),
    ("Tools", "SQLx", {"rust": ["sqlx"]}),
    ("Tools", "Diesel", {"rust": ["diesel"]}),
    ("Tools", "Clap", {"rust": ["clap"]}),
    ("Tools", "GORM", {"go": ["gorm.io/gorm", "github.com/jinzhu/gorm"]}),
    ("Tools", "Cobra", {"go": ["github.com/spf13/cobra"]}),
    ("Tools", "Entity Framework Core", {
        "dotnet": [
            "Microsoft.EntityFrameworkCore", "Microsoft.EntityFrameworkCore.SqlServer",
            "Microsoft.EntityFrameworkCore.Sqlite", "Npgsql.EntityFrameworkCore.PostgreSQL",
        ],
    }),
    ("Tools", "Nginx", {"docker": ["nginx"]}),
    ("Tools", "Node.js", {"docker": ["node"]}),
]


def _normalize(source, name):
    """Some package managers treat different spellings as the same package."""
    if source == "python":
        return re.sub(r"[-_.]+", "-", name).lower()
    return name.lower() if source in ("dotnet", "php", "build") else name


# The same list the other way round: ("python", "fastapi") -> [("Frameworks", "FastAPI")]
LOOKUP = {}
for _group, _name, _packages in TECH:
    for _source, _names in _packages.items():
        for _package in _names:
            LOOKUP.setdefault((_source, _normalize(_source, _package)), []).append((_group, _name))
ORDER = [(group, name) for group, name, _ in TECH]

# These only need to exist, so we never open them.
FILES_THAT_EXIST = [
    (r"\.github/workflows/[^/]+\.ya?ml", ("file", "workflow")),
    (r".+\.tf", ("file", "terraform")),
]
NOT_PACKAGES = ("build", "docker", "file")


# The main function


def find_tech_stack(data, copied):
    """Return the items in each group. copied comes from check_copied_files."""
    chosen, skipped = choose_files(data["files"])
    files = _read_files(data, chosen)
    copied_paths = {match["path"] for match in copied["matches"]}

    found, other = {}, {}  # What we found -> the file to link to
    for file in files + _find_existing(data["files"]):
        place = {"path": file["path"], "is_copied": file["path"] in copied_paths}
        for item in file["found"] or []:
            _keep_best(found, tuple(item), place)
        for source, name in file["other"]:
            _keep_best(other, (source, _normalize(source, name)), place | {"name": name})

    groups = {group: [] for group in GROUPS}
    groups["Languages"] = _list_languages(data["languages"] or {})
    for group, name in sorted(found, key=ORDER.index):
        groups[group].append({"name": name} | found[(group, name)])

    return {
        "groups": [{"name": name, "items": items} for name, items in groups.items() if items],
        "other_packages": list(other.values())[:MAX_OTHER_PACKAGES],
        "other_hidden": max(0, len(other) - MAX_OTHER_PACKAGES),
        "problems": _list_problems(data, files, skipped),
    }


def _keep_best(places, key, place):
    """Link to the candidate's own file if there is one, and to a copied file if not."""
    if key not in places or (places[key]["is_copied"] and not place["is_copied"]):
        places[key] = place


def _find_existing(files):
    return [
        {"path": file["path"], "found": LOOKUP[key], "other": []}
        for file in sorted(files, key=_nearest_first)
        for pattern, key in FILES_THAT_EXIST
        if re.fullmatch(pattern, file["path"].lower()) and is_own_code(file["path"])
    ]


def _list_languages(languages):
    """languages is GitHub's answer: the number of bytes written in each language."""
    total = sum(languages.values())
    return [
        {"name": name, "percent": f"{size * 100 / total:.1f}%" if size * 1000 >= total else "under 0.1%"}
        for name, size in sorted(languages.items(), key=lambda item: -item[1])
        if size > 0
    ]


def _list_problems(data, files, skipped):
    problems = []
    if data["languages"] is None:
        problems.append("GitHub's language list could not be read.")
    unread = [file["path"] for file in files if file["found"] is None]
    if unread:
        problems.append(f"We could not read {', '.join(unread)}.")
    if skipped:
        problems.append(
            f"We chose {len(files)} of {len(files) + skipped} dependency and Docker files, and skipped the rest."
        )
    return problems


# Choosing and reading the files


def _nearest_first(file):
    return file["path"].count("/"), file["path"]


def choose_files(files):
    """Return the files to read, nearest the top folder first, and how many we left out."""
    matching = [file for file in files if _reader_for(file["path"]) and is_own_code(file["path"])]
    matching.sort(key=_nearest_first)
    return matching[:MAX_FILES], len(matching[MAX_FILES:])


def _read_files(data, chosen):
    """Return what is in each file. "found" is None when a file could not be read."""
    if not chosen:
        return []
    full_name = data["details"]["full_name"]
    cache_key = f"tech:v2:{full_name.lower()}:{data['commits'][0]['sha']}"
    files = cache.get(cache_key)
    if files is None:
        with ThreadPoolExecutor(max_workers=8) as pool:
            files = list(pool.map(lambda file: _read_file(full_name, file), chosen))
        if all(file["found"] is not None for file in files):  # Otherwise try again next time
            cache.save(cache_key, files)
    return files


def _read_file(full_name, file):
    result = {"path": file["path"], "found": None, "other": []}
    if file["size"] <= MAX_FILE_SIZE:
        try:
            text = github_client.get_file_text(full_name, file["sha"])
            result |= find_in_file(file["path"], text)
        # A broken or unusual file must never stop the report.
        except (AppError, ValueError, TypeError, AttributeError, RecursionError):
            pass
    return result


def find_in_file(path, text):
    """Return "found", the [group, name] items from our list, and "other", the rest."""
    found, other = {}, {}
    for source, name in _reader_for(path)(text):
        items = _look_up(source, name)
        for item in items:
            found[item] = True
        if not items and source not in NOT_PACKAGES and _can_show(name):
            other[(source, name)] = True
    return {"found": [list(item) for item in found], "other": [list(item) for item in other]}


def _look_up(source, name):
    items = LOOKUP.get((source, _normalize(source, name)), [])
    if source == "java":  # Also try the group ID alone
        items = items + LOOKUP.get((source, name.split(":")[0]), [])
    return items


def _can_show(name):
    """Skip names no package could have, such as ones with hidden or broken characters."""
    return 0 < len(name) <= MAX_NAME_LENGTH and name.isprintable()


# One reader for each kind of file. Each returns pairs such as ("python", "fastapi").


def _reader_for(path):
    name = PurePosixPath(path.lower()).name
    return next((reader for pattern, reader in READERS if re.fullmatch(pattern, name)), None)


def _keys(table):
    """Return the keys of a table. Anything else in its place means the file is broken."""
    return list(table.keys()) if table else []


def _python_packages(requirements):
    """['Psycopg[binary]>=3.1  # note'] -> [('python', 'Psycopg')]"""
    pattern = r"\s*([A-Za-z0-9][\w.-]*)(?=$|[\s\[<>=!~;@,(#])"
    matches = [re.match(pattern, line) for line in requirements if isinstance(line, str)]
    return [("python", match[1]) for match in matches if match]


def _read_requirements(text):
    return _python_packages(text.splitlines())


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
        _keys(poetry.get("dependencies")),
        _keys(poetry.get("dev-dependencies")),
        *[_keys(group.get("dependencies")) for group in poetry.get("group", {}).values()],
    ]
    packages = [package for items in lists for package in _python_packages(items)]
    return [package for package in packages if package != ("python", "python")]  # The version of Python


def _read_pipfile(text):
    settings = tomllib.loads(text)
    return _python_packages(_keys(settings.get("packages")) + _keys(settings.get("dev-packages")))


def _read_package_json(text):
    settings = json.loads(text)
    kinds = ["dependencies", "devDependencies", "peerDependencies", "optionalDependencies"]
    return [("npm", name) for kind in kinds for name in _keys(settings.get(kind))]


def _read_composer(text):
    settings = json.loads(text)
    names = _keys(settings.get("require")) + _keys(settings.get("require-dev"))
    return [("php", name) for name in names if "/" in name]  # Others are PHP itself and its extensions


def _read_cargo(text):
    settings = tomllib.loads(text)
    packages = []
    for part in [settings, settings.get("workspace", {}), *settings.get("target", {}).values()]:
        for kind in ("dependencies", "dev-dependencies", "build-dependencies"):
            for name, options in part.get(kind, {}).items():
                options = options if isinstance(options, dict) else {}
                if options.get("workspace"):
                    continue  # Listed in the workspace's own Cargo.toml, with its real name
                packages.append(("rust", str(options.get("package", name))))
    return packages


def _read_go_mod(text):
    packages, in_block = [], False
    for line in text.splitlines():
        code, _, comment = line.partition("//")
        words = code.split()
        if words[:1] == ["require"]:
            words = words[1:]
            if words[:1] == ["("]:
                in_block = True
                continue
        elif not in_block:
            continue
        if words[:1] == [")"]:
            in_block = False
        elif words and comment.strip().split(";")[0] != "indirect":
            packages.append(("go", re.sub(r"/v\d+$", "", words[0].strip('"'))))
    return packages


def _read_pom(text):
    # Plain text search, because parsing XML from strangers needs extra care.
    # dependencyManagement only sets versions, and exclusions are packages left out.
    for tag in ("dependencyManagement", "exclusions"):
        text = _without(text, f"<{tag}>", f"</{tag}>")
    text = _without(text, "<!--", "-->")
    packages = [("build", _tag(block, "groupId")) for block in _between(text, "<parent>", "</parent>")]
    for block in _between(text, "<dependency>", "</dependency>"):
        group, artifact = _tag(block, "groupId"), _tag(block, "artifactId")
        if group and artifact and "${" not in group + artifact:
            packages.append(("java", f"{group}:{artifact}"))
    return packages


def _tag(block, tag):
    return next(iter(_between(block, f"<{tag}>", f"</{tag}>")), "").strip()


def _read_gradle(text):
    text = _without(text, "/*", "*/")
    text = re.sub(r"(?<!:)//.*", "", text)  # A comment, but not the // in https://
    packages = [("build", name) for name in re.findall(r"""\bid[ (]{1,2}['"]([\w.-]+)['"]""", text)]
    for line in _gradle_dependencies(text).splitlines():
        line = re.split(r"\bexclude\b", line)[0]  # Packages left out
        names = re.findall(r"""['"]([\w.-]+:[\w.-]+)(?::[^'"]*)?['"]""", line)  # 'group:name:1.0'
        names += [  # group: 'x', name: 'y'
            f"{group}:{name}"
            for group, name in re.findall(
                r"""\bgroup\s?[:=]\s?['"]([\w.-]+)['"]\s?,\s?name\s?[:=]\s?['"]([\w.-]+)['"]""", line
            )
        ]
        packages += [("java", name) for name in names]
    return packages


def _gradle_dependencies(text):
    """Return only what is inside the dependencies { } blocks."""
    inside, depth = [], 0
    for piece in re.split(r"(\bdependencies\s?\{|[{}])", text):
        if depth == 0:
            depth = int(piece.startswith("dependencies") and piece.endswith("{"))
        elif piece == "}":
            depth -= 1
            inside.append("\n" if depth == 0 else piece)
        else:
            depth += piece.endswith("{")
            inside.append(piece)
    return "".join(inside)


def _read_gemfile(text):
    names = re.findall(r"""^[ \t]*gem[ \t(]{1,4}['"]([\w.-]+)['"]""", text, re.MULTILINE)
    return [("ruby", name) for name in names]


def _read_csproj(text):
    text = _without(text, "<!--", "-->")
    names = re.findall(r"""<PackageReference\s[^<>]{0,500}?\bInclude\s?=\s?["']([^"'<>]+)["']""", text)
    builds = re.findall(r"""<Project\s[^<>]{0,500}?\bSdk\s?=\s?["']([^"'<>/]+)""", text)
    builds += re.findall(r"""<FrameworkReference\s[^<>]{0,500}?\bInclude\s?=\s?["']([^"'<>]+)["']""", text)
    return [("dotnet", name.strip()) for name in names] + [("build", name) for name in builds]


def _read_pubspec(text):
    """Read the names one level below dependencies and dev_dependencies."""
    packages, in_section, indent = [], False, None
    for line in text.splitlines():
        code = line.split("#")[0].rstrip()
        if not code.strip():
            continue
        depth = len(code) - len(code.lstrip())
        if depth == 0:
            in_section, indent = code in ("dependencies:", "dev_dependencies:"), None
        elif in_section:
            indent = indent or depth
            match = re.match(r"\s+([\w]+):", code)
            if depth == indent and match:  # Deeper lines are options, such as a version
                packages.append(("dart", match[1]))
    return packages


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
    (r"pipfile", _read_pipfile),
    (r"package\.json", _read_package_json),
    (r"composer\.json", _read_composer),
    (r"cargo\.toml", _read_cargo),
    (r"go\.mod", _read_go_mod),
    (r"pom\.xml", _read_pom),
    (r"build\.gradle(\.kts)?", _read_gradle),
    (r"gemfile", _read_gemfile),
    (r".+\.csproj", _read_csproj),
    (r"pubspec\.yaml", _read_pubspec),
    (r"dockerfile(\..+)?", _read_dockerfile),
    (r"(docker-)?compose(\..+)?\.ya?ml", _read_compose),
]


def _between(text, start, end):
    """Return each piece of text between start and end."""
    return [part.split(end, 1)[0] for part in text.split(start)[1:] if end in part]


def _without(text, start, end):
    first, *parts = text.split(start)
    return first + "".join(part.split(end, 1)[1] for part in parts if end in part)
