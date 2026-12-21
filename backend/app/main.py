"""EduCode AI 代码评审系统 FastAPI 业务网关主入口。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_v1_router
from app.core.config import settings


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期钩子（Wave 2 将在此扩展沙箱孤儿容器与僵尸评审巡检协程）。"""
    yield


def create_app() -> FastAPI:
    """构建并配置 FastAPI 应用实例。"""
    application = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS or ["*"],
        allow_credentials=True,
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
