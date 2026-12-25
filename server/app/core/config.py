"""以 server 为资源根目录，从仓库根目录读取 .env，生产模式在启动前校验必要配置。"""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # 从配置文件的位置反推仓库根目录，避免启动命令所在目录改变 .env 的查找路径。
    model_config = SettingsConfigDict(env_file=ROOT.parent / ".env", extra="ignore")
    static_dir: Path | None = None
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
