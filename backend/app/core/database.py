"""SQLAlchemy 2.0 异步数据库引擎与会话工厂（强制 expire_on_commit=False）。"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    """12 张业务物理表统一声明式基类。"""


engine: AsyncEngine = create_async_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_recycle=settings.DB_POOL_RECYCLE_SEC,
    pool_timeout=settings.DB_POOL_TIMEOUT_SEC,
)

# 强制开启 expire_on_commit=False，防止两段短事务或提交后属性访问触发 MissingGreenlet
AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 异步数据库会话依赖注入生成器。"""
    async with AsyncSessionLocal() as session:
        yield session


def get_db_session_factory() -> async_sessionmaker[AsyncSession]:
    """提供可被 FastAPI dependency_overrides 覆盖的会话工厂依赖（供短事务与重沙箱路由使用）。"""
    return AsyncSessionLocal
