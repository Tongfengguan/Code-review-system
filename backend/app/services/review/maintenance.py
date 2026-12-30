"""Lifespan 3 分钟 UTC 僵尸态评审回收与 60s 沙箱孤儿容器后台定时巡检。"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models.submission import Submission
from app.schemas.enums import SubmissionStatus
from app.services._common import ensure_utc
from review_engine.sandbox_runner import (
    cleanup_orphan_containers,
    cleanup_stale_runtime_dirs,
)

logger = logging.getLogger(__name__)


async def recover_zombie_reviews_with_ids(
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    max_age_sec: int | None = None,
    *,
    now_utc: datetime | None = None,
) -> list[UUID]:
    """严格按 UTC 时间差批量回收超期僵尸 ai_reviewing 记录并返回已回收的 submission_id 列表。"""
    effective_age = (
        int(settings.ZOMBIE_REVIEW_TIMEOUT_SEC) if max_age_sec is None else int(max_age_sec)
    )
    ref_utc = ensure_utc(now_utc) if now_utc is not None else datetime.now(UTC)
    cutoff = ref_utc - timedelta(seconds=effective_age)

    async with session_factory() as db:
        stmt = (
            update(Submission)
            .where(
                Submission.status == SubmissionStatus.AI_REVIEWING.value,
                Submission.created_at < cutoff,
            )
            .values(
                status=SubmissionStatus.FAILED.value,
                updated_at=ref_utc,
            )
            .returning(Submission.id)
        )
        recovered_ids = list((await db.execute(stmt)).scalars().all())
        await db.commit()

    if recovered_ids:
        logger.warning(
            "已自动回收 %d 条超时僵尸 ai_reviewing 提交记录（置为 failed）",
            len(recovered_ids),
        )
    return recovered_ids


async def recover_zombie_reviews(
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    max_age_sec: int | None = None,
    *,
    now_utc: datetime | None = None,
) -> int:
    """严格按 UTC 时间差批量回收超过 max_age_sec（默认 180s）的僵尸 ai_reviewing 记录。"""
    recovered_ids = await recover_zombie_reviews_with_ids(
        session_factory=session_factory,
        max_age_sec=max_age_sec,
        now_utc=now_utc,
    )
    return len(recovered_ids)


async def run_periodic_maintenance_loop(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    interval_sec: float = 60.0,
    zombie_max_age_sec: int | None = None,
    orphan_max_age_sec: int | None = None,
) -> None:
    """后台定时巡检协程：周期性回收僵尸评审记录与存活超限的 educode.sandbox=true 孤儿容器。"""
    sleep_sec = max(0.05, float(interval_sec))
    effective_orphan_age = (
        int(settings.ORPHAN_CONTAINER_MAX_AGE_SEC)
        if orphan_max_age_sec is None
        else int(orphan_max_age_sec)
    )

    try:
        while True:
            await asyncio.sleep(sleep_sec)
            try:
                await recover_zombie_reviews(
                    session_factory=session_factory,
                    max_age_sec=zombie_max_age_sec,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("后台巡检回收僵尸评审记录失败: %s", exc)

            try:
                removed = await cleanup_orphan_containers(max_age_sec=effective_orphan_age)
                if removed > 0:
                    logger.warning("后台巡检已强制清理 %d 个超时沙箱孤儿容器", removed)
                removed_dirs, freed_bytes = await cleanup_stale_runtime_dirs(
                    max_age_sec=effective_orphan_age,
                    runtime_dir=settings.runtime_dir,
                )
                if removed_dirs > 0:
                    logger.warning(
                        "后台巡检已清理 %d 个过期沙箱临时目录（释放 %d 字节）",
                        removed_dirs,
                        freed_bytes,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("后台巡检清理沙箱孤儿容器与临时目录失败: %s", exc)
    except asyncio.CancelledError:
        logger.debug("后台维护巡检协程已优雅停止")
        raise
