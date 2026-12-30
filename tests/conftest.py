"""Pytest 全局公共测试夹具配置（统一测试库隔离与辅助导入路径）。"""

from __future__ import annotations

import sys
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

# 确保 tests/ 目录本身可被各测试模块稳定导入（如 from db_helpers import ...）
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from db_helpers import create_clean_test_engine  # noqa: E402


@pytest.fixture
async def clean_test_engine() -> AsyncGenerator[AsyncEngine, None]:
    """提供已迁移且全部 12 张业务表清空的独立 NullPool AsyncEngine。"""
    engine = await create_clean_test_engine()
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def clean_session_factory(
    clean_test_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """基于 clean_test_engine 构造 expire_on_commit=False 的异步会话工厂。"""
    return async_sessionmaker(
        bind=clean_test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
