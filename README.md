# TrueBuild

Turns a candidate's real GitHub work into a skill profile a recruiter can check in under 2 minutes.

**Status:** in development. Signing in with GitHub (or with a key in your GitHub bio as a backup), choosing repositories and seeing what we read from them work. So do the two sample candidates, and the skill report that opens through a share link.

## Setup (Windows PowerShell)

Needs Python 3.11 or newer.

```powershell
git clone https://github.com/FABvivek/Truebuild.git
cd Truebuild
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
.venv\Scripts\python -m uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. The home page works without a GitHub token or a database. Add both settings to `.env` when you have them.

### Database (Neon Postgres)

1. Create a project on [Neon](https://neon.com) and open **Connect**.
2. Turn on **Connection pooling** and copy the connection string. Its host name contains `-pooler`.
3. Put it in `.env` as `DATABASE_URL`.
4. Create the tables. This is safe to run more than once, and needs running again whenever `app/schema.sql` changes:

```powershell
.venv\Scripts\python -m app.db
```

`/health` then shows `"database": "ok"`.

| Table | What it stores |
|---|---|
| `sessions` | Signed-in visitors: a hash of the session token, the username, the number of public repositories and the chosen repositories |
| `key_checks` | Keys waiting to be found in a GitHub bio |
| `github_cache` | Saved GitHub API responses |
| `recruiter_profiles` | Finished skill reports that recruiters open by link, kept for 30 days |

### GitHub token

Create a fine-grained token under **Settings > Developer settings > Personal access tokens**, with read-only access to public repositories and nothing else. Put it in `.env` as `GITHUB_TOKEN`. Both ways of signing in need it.

### GitHub sign-in

1. On GitHub, open **Settings > Developer settings > OAuth Apps > New OAuth App**.
2. Set the homepage URL to `http://127.0.0.1:8000` and the callback URL to `http://127.0.0.1:8000/auth/callback`.
3. Put the client ID and a new client secret in `.env` as `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`.
4. Set `APP_URL=http://127.0.0.1:8000`, and open the site at that exact address. Using `localhost` makes sign-in fail.

### Tests

```powershell
.venv\Scripts\python -m pytest
```

The tests that need a database are skipped unless `TEST_DATABASE_URL` points to a Postgres database kept for testing. Do not use the live one.

## How sign-in works

**Sign in with GitHub** uses the OAuth web flow with a state check and no scopes. The server uses the access token once, to read the login name and number of public repositories, then discards it. It is never stored or logged. The browser gets a random session token in an HttpOnly cookie, and the database keeps only its hash.

**Backup: a key in your GitHub bio.** If sign-in fails, the page also offers `/verify/start`:

1. The visitor pastes their GitHub profile link and gets a random key, such as `TB-7K2M9QXA`. It works only for that browser and profile, and expires in 15 minutes.
2. They paste it into their GitHub bio and click **Check my profile**.
3. The server reads the profile from the GitHub API, without using a cache, and looks for the exact key. They get up to 10 checks.

Both ways show that the visitor controls the GitHub account. They do not show who wrote the code.

## What we read from GitHub

`app/github_client.py` reads one public repository with the server's `GITHUB_TOKEN`: its details, stars, dates, fork parent, every file with its blob SHA, and the newest 200 commits. For up to 50 of the candidate's own commits, it also reads the changed files and patches. Results are saved in `github_cache` for 1 hour.

After someone saves their picks, `/work` shows a report for each repository, with these facts at the end. Two repositories are never averaged. Each one loads separately, because a busy one can take many seconds. Email addresses are never shown. To read a repository from the command line:

```powershell
.venv\Scripts\python -m app.github_client OWNER/REPO CANDIDATE
```

## Authenticity checks

`app/authenticity.py` runs four checks. Each returns a level, a plain reason and a link to the evidence.

| Check | Red | Amber |
|---|---|---|
| Copied files | 50% or more of files match an older repository | 20-49% match |
| Fork | A fork where the candidate made fewer than 3 commits | A fork with 3 or more of their commits |
| Code dump | - | One commit added over 80% of the lines, in a repository with over 200 |
| Commit share | - | The candidate made under 30% of the commits |

- **Code dump** leaves out merge commits. For the candidate's own commits, it also leaves out lock, generated and library files, so a big lock file alone is not flagged.
- **Commit share** leaves out merge commits. If commits not linked to any GitHub account could change the result, it says "not completed" instead of guessing.
- These two and the fork check only look at the newest 200 commits, and say so when there are more.

