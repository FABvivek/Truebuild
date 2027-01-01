"""Calls to GitHub. Every failure becomes an AppError with a clear message.

To try it: python -m app.github_client OWNER/REPO CANDIDATE
"""

import base64
import math
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar, DefaultCookiePolicy

import httpx

from app import cache
from app.code_lines import NOTEBOOK, count_notebook_lines
from app.config import settings
from app.errors import AppError
from app.samples import SAMPLES

MAX_REPOS = 100  # The most GitHub returns in one page
MAX_COMMITS = 200
MAX_README_LENGTH = 20_000
COMMITS_PER_PAGE = 50
MAX_COMMITS_WITH_FILES = 50
MAX_NOTEBOOKS = 10
MAX_NOTEBOOK_SIZE = 10_000_000  # Bytes. Saved charts can make them large
MAX_FILES_PER_COMMIT = 300  # The most GitHub returns in one page

# One shared client, so that many requests can reuse the same connections.
# It retries when a connection cannot be opened. It never keeps cookies, because
# requests for different visitors share it.
http = httpx.Client(
    transport=httpx.HTTPTransport(retries=2),
    cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
)


class NotFound(AppError):
    pass


class PrivateRepo(AppError):
    pass


class RateLimited(AppError):
    pass


def _send(method, url, timeout=10, **options):
    try:
        response = http.request(method, url, timeout=timeout, **options)
    except httpx.TimeoutException:
        raise AppError("GitHub took too long to answer. Please try again.", 504)
    except httpx.RequestError:
        raise AppError("We could not reach GitHub. Please try again.", 502)

    if response.status_code == 401:
        raise AppError("GitHub did not accept this server's access. Please try again later.", 503)
    if response.status_code == 404:
        raise NotFound("GitHub could not find that page or user.", 404)
    if _is_rate_limited(response):
        raise _rate_limit_error(response.headers)
    if response.status_code != 200:
        raise AppError(f"GitHub returned an error ({response.status_code}). Please try again.", 502)

    try:
        return response.json()
    except ValueError:
        raise AppError("GitHub sent an answer we could not read. Please try again.", 502)


def _is_rate_limited(response):
    if response.status_code == 429:
        return True
    return response.status_code == 403 and (
        response.headers.get("x-ratelimit-remaining") == "0"
        or "retry-after" in response.headers
        or "rate limit" in response.text.lower()
    )


def _rate_limit_error(headers):
    """Say how long to wait, if GitHub told us."""
    wait = "later"
    try:
        if "retry-after" in headers:
            seconds = int(headers["retry-after"])
        else:
            seconds = int(headers["x-ratelimit-reset"]) - time.time()
        wait = f"in about {max(1, math.ceil(seconds / 60))} min"
    except (KeyError, ValueError):
        pass
    return RateLimited(f"GitHub's request limit was reached. Please try again {wait}.", 503)


def _headers(token=None):
    """Use the server's token, unless another one is given."""
    token = token or settings.github_token
    if not token:
        raise AppError("This server is missing its GITHUB_TOKEN setting.", 503)
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _api_get(path, params=None, token=None):
    return _send(
        "GET",
        f"https://api.github.com{path}",
        headers=_headers(token),
        params=params,
        follow_redirects=True,  # GitHub redirects renamed repos
    )


