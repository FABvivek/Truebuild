"""Settings, read from environment variables or the .env file."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    github_token: str = ""
    database_url: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""
    app_url: str = ""


settings = Settings()
