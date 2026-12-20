"""Runtime settings, read from environment variables (.env in Docker)."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://quantedge:change-me@localhost:5432/quantedge"
    redis_url: str = "redis://localhost:6379/0"

    fyers_client_id: str = ""
    fyers_secret_key: SecretStr = SecretStr("")
    fyers_redirect_uri: str = "http://127.0.0.1:8000/api/v1/broker/fyers/callback"
    token_encryption_key: SecretStr = SecretStr("")

    app_timezone: str = "Asia/Kolkata"
    data_dir: Path = Field(default=Path("./data"))
    log_level: str = "INFO"

    # V1 is paper-only. There is deliberately no setting that enables live orders.
    mode: str = "PAPER"

    @property
    def raw_archive_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def symbols_dir(self) -> Path:
        return self.data_dir / "symbols"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"


@lru_cache
def get_settings() -> Settings:
    return Settings()