def get_signed_in_user(code, redirect_uri):
    """Swap GitHub's one-time code for the login name of the person signing in.

    The access token exists only inside this function. We never return, store or log it.
    """
    try:
        data = _send(
            "POST",
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
    except NotFound:
        raise AppError("GitHub sign-in is not set up correctly on this server.", 503)
    # GitHub answers 200 even when the code is wrong or expired.
    if "access_token" not in data:
        raise AppError("GitHub did not complete the sign-in. Please try again.")
    user = _api_get("/user", token=data["access_token"])
    return {"login": user["login"], "public_repos": user["public_repos"]}


def get_profile(login):
    """Read a profile straight from GitHub. Never cache this: the bio must be current."""
    try:
        profile = _api_get(f"/users/{login}")
    except NotFound:
        raise AppError(f"GitHub has no profile called {login}. Check your profile link.", 404)
    return {
        "login": profile["login"],
        "bio": profile["bio"] or "",
        "public_repos": profile["public_repos"],
    }


def get_public_repos(login):
    """Return the user's own public repos, most recently updated first."""
    repos = _api_get(
        f"/users/{login}/repos",
        {"type": "owner", "sort": "pushed", "per_page": MAX_REPOS},
    )
    return [
        {
            "full_name": repo["full_name"],
            "name": repo["name"],
            "url": repo["html_url"],
            "description": repo["description"],
            "language": repo["language"],
            "fork": repo["fork"],
            "updated": (repo["pushed_at"] or "")[:10],
        }
        for repo in repos
        if not repo["private"]
    ]


# Everything we need to know about one repo


def get_repo_data(full_name, login):
    """Read a repo for a real user. Only commits linked to their GitHub login are theirs.

    We never match real users by email: anyone can put any email in a commit.
    """

    def is_candidate(commit):
        author = commit["author_login"]  # None when no GitHub account is linked
        return author is not None and author.lower() == login.lower()

    return _read_repo(full_name, f"login:{login.lower()}", is_candidate)


def get_sample_data(sample_id):
    """Read the repo of one of our two fixed samples, matching commits by exact email.

    This takes a sample's ID, not an email, so it cannot be used for anyone else.
    """
    sample = SAMPLES[sample_id]

    def is_candidate(commit):
        return commit["author_email"] == sample["email"]

    return _read_repo(sample["repo"], f"sample:{sample_id}", is_candidate)


def _read_repo(full_name, candidate_key, is_candidate):
    """Return a repo's details, files and commits, from our cache if it is fresh.

    A commit's "files" is None when we did not fetch it, which is not the same as
    an empty list. "warnings" says what is missing, so it is never shown as checked.
    """
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", full_name):
        raise NotFound(f"{full_name} is not a valid repository name.", 404)

    # Each candidate has their own copy, because it marks which commits are theirs.
    # Raise the version when the saved data changes shape, so old results are not used.
    cache_key = f"repo:v7:{full_name.lower()}:{candidate_key}"
    data = cache.get(cache_key)
    if data is None:
        data, complete = _fetch_repo_data(full_name, is_candidate)
        if complete:  # Do not save a result with failed requests: try them again next time
            cache.save(cache_key, data)
    return data


def _fetch_repo_data(full_name, is_candidate):
    details = _get_details(full_name)
    full_name = details["full_name"]  # The new name, if the repo was renamed
    warnings = []

    commits, total_commits, tree_sha = _get_commits(full_name)
    if total_commits > len(commits):
        warnings.append(f"Only the newest {len(commits)} of {total_commits} commits were read.")

    files, readme, languages = [], None, {}
    if tree_sha:  # An empty repo has no tree
        files, truncated = _get_files(full_name, tree_sha)
        if truncated:
            warnings.append("This repository is too large for GitHub to list every file.")
        readme = _get_readme(full_name)
        languages = _get_languages(full_name)

    for commit in commits:
        commit["by_candidate"] = is_candidate(commit)

    # Merge commits repeat changes from other commits, so we skip them.
    chosen = [
        commit for commit in commits if commit["by_candidate"] and not commit["is_merge"]
    ][:MAX_COMMITS_WITH_FILES]
    failed = _add_changed_files(full_name, chosen)
    if failed:
        warnings.append(f"Changed files could not be read for {failed} of {len(chosen)} commits.")
    if any(len(commit["files"] or []) >= MAX_FILES_PER_COMMIT for commit in chosen):
        warnings.append(f"Only the first {MAX_FILES_PER_COMMIT} files of very large commits were read.")

    notebooks, all_notebooks_read = _get_notebooks(full_name, files, chosen)

    data = {
        "details": details,
        "is_empty": tree_sha is None,
        "files": files,
        "readme": readme,
        "languages": languages,
        "notebooks": notebooks,
        "commits": commits,
        "total_commits": total_commits,
        "warnings": warnings,
    }
    return data, failed == 0 and languages is not None and all_notebooks_read


def _get_details(full_name):
    try:
        repo = _api_get(f"/repos/{full_name}")
    except NotFound:
        # GitHub gives the same answer for both, so that it does not reveal private repos.
        raise NotFound(f"We could not find {full_name}. It may be private, renamed or deleted.", 404)
    if repo["private"]:
        raise PrivateRepo(f"{full_name} is private. We only read public repositories.", 403)

    parent = repo.get("parent")  # Only forks have one
    return {
        "full_name": repo["full_name"],
        "url": repo["html_url"],
        "description": repo["description"],
        "language": repo["language"],
        "stars": repo["stargazers_count"],
        "created_at": repo["created_at"],
        "updated_at": repo["updated_at"],  # Any change, such as a new star or description
        "pushed_at": repo["pushed_at"],  # The last time code was pushed
        "is_fork": repo["fork"],
        "parent": parent
        and {
            "full_name": parent["full_name"],
            "url": parent["html_url"],
            "created_at": parent["created_at"],
            "stars": parent["stargazers_count"],
            "updated": (parent["pushed_at"] or "")[:10],
        },
    }


def _get_files(full_name, tree_sha):
    """Return every file with its blob SHA. Identical files have identical SHAs."""
    tree = _api_get(f"/repos/{full_name}/git/trees/{tree_sha}", {"recursive": "1"})
    files = [
        {"path": item["path"], "sha": item["sha"], "size": item.get("size", 0)}
        for item in tree["tree"]
        if item["type"] == "blob"  # Leave out folders and submodules
    ]
    return files, tree["truncated"]


def _get_readme(full_name):
    """Return the README's path and text, or None if there is none."""
    try:
        answer = _api_get(f"/repos/{full_name}/readme")
    except NotFound:
        return None
    return {"path": answer["path"], "text": _decode(answer["content"])[:MAX_README_LENGTH]}


def _decode(content):
    """Turn GitHub's base64 content into text."""
    raw = base64.b64decode(content)
    # PowerShell often saves files such as requirements.txt as UTF-16.
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(encoding, errors="replace").replace("\x00", "")  # Postgres cannot store NUL


def _get_notebooks(full_name, files, commits):
    """Return the lines of code in each notebook these commits changed, as it is now.

    We save only the number, or None if a notebook could not be read. The second value
    is False if a request failed, so that we try again next time.
    """
    changed = {file["path"] for commit in commits for file in commit["files"] or []}
    notebooks = [
        file for file in files if file["path"] in changed and file["path"].lower().endswith(NOTEBOOK)
    ]
    counts, all_read = {}, True
    for file in notebooks[:MAX_NOTEBOOKS]:
        counts[file["path"]] = None
        if file["size"] > MAX_NOTEBOOK_SIZE:
            continue
        try:
            counts[file["path"]] = count_notebook_lines(get_file_text(full_name, file["sha"]))
        except AppError:
            all_read = False
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            pass  # Not a valid notebook
    return counts, all_read


def _get_languages(full_name):
    """Return the bytes in each language, or None if it failed. The report works without it."""
    try:
        return _api_get(f"/repos/{full_name}/languages")
    except AppError:
        return None


def get_file_text(full_name, sha):
    """Return the text of one file, found by its blob SHA."""
    return _decode(_api_get(f"/repos/{full_name}/git/blobs/{sha}")["content"])


def get_newest_files(full_name):
    """Return the files on a repo's default branch, and whether the list was cut short."""
    return _get_files(full_name, "HEAD")


def search_older_repos(name, created_before):
    """Return repos with a similar name that were created before the given time."""
    answer = _api_get(
        "/search/repositories",
        {"q": f"{name} in:name created:<{created_before}", "per_page": 10},
    )
    return [
        {
            "full_name": repo["full_name"],
            "url": repo["html_url"],
            "created_at": repo["created_at"],
            "stars": repo["stargazers_count"],
            "updated": (repo["pushed_at"] or "")[:10],
        }
        for repo in answer["items"]
        if repo["size"] > 0  # Leave out empty repos
    ]


COMMITS_QUERY = """
query($owner: String!, $name: String!, $count: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef {
      target {
        ... on Commit {
          tree { oid }
          history(first: $count, after: $after) {
            totalCount
            pageInfo { hasNextPage endCursor }
            nodes {
              oid
              url
              messageHeadline
              authoredDate
              committedDate
              additions
              parents { totalCount }
              author { email user { login } }
            }
          }
        }
      }
    }
  }
}
"""


def _get_commits(full_name):
    """Return the newest commits, the total number, and the SHA of the newest file tree."""
    owner, name = full_name.split("/")
    commits, total, tree_sha, after = [], 0, None, None

    while len(commits) < MAX_COMMITS:
        variables = {"owner": owner, "name": name, "count": COMMITS_PER_PAGE, "after": after}
        branch = _graphql(COMMITS_QUERY, variables)["repository"]["defaultBranchRef"]
        if branch is None:  # No commits yet: the repo is empty
            break
        history = branch["target"]["history"]
        total = history["totalCount"]
        tree_sha = tree_sha or branch["target"]["tree"]["oid"]
        commits += [_read_commit(node) for node in history["nodes"]]
        if not history["pageInfo"]["hasNextPage"]:
            break
        after = history["pageInfo"]["endCursor"]

    return commits, total, tree_sha


def _read_commit(node):
    author = node["author"] or {}
    user = author.get("user") or {}  # Missing when the email matches no GitHub account
    return {
        "sha": node["oid"],
        "url": node["url"],
        "message": node["messageHeadline"],  # The first line only
        "author_login": user.get("login"),
        "author_email": author.get("email"),
        "authored_at": node["authoredDate"],
        "committed_at": node["committedDate"],
        "lines_added": node["additions"],
        "is_merge": node["parents"]["totalCount"] > 1,
        "files": None,
    }


def _graphql(query, variables):
    answer = _send(
        "POST",
        "https://api.github.com/graphql",
        timeout=20,  # Counting added lines can be slow
        headers=_headers(),
        json={"query": query, "variables": variables},
    )
    # GraphQL answers 200 even when something went wrong.
    errors = answer.get("errors") or []
    if any(error.get("type") == "RATE_LIMITED" for error in errors):
        raise _rate_limit_error({})
    if errors or not (answer.get("data") or {}).get("repository"):
        raise AppError("GitHub could not read this repository's commits. Please try again.", 502)
    return answer["data"]


def _add_changed_files(full_name, commits):
    """Fill in "files" for these commits, 8 at a time. Return how many failed."""
    limit_reached = threading.Event()

    def add_files(commit):
        if limit_reached.is_set():
            return  # More requests would only be refused
        try:
            answer = _api_get(f"/repos/{full_name}/commits/{commit['sha']}")
        except RateLimited:
            limit_reached.set()
        except AppError:
            pass  # Leaves "files" as None, which we count below
        else:
            commit["files"] = [_read_changed_file(file) for file in answer.get("files", [])]

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(add_files, commits))
    return sum(commit["files"] is None for commit in commits)


def _read_changed_file(file):
    return {
        "path": file["filename"],
        "sha": file["sha"],
        "status": file["status"],
        "lines_added": file["additions"],
        "patch": file.get("patch"),  # GitHub leaves it out for binary and very large files
    }


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python -m app.github_client OWNER/REPO CANDIDATE")
    try:
        result = get_repo_data(sys.argv[1], sys.argv[2])
    except AppError as error:
        raise SystemExit(error.message)
    repo = result["details"]
    own = [commit for commit in result["commits"] if commit["by_candidate"]]
    print(f"Repo:            {repo['full_name']}")
    print(f"Stars:           {repo['stars']}")
    print(f"Last push:       {repo['pushed_at']}")
    print(f"Fork of:         {repo['parent']['full_name'] if repo['parent'] else 'not a fork'}")
    print(f"Empty:           {result['is_empty']}")
    print(f"Files:           {len(result['files'])}")
    print(f"Commits read:    {len(result['commits'])} of {result['total_commits']}")
    print(f"By {sys.argv[2]}: {len(own)}, adding {sum(c['lines_added'] for c in own)} lines")
    print(f"With patches:    {sum(c['files'] is not None for c in own)}")
    print(f"Warnings:        {result['warnings'] or 'none'}")
