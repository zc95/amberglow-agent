from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")
    environment: Literal["local", "production"] = "local"
    database_url: str = "sqlite+aiosqlite:///./forecast.db"
    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_model: str = "deepseek-flash"
    access_password: SecretStr = SecretStr("")
    forecast_ttl: int = Field(900, ge=30, le=7200)

    @model_validator(mode="after")
    def production_guard(self):
        if self.environment == "production":
            if len(self.access_password.get_secret_value()) < 16:
                raise ValueError("生产环境需设置至少 16 位的 ACCESS_PASSWORD")
            if not self.database_url.startswith("postgresql+psycopg://"):
                raise ValueError("生产环境需要 PostgreSQL")
        return self


settings = Settings()
