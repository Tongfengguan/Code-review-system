"""后端自动化测试共享数据库隔离、Alembic 进程级迁移与极速表清空辅助模块。

测试隔离铁律：
- 全程仅操作独立测试库 `educode_test_db`（断言与开发库 `settings.POSTGRES_DB` 不同）。
- 同一 pytest 进程仅执行 1 次 Alembic downgrade base -> upgrade head，各测试用例间通过
  `TRUNCATE ... RESTART IDENTITY CASCADE` 毫秒级清空 12 张物理表。
"""

from __future__ import annotations

import asyncio
from urllib.parse import urlsplit, urlunsplit

import asyncpg
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import BACKEND_DIR, settings

TEST_DB_NAME = "educode_test_db"

ALL_TRUNCATE_TABLES = (
    "teacher_reviews, review_reports, submissions, set_submissions, "
    "assignment_set_items, assignment_set_classes, assignment_sets, "
    "class_students, classes, solution_posts, assignments, users"
)


def build_test_db_url(base_url: str, db_name: str = TEST_DB_NAME) -> str:
    """将数据库连接串替换为独立测试库名。"""
    parsed = urlsplit(base_url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


TEST_DATABASE_URL = build_test_db_url(settings.DATABASE_URL, TEST_DB_NAME)

_MIGRATION_READY = False


async def ensure_test_database_exists() -> None:
    """确保独立测试库 educode_test_db 存在，绝不污染开发库 educode_db。"""
    if TEST_DB_NAME == settings.POSTGRES_DB:
        raise RuntimeError("安全保护：测试数据库名禁止与开发库 POSTGRES_DB 相同")

    parsed = urlsplit(settings.DATABASE_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or settings.POSTGRES_PORT
    user = parsed.username or settings.POSTGRES_USER
    password = parsed.password or settings.POSTGRES_PASSWORD

    admin_conn: asyncpg.Connection | None = None
    for admin_db in ("postgres", settings.POSTGRES_DB):
        try:
            admin_conn = await asyncpg.connect(
                host=host,
                port=port,
                user=user,
                password=password,
                database=admin_db,
            )
            break
        except (asyncpg.PostgresError, OSError):
            admin_conn = None

    if admin_conn is None:
        raise RuntimeError("无法连接 PostgreSQL 16 实例以初始化独立测试库 educode_test_db")

    try:
        exists = await admin_conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1",
            TEST_DB_NAME,
        )
        if not exists:
            await admin_conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await admin_conn.close()


def run_alembic_reset_and_upgrade(db_url: str = TEST_DATABASE_URL) -> None:
    """在工作线程中执行 Alembic downgrade base -> upgrade head 校验迁移链路。"""
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def ensure_migrated_test_db() -> None:
    """进程级幂等初始化：每个 pytest 会话仅执行 1 次建库与 Alembic 迁移。"""
    global _MIGRATION_READY
    if not _MIGRATION_READY:
        await ensure_test_database_exists()
        await asyncio.to_thread(run_alembic_reset_and_upgrade, TEST_DATABASE_URL)
        _MIGRATION_READY = True


async def truncate_all_tables(engine: AsyncEngine) -> None:
    """毫秒级清空 12 张业务物理表，保障测试用例间数据完全隔离。"""
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE TABLE {ALL_TRUNCATE_TABLES} RESTART IDENTITY CASCADE"))


async def create_clean_test_engine() -> AsyncEngine:
    """确保测试库迁移就绪、创建 NullPool 异步引擎并清空全部业务表。"""
    await ensure_migrated_test_db()
    engine: AsyncEngine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    await truncate_all_tables(engine)
    return engine