A flag is a reason to look closer, not proof of anything.

### How copied files are found

1. It collects possible originals: the fork parent, and repositories found by a GitHub search for the same name. It keeps only repositories created earlier by someone else, and compares up to 5.
2. It leaves out empty, licence, lock, generated and library files.
3. It compares the rest by Git blob SHA, which is the same whenever two files have identical contents.
4. It returns the percentage of matching files, each matching pair, and the repository with the most matches. If several match equally, it prefers the fork parent, then the oldest.

| Other results | Meaning |
|---|---|
| Green | Under 20% of files match |
| Not completed | Part of the check failed, so we cannot call it green |
| Too small | Fewer than 3 files to compare |

To try it: `.venv\Scripts\python -m app.authenticity aman` (or `neha`, or `OWNER/REPO`).

## Score and status

`app/scoring.py` gives each repository one project score out of 100, for the candidate's own work. It works the same way for every programming language. Two repositories get two scores, which are never averaged.

| Part | Points | Rule |
|---|---|---|
| Own files | 50 | 10 for each code file where the candidate wrote at least 10 meaningful lines |
| Work over time | 25 | 5 for each active day: at least 10 meaningful lines that day, added up over all commits |
| Quality | 25 | Tests 10, README with setup steps 5, dependency file 5, CI 5 |

- **Only the candidate's own work counts.** Files matching an older repository earn nothing, and neither does a README, test or CI file that the candidate never changed.
- **Code files** are recognised by their extension. The list is in `app/code_lines.py`: Python, JavaScript, TypeScript, Java, Kotlin, C, C++, C#, Go, Rust, PHP, Ruby, Swift, Dart, Scala, R, Lua, Elixir, Haskell, Shell, SQL, HTML, CSS, Vue, Svelte, Arduino, MATLAB, Solidity, Verilog, VHDL and a few more. Docs, config, data, generated and library files do not count.
- **Comments** are left out using the rules of each language. If we do not know a language's comments, only blank lines are left out.
- **Jupyter notebooks** count by the code cells in the current file, never the outputs. Each day the candidate committed to such a notebook is an active day.
- **Tests, dependency files and setup commands** are recognised for the common languages, including tests written inside Rust files.
- **Meaningful lines** are added or rewritten lines of code. Blank lines, comments, docstrings, whitespace-only changes, docs and config do not count.
- **Small commits are never flagged.** They add up over the day.

The first status that fits is used, and always comes with a reason:

| Status | Rule |
|---|---|
| Flagged: copied or suspicious work | One red flag or two amber flags, whatever the score |
| No code to score | The repository has no code files. It gets no number |
| Strong evidence | 65 or more |
| Needs attention | 35-64 |
| Flagged: too little evidence | Below 35 |

To try it: `.venv\Scripts\python -m app.scoring neha` (or `aman`, or `OWNER/REPO`).

## Tech stack

`app/tech_stack.py` lists the languages, frameworks, databases and tools found in a repository. It is information only: it is worked out after the score, and never changes the score, status or flags.

- **Languages** and their percentages come from GitHub's languages API.
- **Everything else** comes from files that list packages: `requirements*.txt`, `pyproject.toml`, `Pipfile`, `package.json`, `composer.json`, `Cargo.toml`, `go.mod`, `pom.xml`, `build.gradle(.kts)`, `Gemfile`, `*.csproj`, `pubspec.yaml`, `Dockerfile` and Docker Compose files.
- GitHub Actions and Terraform are found from file names alone.
- Files can be in subfolders, but not in library or generated folders. We read at most 12, nearest the top folder first, and say when some were skipped.
- **Packages in our fixed list** are shown by name and group, and must match exactly. Up to 40 others are shown under "Other packages", exactly as written in the file.
- Files are read as text, and nothing from a repository is ever run.
- Each item links to the file where we found it. If that file matches the earlier repository, the item says "From a copied file".
- If something could not be read, the page says the list may be incomplete.

## Skill report and share link

`/work` and the sample pages show the report for each chosen repository: result, authenticity checks, project score with GitHub's languages beside it, tech stack and repo facts. `app/reports.py` builds it from the checks and the score.

**Create a share link** saves the same report in `recruiter_profiles` under a random ID, and opens it at `/p/SHARE-ID`. Recruiters need no account, and opening a report makes no calls to GitHub.

