"""应用全局配置模块（基于 pydantic-settings，自动向上定位仓库根目录 .env）。"""

from __future__ import annotations

import json
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import unquote, urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from review_engine.sandbox_runner import SandboxRuntimeConfig

DEV_ENV_NAME = "development"
INSECURE_DEFAULT_JWT_SECRET = "replace_with_at_least_32_bytes_random_secret_key"
INSECURE_DEFAULT_POSTGRES_PASSWORD = "educode_dev_pass"
MIN_PRODUCTION_JWT_SECRET_BYTES = 32
MIN_PRODUCTION_JWT_SECRET_BYTES_BY_ALG: dict[str, int] = {
    "HS256": 32,
    "HS384": 48,
    "HS512": 64,
}
ALLOWED_JWT_ALGORITHMS = frozenset(MIN_PRODUCTION_JWT_SECRET_BYTES_BY_ALG.keys())
_SECRET_CONFIG_FIELDS = frozenset(
    {"JWT_SECRET", "POSTGRES_PASSWORD", "DATABASE_URL", "LLM_API_KEY"}
)
LLM_API_KEY_PLACEHOLDERS = frozenset(
    {"", "填入你的API_KEY", "your_api_key_here", "replace_me"}
)
DEMO_USERNAMES = frozenset(
    {"T2018042", *(f"202330{i:04d}" for i in range(1, 60))}
)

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
    APP_ENV: str = DEV_ENV_NAME
    APP_NAME: str = "EduCode AI Review System"
    API_V1_PREFIX: str = "/api/v1"
    BACKEND_HOST: str = "127.0.0.1"
    BACKEND_PORT: int = Field(default=8000, ge=1, le=65535)
    CORS_ORIGINS: Annotated[list[str], NoDecode] = [
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ]
    ALLOW_DEMO_ACCOUNTS: bool | None = None

    # 2. PostgreSQL 16 异步数据库连接
    POSTGRES_USER: str = "educode"
    POSTGRES_PASSWORD: str = Field(
        default=INSECURE_DEFAULT_POSTGRES_PASSWORD,
        repr=False,
    )
    POSTGRES_DB: str = "educode_db"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    DATABASE_URL: str = Field(
        default=(
            f"postgresql+asyncpg://educode:{INSECURE_DEFAULT_POSTGRES_PASSWORD}"
            "@127.0.0.1:5432/educode_db"
        ),
        repr=False,
    )
    DB_POOL_SIZE: int = Field(default=10, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=20, ge=0, le=200)
    DB_POOL_RECYCLE_SEC: int = Field(default=1800, ge=60)
    DB_POOL_TIMEOUT_SEC: int = Field(default=30, ge=1)

    # 3. JWT 认证鉴权配置
    JWT_SECRET: str = Field(default=INSECURE_DEFAULT_JWT_SECRET, repr=False)
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=1440, ge=1)

    # 4. 主力大模型配置 (DeepSeek OpenAI 兼容接口)
    LLM_API_KEY: str = Field(default="", repr=False)
    LLM_BASE_URL: str = "https://api.deepseek.com"
    LLM_MODEL: str = "deepseek-chat"
    LLM_TIMEOUT_SEC: float = Field(default=25.0, gt=0)
    # 遵循 OpenAI SDK 惯例：失败后最大重试次数（0=不重试/共 1 次；3=至多重试 3 次/共 4 次）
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

    @field_validator("APP_ENV")
    @classmethod
    def validate_app_env(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not cleaned:
            raise ValueError("APP_ENV 不能为空白字符串")
        return cleaned

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def validate_jwt_algorithm(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if cleaned not in ALLOWED_JWT_ALGORITHMS:
            raise ValueError("JWT_ALGORITHM 仅支持 HS256 / HS384 / HS512")
        return cleaned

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

    @field_validator("ALLOW_DEMO_ACCOUNTS", mode="before")
    @classmethod
    def parse_allow_demo_accounts(cls, v: Any) -> Any:
        if v is None:
            return None
        if isinstance(v, str) and not v.strip():
            return None
        return v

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
    def is_development(self) -> bool:
        """是否明确处于本地开发模式（APP_ENV == 'development'）。"""
        return self.APP_ENV == DEV_ENV_NAME

    @property
    def demo_accounts_enabled(self) -> bool:
        """是否允许默认演示账号（development 默认开启，非 development 强制关闭）。"""
        if not self.is_development:
            return False
        if self.ALLOW_DEMO_ACCOUNTS is None:
            return True
        return bool(self.ALLOW_DEMO_ACCOUNTS)

    def validate_security_config(self) -> None:
        """校验非 development 环境的关键安全配置，缺失或使用开发默认值时抛出不含秘密的错误。"""
        algorithm = (self.JWT_ALGORITHM or "").strip().upper()
        if algorithm not in ALLOWED_JWT_ALGORITHMS:
            raise ValueError("安全配置错误：JWT_ALGORITHM 仅支持 HS256 / HS384 / HS512")

        if self.is_development:
            return

        errors: list[str] = []

        jwt_secret = (self.JWT_SECRET or "").strip()
        min_jwt_bytes = MIN_PRODUCTION_JWT_SECRET_BYTES_BY_ALG.get(
            algorithm,
            MIN_PRODUCTION_JWT_SECRET_BYTES,
        )
        if (
            not jwt_secret
            or jwt_secret == INSECURE_DEFAULT_JWT_SECRET
            or jwt_secret.lower().startswith("replace_with_")
            or len(jwt_secret.encode("utf-8")) < min_jwt_bytes
        ):
            errors.append(
                f"JWT_SECRET 未正确配置：非 development 环境使用 {algorithm} 时必须显式提供至少 "
                f"{min_jwt_bytes} 字节随机密钥（RFC 7518 §3.2），禁止使用默认固定密钥或占位值"
            )

        pg_password = (self.POSTGRES_PASSWORD or "").strip()
        if not pg_password or pg_password == INSECURE_DEFAULT_POSTGRES_PASSWORD:
            errors.append(
                "POSTGRES_PASSWORD 未正确配置：非 development 环境禁止使用空密码"
                "或默认开发数据库密码"
            )

        db_url = (self.DATABASE_URL or "").strip()
        if not db_url:
            errors.append("DATABASE_URL 未配置")
        else:
            parsed = urlsplit(db_url)
            db_pwd = unquote(parsed.password) if parsed.password is not None else ""
            if not db_pwd.strip() or db_pwd.strip() == INSECURE_DEFAULT_POSTGRES_PASSWORD:
                errors.append(
                    "DATABASE_URL 未正确配置：非 development 环境必须提供独立数据库密码，"
                    "禁止使用默认开发凭据"
                )

        if self.ALLOW_DEMO_ACCOUNTS:
            errors.append("ALLOW_DEMO_ACCOUNTS 非法：非 development 环境禁止启用演示账号")

        if errors:
            raise ValueError("非 development 环境安全配置校验失败：" + "；".join(errors))

    @model_validator(mode="after")
    def _enforce_non_dev_security(self) -> Settings:
        self.validate_security_config()
        return self

    @property
    def llm_api_key_configured(self) -> bool:
        """是否已配置非占位值的有效大模型 API Key。"""
        return (self.LLM_API_KEY or "").strip() not in LLM_API_KEY_PLACEHOLDERS

    @property
    def runtime_dir(self) -> Path:
        """跨平台宿主机沙箱临时运行目录（默认回退至系统临时目录下的 educode_runtime）。"""
        if self.EDUCODE_RUNTIME_DIR and self.EDUCODE_RUNTIME_DIR.strip():
            return Path(self.EDUCODE_RUNTIME_DIR.strip()).resolve()
        return (Path(tempfile.gettempdir()) / "educode_runtime").resolve()

    def safe_model_dump(self) -> dict[str, Any]:
        """导出脱敏后的配置快照（自动遮蔽密码、数据库 URL 与 API 密钥），供安全诊断日志使用。"""
        raw = self.model_dump()
        for field_name in _SECRET_CONFIG_FIELDS:
            if field_name in raw and raw[field_name]:
                raw[field_name] = "***"
        return raw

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
    """获取单例全局配置对象（纯只读加载，不在 import 期触发外部模块全局副作用）。"""
    return Settings()


settings = get_settings()
