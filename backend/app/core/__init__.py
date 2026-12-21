"""FastAPI 核心基础设施模块（配置、异步数据库会话、JWT 与 pwdlib 鉴权）。"""

from app.core.config import Settings, get_settings, settings
from app.core.database import AsyncSessionLocal, Base, engine, get_db_session
from app.core.security import (
    create_access_token,
    decode_access_token,
    get_current_student,
    get_current_teacher,
    get_current_user,
    hash_password,
    verify_password,
)

__all__ = [
    "AsyncSessionLocal",
    "Base",
    "Settings",
    "create_access_token",
    "decode_access_token",
    "engine",
    "get_current_student",
    "get_current_teacher",
    "get_current_user",
    "get_db_session",
    "get_settings",
    "hash_password",
    "settings",
    "verify_password",
]
