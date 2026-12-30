"""沙箱孤儿容器清理、宿主机过期运行目录回收与基础设施健康探测（sandbox_maintenance.py）。

模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from docker.errors import DockerException

__all__ = [
    "cleanup_orphan_containers",
    "cleanup_orphan_containers_with_ids",
    "cleanup_stale_runtime_dirs",
    "inspect_sandbox_health",
    "parse_docker_created_utc",
]

_ISO_NANO_RE = re.compile(r"\.(\d{6})\d+")


def parse_docker_created_utc(created_raw: str) -> datetime | None:
    """解析 Docker 容器 Created ISO-8601 时间戳并严格归一化为 UTC aware datetime。"""
    if not created_raw:
        return None
    cleaned = created_raw.strip()
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    cleaned = _ISO_NANO_RE.sub(r".\1", cleaned)
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def cleanup_orphan_containers_with_ids(
    max_age_sec: int = 60,
    *,
    run_id: str | None = None,
    now_utc: datetime | None = None,
) -> list[str]:
    """清理存活时间超过 max_age_sec 的 educode.sandbox=true 孤儿容器并返回已移除容器 ID 列表。"""
    from review_engine import sandbox_runner

    try:
        client = await sandbox_runner._get_docker_client()
        labels: list[str] = ["educode.sandbox=true"]
        if run_id:
            labels.append(f"educode.run_id={run_id}")
        containers = await asyncio.to_thread(
            client.containers.list,
            all=True,
            filters={"label": labels},
        )
    except (DockerException, OSError):
        sandbox_runner._drop_docker_client_ref()
        return []

    if now_utc is None:
        ref_utc = datetime.now(UTC)
    elif now_utc.tzinfo is None:
        ref_utc = now_utc.replace(tzinfo=UTC)
    else:
        ref_utc = now_utc.astimezone(UTC)

    removed_ids: list[str] = []
    for container in containers:
        attrs = getattr(container, "attrs", None) or {}
        created_raw = str(attrs.get("Created", ""))
        created_utc = parse_docker_created_utc(created_raw)
        if created_utc is None:
            continue
        age_sec = (ref_utc - created_utc).total_seconds()
        if age_sec > float(max_age_sec):
            cid = str(getattr(container, "short_id", None) or getattr(container, "id", "") or "")
            await sandbox_runner._force_remove_container(container)
            removed_ids.append(cid or "unknown")

    return removed_ids


async def cleanup_orphan_containers(
    max_age_sec: int = 60,
    *,
    run_id: str | None = None,
    now_utc: datetime | None = None,
) -> int:
    """清理存活时间超过 max_age_sec 的 educode.sandbox=true 孤儿容器（严格基于 UTC 时间差计算）。"""
    removed_ids = await cleanup_orphan_containers_with_ids(
        max_age_sec=max_age_sec,
        run_id=run_id,
        now_utc=now_utc,
    )
    return len(removed_ids)


def _cleanup_stale_runtime_dirs_sync(
    max_age_sec: int,
    runtime_dir: Path,
) -> tuple[int, int]:
    """清理宿主机临时运行目录中超期的沙箱子目录（缓解 Windows 句柄锁残留 M-04）。"""
    from review_engine import sandbox_runner

    if not runtime_dir.exists() or not runtime_dir.is_dir():
        return 0, 0
    cutoff_ts = time.time() - float(max_age_sec)
    removed_dirs = 0
    freed_bytes = 0
    for child in list(runtime_dir.iterdir()):
        if not child.is_dir():
            continue
        try:
            st = child.stat()
        except OSError:
            continue
        if st.st_mtime >= cutoff_ts:
            continue
        dir_bytes = 0
        for fp in child.rglob("*"):
            if fp.is_file():
                with contextlib.suppress(OSError):
                    dir_bytes += fp.stat().st_size
        if sandbox_runner._safe_rmtree_sync(child, retries=3):
            removed_dirs += 1
            freed_bytes += dir_bytes
    return removed_dirs, freed_bytes


async def cleanup_stale_runtime_dirs(
    max_age_sec: int = 60,
    runtime_dir: Path | None = None,
) -> tuple[int, int]:
    """异步清理超期的宿主机沙箱临时运行子目录，返回 (清理目录数, 释放字节数)。"""
    from review_engine import sandbox_runner

    target_dir = (runtime_dir or sandbox_runner.get_runtime_dir()).resolve()
    return await asyncio.to_thread(_cleanup_stale_runtime_dirs_sync, max_age_sec, target_dir)


def _inspect_sandbox_health_sync(max_age_sec: int, image_name: str) -> dict[str, Any]:
    """探测 Docker 守护进程、沙箱镜像、活跃及孤儿容器数量（供管理员看板展示）。"""
    from review_engine import sandbox_runner

    try:
        client = sandbox_runner._get_or_init_docker_client_sync()
        client.ping()
    except Exception:
        sandbox_runner._drop_docker_client_ref()
        return {
            "docker_ok": False,
            "image_ready": False,
            "active_containers": 0,
            "orphan_containers": 0,
        }

    image_ready = False
    with contextlib.suppress(Exception):
        client.images.get(image_name)
        image_ready = True

    active_cnt = 0
    orphan_cnt = 0
    ref_utc = datetime.now(UTC)
    with contextlib.suppress(Exception):
        containers = client.containers.list(all=True, filters={"label": ["educode.sandbox=true"]})
        for c in containers:
            attrs = getattr(c, "attrs", None) or {}
            c_status = str(getattr(c, "status", "")).lower()
            if c_status == "running":
                active_cnt += 1
            created_utc = parse_docker_created_utc(str(attrs.get("Created", "")))
            if created_utc is not None and (ref_utc - created_utc).total_seconds() > float(
                max_age_sec
            ):
                orphan_cnt += 1

    return {
        "docker_ok": True,
        "image_ready": image_ready,
        "active_containers": active_cnt,
        "orphan_containers": orphan_cnt,
    }


async def inspect_sandbox_health(
    max_age_sec: int = 60,
    image: str | None = None,
) -> dict[str, Any]:
    """异步探测沙箱健康状态（不阻塞事件循环）。"""
    from review_engine import sandbox_runner

    img = image or sandbox_runner.get_sandbox_config().image
    return await asyncio.to_thread(_inspect_sandbox_health_sync, max_age_sec, img)
