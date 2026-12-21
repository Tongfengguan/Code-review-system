"""应用全局配置模块（基于 pydantic-settings，自动向上定位仓库根目录 .env）。"""

from __future__ import annotations

import json
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> parents[0]=core, [1]=app, [2]=backend, [3]=Code review system
BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = Path(__file__).resolve().parents[3]
_ENV_CANDIDATES = tuple(
    str(p) for p in (REPO_ROOT / ".env", BACKEND_DIR / ".env") if p.exists()
) or (str(REPO_ROOT / ".env"),)


class Settings(BaseSettings):
    """覆盖 .env.example 全部配置项的强类型设置类。"""

    model_config = SettingsConfigDict(
        env_file=_ENV_CANDIDATES,
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # 1. 基础服务配置
    APP_ENV: str = "development"
    APP_NAME: str = "EduCode AI Review System"
    API_V1_PREFIX: str = "/api/v1"
    BACKEND_HOST: str = "127.0.0.1"
    BACKEND_PORT: int = 8000
    CORS_ORIGINS: list[str] = ["http://127.0.0.1:5173", "http://localhost:5173"]

    # 2. PostgreSQL 16 异步数据库连接
    POSTGRES_USER: str = "educode"
    POSTGRES_PASSWORD: str = "educode_dev_pass"
    POSTGRES_DB: str = "educode_db"
    POSTGRES_PORT: int = 5432
    DATABASE_URL: str = (
        "postgresql+asyncpg://educode:educode_dev_pass@127.0.0.1:5432/educode_db"
    )

    # 3. JWT 认证鉴权配置
    JWT_SECRET: str = "replace_with_at_least_32_bytes_random_secret_key"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    # 4. 主力大模型配置 (DeepSeek OpenAI 兼容接口)
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.deepseek.com"
    LLM_MODEL: str = "deepseek-chat"
    LLM_TIMEOUT_SEC: float = 25.0
    LLM_MAX_RETRIES: int = 3

    # 5. 单容器加固 Docker 沙箱与并发限流配置
    SANDBOX_IMAGE: str = "educode-sandbox:alpine"
    SANDBOX_TIMEOUT_SEC: int = 5
    SANDBOX_CONCURRENCY_LIMIT: int = 4
    REVIEW_CONCURRENCY_LIMIT: int = 4
    ORPHAN_CONTAINER_MAX_AGE_SEC: int = 60
    ZOMBIE_REVIEW_TIMEOUT_SEC: int = 180
    EDUCODE_RUNTIME_DIR: str | None = None

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> list[str]:
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        if isinstance(v, str):
            raw = v.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        return ["http://127.0.0.1:5173", "http://localhost:5173"]

    @property
    def runtime_dir(self) -> Path:
        """跨平台宿主机沙箱临时运行目录（默认回退至系统临时目录下的 educode_runtime）。"""
        if self.EDUCODE_RUNTIME_DIR and self.EDUCODE_RUNTIME_DIR.strip():
            return Path(self.EDUCODE_RUNTIME_DIR.strip()).resolve()
        return (Path(tempfile.gettempdir()) / "educode_runtime").resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取单例全局配置对象。"""
    return Settings()


settings = get_settings()
