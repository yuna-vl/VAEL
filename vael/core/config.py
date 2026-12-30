"""Application configuration loaded from environment / .env."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Vael Phase 1 settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql://vael:vael@127.0.0.1:5432/vael"
    vael_owner_username: str = "owner"
    vael_owner_password: str = ""
    vael_secret_key: str = ""
    vael_cookie_secure: bool = False
    vael_session_ttl_seconds: int = 7 * 24 * 60 * 60


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