- **Evidence:** every point and flag links to a file, commit or repository on GitHub. Links to the candidate's files point to the version we read.
- **Choice of repositories:** the report says how many of their public repositories the candidate chose, and that the others were not checked.
- **Stars** show popularity, not skill, and `score_repo` never uses them. A count of 0 is hidden, except next to the earlier repository that files match.
- **Last updated** is the date code was last pushed. GitHub's own "updated" date also changes when someone adds a star.
- **A report is a snapshot.** It does not change when the repository does.

`/compare` shows Aman's and Neha's real results on one page. A sample's report is reused for an hour, so that visitors do not each start a new check.

## Sample candidates

Aman and Neha are made-up people. `/samples/aman` and `/samples/neha` need no sign-in, and read these demo repositories live, using the same code and pages as real users:

| Sample | Repository | Commits matched by |
|---|---|---|
| Aman | `truebuild-demo/fastapi-realworld-example-app` | `aman@example.com` |
| Neha | `truebuild-demo/expense-notes` | `neha@example.com` |

The list is in `app/samples.py`. Real users are always matched by GitHub login, never by email.

## Deploy on Vercel

1. Import the GitHub repo in Vercel. It finds the FastAPI app in `app/main.py`, so no start command is needed.
2. Create a second GitHub OAuth app for the live site, with the callback URL `https://YOUR-SITE/auth/callback`.
3. Add the environment variables `DATABASE_URL` (the pooled string), `GITHUB_TOKEN`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` and `APP_URL` (`https://YOUR-SITE`).
4. Deploy, then open `/health`.

Local files do not persist on Vercel, so sessions, cached data and results belong in Postgres, never in memory or local files.

## Known limits

- Anyone with a share link can open the report until it expires after 30 days. The candidate cannot delete it earlier yet.
- The tech stack shows what a project lists, not what its code uses. Technologies added without a dependency file are missed. So are indirect dependencies, Gradle version catalogs (`libs.versions.toml`) and packages added only through a Maven parent.
- A GitHub search picks which earlier repositories we compare, preferring the same name and then more stars, because popular projects are copied more often. This uses the stars of the other repositories, never the candidate's.
- The samples match commits by author email, because their demo commits are not linked to GitHub accounts. Emails can be faked, so this is used only for the two fixed samples, and both pages say "ownership not verified".
- Only the 100 most recently updated repositories are listed, and only ones the user owns, not their organisations'.
- The limit of 10 bio key checks is per browser. Clearing cookies gets around it, so it prevents accidents rather than deliberate abuse of our GitHub request limit.
- Only the newest 200 commits on the default branch are read, so older work is not counted. The result says when this happens.
- Commits are matched to the candidate by GitHub username. Commits made with an email that is not linked to their account are not counted as theirs.
- Merge commits are listed, but their files are not read.
- Saved GitHub results include commit authors' public email addresses. They are ignored after 1 hour, and deleted the next time a result is saved.
- The copied files check finds only exact copies. Editing a file, even by one character, hides the match.
- It can miss an original that has a different name, is not among the 5 repositories compared, or has changed its files since. Private repositories and other sites are not searched.
- The score measures how much evidence we can see, not code quality or talent. The thresholds are our own judgement and have not been tested against hiring results.
- Only the newest 50 of the candidate's commits are read for the score. Very large file changes are not shown by GitHub, so they earn nothing. The result says when this happens.
- A notebook's score uses all the code in it now, even if someone else wrote part of it, and its active days include days when only the outputs changed. At most 10 notebooks are read.
- A language whose file extension is not in our list is not scored.
- HTML and CSS count as code, so a page exported from a design tool can earn points.
- Commit dates come from Git and can be changed by the author. Days are counted in UTC.
- A match does not say why files are the same. Forks, shared templates and work moved between accounts also match, so a person should always look.
- If the database is down, the home page still loads, but features that need saved data will not work.
- Sessions last 24 hours. Expired ones are deleted the next time someone signs in.

## Stack

FastAPI, Jinja2, httpx, and Postgres on Neon through psycopg. HTMX 2 loads the results page; its file is kept in `app/static/htmx.min.js` (0BSD licence). The fonts Instrument Serif, DM Sans and JetBrains Mono are kept in `app/static/fonts` with their licences (SIL Open Font License), so pages load nothing from other sites.

## AI tools used

- Claude Code: planning before the event, and help writing codes.
