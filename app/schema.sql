-- Safe to run more than once: existing tables are left alone.

-- Signed-in visitors. We store a hash of the session token, never the token itself.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash   TEXT PRIMARY KEY,
    github_login TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at   TIMESTAMPTZ NOT NULL
);

-- Added later. Written this way so older sessions tables get them too.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS selected_repos JSONB NOT NULL DEFAULT '[]';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS public_repo_count INTEGER NOT NULL DEFAULT 0;
-- We never store GitHub access tokens. This removes the column an early version had.
ALTER TABLE sessions DROP COLUMN IF EXISTS access_token;

-- Keys waiting to be found in a GitHub bio. Each belongs to one browser and one username.
CREATE TABLE IF NOT EXISTS key_checks (
    browser_hash TEXT PRIMARY KEY,
    github_login TEXT NOT NULL,
    key          TEXT NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    expires_at   TIMESTAMPTZ NOT NULL
);

-- Saved GitHub API responses, so we make fewer requests.
CREATE TABLE IF NOT EXISTS github_cache (
    cache_key  TEXT PRIMARY KEY,
    data       JSONB NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL
);

-- Finished skill profiles that recruiters open through a share link.
CREATE TABLE IF NOT EXISTS recruiter_profiles (
    share_id     TEXT PRIMARY KEY,
    github_login TEXT NOT NULL,
    profile      JSONB NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at   TIMESTAMPTZ NOT NULL
);
