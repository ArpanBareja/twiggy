"""Application settings, read from environment variables (and backend/.env)."""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    database_url: str = f"sqlite:///{(BACKEND_DIR / 'twiggy.db').as_posix()}"
    jwt_secret: str = "dev-only-secret-change-me-in-production-0123456789"
    jwt_ttl_hours: int = 24

    # Order simulator: elapsed minutes are multiplied by this factor.
    sim_speed: float = 1.0

    data_dir: Path = REPO_DIR / "twiggy_genie_v1"
    # The built web app. Served at / when it exists.
    web_dir: Path = REPO_DIR / "frontend" / "dist"
    public_base_url: str = "http://localhost:8000"
    eval_token_rate_limit: str = "120/minute"

    # is_open=false always blocks orders; this switches the IST opening-hours check on or off.
    enforce_opening_hours: bool = True

    # A confirmation id from preview_order is valid for this long.
    confirmation_ttl_minutes: int = 5
    # Orders above this total need a second, explicit acknowledgement.
    high_value_threshold: int = 2000
    max_item_quantity: int = 20

    # Genie agent: OpenAI Responses API.
    openai_api_key: str = ""
    genie_model: str = "gpt-6-luna"
    genie_reasoning_effort: str = "low"
    genie_max_steps: int = 12
    chat_rate_limit: str = "20/minute"
    # Genie reaches our own MCP server over HTTP, like any outside client. PORT is set by the host.
    port: int = 8000
    mcp_internal_url: str = ""

    @property
    def genie_mcp_url(self) -> str:
        return self.mcp_internal_url or f"http://127.0.0.1:{self.port}/mcp"

    @field_validator("database_url")
    @classmethod
    def _normalise_db_url(cls, v: str) -> str:
        # Neon / Render give postgres:// or postgresql:// URLs; use the psycopg 3 driver.
        if v.startswith("postgres://"):
            v = "postgresql://" + v[len("postgres://") :]
        if v.startswith("postgresql://"):
            v = "postgresql+psycopg://" + v[len("postgresql://") :]
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
