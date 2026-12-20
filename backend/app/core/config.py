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
    fyers_redirect_uri: str = "http://localhost:8080/api/v1/integrations/fyers/callback"
    dashboard_url: str = "http://localhost:8080"
    token_encryption_key: SecretStr = SecretStr("")

    # Dashboard session (spec §17). Cookies are Secure only when served over HTTPS.
    session_ttl_hours: int = 12
    cookie_secure: bool = False
    allowed_origins: list[str] = []  # default: the dashboard URL, on localhost and 127.0.0.1
    login_max_failures: int = 5
    login_lockout_minutes: int = 15

    # Telegram alerts (spec §14.1). Both empty = alerts are stored but not sent.
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_chat_id: str = ""

    app_timezone: str = "Asia/Kolkata"
    data_dir: Path = Field(default=Path("./data"))
    log_level: str = "INFO"

    # V1 is paper-only. There is deliberately no setting that enables live orders.
    mode: str = "PAPER"

    @property
    def cors_origins(self) -> list[str]:
        if self.allowed_origins:
            return self.allowed_origins
        base = self.dashboard_url.rstrip("/")
        return sorted({base, base.replace("localhost", "127.0.0.1"), base.replace("127.0.0.1", "localhost")})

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
