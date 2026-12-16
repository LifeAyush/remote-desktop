from functools import lru_cache
from typing import List, Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,  # a rejected token must not end up in the logs
    )

    # Every API call and terminal session must present this token. There is
    # no default: anything that can reach the Docker socket is root on the host.
    API_TOKEN: str = Field(min_length=8)

    # "docker" talks to the Docker socket. "demo" serves an in-memory set of
    # fake containers, for tests and for trying the UI without Docker.
    RUNTIME: Literal["docker", "demo"] = "docker"

    # Other origins that may call the API or open a terminal (local dev).
    # Same-origin requests, as behind the bundled nginx, need no entry.
    ALLOWED_ORIGINS: List[str] = ["http://localhost:3000"]

    # Host ports for new containers are bound to this address.
    PUBLISH_HOST: str = "127.0.0.1"

    # JSON-lines audit file for destructive actions. Empty means stdout.
    AUDIT_LOG_PATH: str = ""

    # Failed token attempts per client IP: after AUTH_MAX_FAILURES inside
    # AUTH_FAILURE_WINDOW seconds the client gets 429 until the window passes.
    # 0 disables the limit.
    AUTH_MAX_FAILURES: int = Field(default=5, ge=0)
    AUTH_FAILURE_WINDOW: float = Field(default=60.0, gt=0)

    STATS_INTERVAL: float = 2.0
    PROCESS_LIMIT: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
