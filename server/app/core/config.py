"""以 server 为资源根目录，从仓库根目录读取 .env，生产模式在启动前校验必要配置。"""

from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # 从配置文件的位置反推仓库根目录，避免启动命令所在目录改变 .env 的查找路径。
    # 校验失败时不打印原始输入，避免把包含密钥的配置字典写进启动日志。
    model_config = SettingsConfigDict(
        env_file=ROOT.parent / ".env", extra="ignore", hide_input_in_errors=True
    )
    static_dir: Path | None = None
    environment: Literal["local", "production"] = "local"
    database_url: str = f"sqlite+aiosqlite:///{ROOT / 'amberglow_agent.db'}"
    operations_enabled: bool = False
    operations_archive_enabled: bool = False
    operations_ip_public_key: str = ""
    operations_ip_key: SecretStr = SecretStr("")
    forecast_ttl: int = Field(900, ge=30, le=7200)
    snapshot_retention_days: int = Field(7, ge=2, le=3650)
    nearby_radius_km: int = Field(100, gt=0)

    # BaseSettings 默认忽略键名大小写，DEEPSEEK_MODEL 对应 deepseek_model。
    # 密钥允许留空，让天气和地图独立运行。SecretStr 默认隐藏密钥原文。
    deepseek_api_key: SecretStr = SecretStr("")
    # 启动时检查 HTTP(S) 地址格式和模型名，避免等到用户提问才发现配置写错。
    deepseek_base_url: HttpUrl = HttpUrl("https://api.deepseek.com")
    deepseek_model: str = Field("deepseek-flash", pattern=r"^\S+$")

    app_revision: str = Field("local", pattern=r"^[A-Za-z0-9._-]{1,64}$")
    chat_daily_cny: Decimal = Field(10, gt=0, le=100000, decimal_places=3)
    input_cny_per_million: Decimal = Field(2, gt=0, le=10000, decimal_places=3)
    cached_cny_per_million: Decimal = Field(Decimal("0.04"), ge=0, le=10000, decimal_places=3)
    output_cny_per_million: Decimal = Field(8, gt=0, le=10000, decimal_places=3)

    rag_rerank: bool = False
    # 仅用于在线证据粗筛；更换向量模型或语料后需要用正反例重新校准。
    rag_min_similarity: float = Field(0.47, ge=-1, le=1)

    # 检查模型单价和生产环境的数据库类型。
    @model_validator(mode="after")
    def production_guard(self):
        if self.cached_cny_per_million > self.input_cny_per_million:
            raise ValueError("缓存单价不能超过普通输入单价")
        if self.operations_enabled and not self.database_url.startswith("postgresql+psycopg://"):
            self.operations_enabled = False  # SQLite 仅用于开发和隔离验收，不采集运营数据。
        if self.environment == "production" and not self.database_url.startswith(
            "postgresql+psycopg://"
        ):
            raise ValueError("生产环境需要 PostgreSQL")
        return self


# 启动时创建一次配置对象。这里的取值优先级为系统环境变量 > .env > 字段默认值。
settings = Settings()
