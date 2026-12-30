"""FastAPI 核心基础设施模块（配置、异步数据库会话、JWT 与 pwdlib 密码哈希、异常体系）。"""

from app.core.config import Settings, get_settings, settings
from app.core.database import (
    AsyncSessionLocal,
    Base,
    engine,
    get_db_session,
    get_db_session_factory,
)
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    TooManyRequestsError,
    UnauthorizedError,
    UnprocessableDomainError,
)
from app.core.security import (
    create_access_token,
    decode_access_token,
    get_dummy_password_hash,
    hash_password,
    verify_password,
)

__all__ = [
    "AppError",
    "AsyncSessionLocal",
    "BadRequestError",
    "Base",
    "ConflictError",
    "ForbiddenError",
    "NotFoundError",
    "Settings",
    "TooManyRequestsError",
    "UnauthorizedError",
    "UnprocessableDomainError",
    "create_access_token",
    "decode_access_token",
    "engine",
    "get_db_session",
    "get_db_session_factory",
    "get_dummy_password_hash",
    "get_settings",
    "hash_password",
    "settings",
    "verify_password",
]
