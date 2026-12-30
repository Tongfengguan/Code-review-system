"""EduCode AI 代码评审系统 FastAPI 业务网关主入口（含 lifespan 僵尸态与沙箱孤儿容器巡检）。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_v1_router
from app.core.config import settings
from app.core.database import engine, get_db_session_factory
from app.core.exceptions import register_exception_handlers
from app.services.review_service import (
    close_shared_llm_clients,
    recover_zombie_reviews,
    run_periodic_maintenance_loop,
)
from review_engine.sandbox_runner import (
    cleanup_orphan_containers,
    close_docker_client,
    configure_sandbox,
)
from review_engine.static_analyzer import ensure_ruff_available

logger = logging.getLogger(__name__)


def _resolve_bg_tasks_enabled(explicit_flag: bool | None) -> bool:
    if explicit_flag is not None:
        return bool(explicit_flag)
    return not settings.EDUCODE_DISABLE_BG_TASKS


def create_app(
    *,
    enable_background_tasks: bool | None = None,
    maintenance_interval_sec: float = 60.0,
) -> FastAPI:
    """构建并配置 FastAPI 应用实例（支持按需开关后台僵尸评审回收与沙箱孤儿巡检任务）。"""
    bg_enabled = _resolve_bg_tasks_enabled(enable_background_tasks)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """应用生命周期钩子：校验安全配置与 Ruff 依赖、同步沙箱配置并按需开启后台巡检。"""
        settings.validate_security_config()
        ensure_ruff_available()
        configure_sandbox(settings.to_sandbox_config())

        maintenance_task: asyncio.Task[None] | None = None
        if bg_enabled:
            factory_provider = application.dependency_overrides.get(
                get_db_session_factory,
                get_db_session_factory,
            )
            active_session_factory = factory_provider()

            try:
                await recover_zombie_reviews(session_factory=active_session_factory)
            except Exception as exc:
                logger.warning("启动期回收僵尸评审记录失败（不影响网关启动）: %s", exc)

            try:
                await cleanup_orphan_containers(
                    max_age_sec=settings.ORPHAN_CONTAINER_MAX_AGE_SEC,
                )
            except Exception as exc:
                logger.warning("启动期清理沙箱孤儿容器失败（不影响网关启动）: %s", exc)

            maintenance_task = asyncio.create_task(
                run_periodic_maintenance_loop(
                    session_factory=active_session_factory,
                    interval_sec=maintenance_interval_sec,
                )
            )

        try:
            yield
        finally:
            if maintenance_task is not None and not maintenance_task.done():
                maintenance_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await maintenance_task
            with contextlib.suppress(Exception):
                await close_shared_llm_clients()
            with contextlib.suppress(Exception):
                await close_docker_client()
            with contextlib.suppress(Exception):
                await engine.dispose()

    application = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        lifespan=lifespan,
    )
    register_exception_handlers(application)

    @application.middleware("http")
    async def attach_request_id_and_timing(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = (request.headers.get("X-Request-ID") or "").strip()[:64] or uuid.uuid4().hex[:16]
        request.state.request_id = req_id
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        response.headers["X-Request-ID"] = req_id
        if response.status_code >= 500 or elapsed_ms >= 2000:
            logger.warning(
                "HTTP %s %s -> %d (%dms, request_id=%s)",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
                req_id,
            )
        return response

    cors_origins = (
        list(settings.CORS_ORIGINS)
        if settings.CORS_ORIGINS
        else (["*"] if settings.is_development else [])
    )
    # 本系统全链路采用 Authorization: Bearer 令牌认证（非 Cookie），显式关闭 allow_credentials
    # 以避免与通配 Origin / Methods / Headers 冲突并防范任意 Origin 反射风险
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/health", tags=["system"])
    async def health_check() -> dict[str, str]:
        """服务存活探针端点。"""
        return {
            "status": "ok",
            "service": settings.APP_NAME,
            "env": settings.APP_ENV,
        }

    application.include_router(api_v1_router, prefix=settings.API_V1_PREFIX)
    return application


app = create_app()
