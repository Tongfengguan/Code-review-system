"""应用全局配置模块（基于 pydantic-settings，自动向上定位仓库根目录 .env）。"""

from __future__ import annotations

import json
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from review_engine.sandbox_runner import SandboxRuntimeConfig, configure_sandbox

# backend/app/core/config.py -> parents[0]=core, [1]=app, [2]=backend, [3]=Code review system
BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = Path(__file__).resolve().parents[3]
_ENV_CANDIDATES = tuple(
    str(p) for p in (REPO_ROOT / ".env", BACKEND_DIR / ".env") if p.exists()
) or (str(REPO_ROOT / ".env"),)


class Settings(BaseSettings):
    """覆盖 .env.example 全部配置项的强类型设置类（全后端唯一配置来源）。"""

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
    BACKEND_PORT: int = Field(default=8000, ge=1, le=65535)
    CORS_ORIGINS: list[str] = ["http://127.0.0.1:5173", "http://localhost:5173"]

    # 2. PostgreSQL 16 异步数据库连接
    POSTGRES_USER: str = "educode"
    POSTGRES_PASSWORD: str = "educode_dev_pass"
    POSTGRES_DB: str = "educode_db"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    DATABASE_URL: str = (
        "postgresql+asyncpg://educode:educode_dev_pass@127.0.0.1:5432/educode_db"
    )

    # 3. JWT 认证鉴权配置
    JWT_SECRET: str = "replace_with_at_least_32_bytes_random_secret_key"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=1440, ge=1)

    # 4. 主力大模型配置 (DeepSeek OpenAI 兼容接口)
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.deepseek.com"
    LLM_MODEL: str = "deepseek-chat"
    LLM_TIMEOUT_SEC: float = Field(default=25.0, gt=0)
    LLM_MAX_RETRIES: int = Field(default=3, ge=0, le=10)

    # 5. 单容器加固 Docker 沙箱与并发限流配置
    SANDBOX_IMAGE: str = Field(default="educode-sandbox:alpine", min_length=1)
    SANDBOX_TIMEOUT_SEC: int = Field(default=5, ge=1, le=300)
    SANDBOX_CONCURRENCY_LIMIT: int = Field(default=4, ge=1, le=64)
    REVIEW_CONCURRENCY_LIMIT: int = Field(default=4, ge=1, le=64)
    ORPHAN_CONTAINER_MAX_AGE_SEC: int = Field(default=60, ge=1)
    ZOMBIE_REVIEW_TIMEOUT_SEC: int = Field(default=180, ge=1)
    EDUCODE_RUNTIME_DIR: str | None = None
    EDUCODE_DISABLE_BG_TASKS: bool = False

    @field_validator("SANDBOX_IMAGE")
    @classmethod
    def validate_sandbox_image(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("SANDBOX_IMAGE 不能为空白字符串")
        return cleaned

    @field_validator("EDUCODE_RUNTIME_DIR", mode="before")
    @classmethod
    def validate_runtime_dir_setting(cls, v: Any) -> str | None:
        if v is None:
            return None
        cleaned = str(v).strip()
        if not cleaned:
            return None
        if "\x00" in cleaned:
            raise ValueError("EDUCODE_RUNTIME_DIR 不能包含空字符")
        resolved = Path(cleaned).resolve()
        if resolved.exists() and not resolved.is_dir():
            raise ValueError(f"EDUCODE_RUNTIME_DIR 指向已存在的非目录路径: {resolved}")
        return cleaned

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
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON 必须是字符串数组")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        raise ValueError("CORS_ORIGINS 必须是字符串列表或逗号/JSON 字符串")

    @property
    def runtime_dir(self) -> Path:
        """跨平台宿主机沙箱临时运行目录（默认回退至系统临时目录下的 educode_runtime）。"""
        if self.EDUCODE_RUNTIME_DIR and self.EDUCODE_RUNTIME_DIR.strip():
            return Path(self.EDUCODE_RUNTIME_DIR.strip()).resolve()
        return (Path(tempfile.gettempdir()) / "educode_runtime").resolve()

    def to_sandbox_config(self) -> SandboxRuntimeConfig:
        """导出给 review_engine 沙箱内核的强类型运行时配置对象。"""
        return SandboxRuntimeConfig(
            image=self.SANDBOX_IMAGE,
            timeout_sec=self.SANDBOX_TIMEOUT_SEC,
            concurrency_limit=self.SANDBOX_CONCURRENCY_LIMIT,
            runtime_dir=self.runtime_dir,
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取单例全局配置对象，并将沙箱配置同步注入 review_engine 内核。"""
    loaded = Settings()
    configure_sandbox(loaded.to_sandbox_config())
    return loaded


settings = get_settings()
