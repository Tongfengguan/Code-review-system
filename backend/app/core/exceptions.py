"""后端业务领域异常体系与 FastAPI 全局异常处理器注册。

说明：所有领域异常均继承自 ``fastapi.HTTPException``，既保证服务层语义清晰、与状态码常量解耦，
又 100% 兼容现有直接调用服务函数并断言 ``pytest.raises(HTTPException)`` 的单元测试。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse

from review_engine.schemas import PathTraversalError
from review_engine.static_analyzer import RuffExecutionError

logger = logging.getLogger(__name__)


class AppError(HTTPException):
    """应用领域异常基类（映射至标准 FastAPI HTTPException 响应）。"""

    default_status_code: int = status.HTTP_400_BAD_REQUEST

    def __init__(
        self,
        detail: Any,
        *,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            status_code=status_code if status_code is not None else self.default_status_code,
            detail=detail,
            headers=headers,
        )


class BadRequestError(AppError):
    """400 业务请求参数或前置状态不合法。"""

    default_status_code = status.HTTP_400_BAD_REQUEST


class UnauthorizedError(AppError):
    """401 身份未认证或令牌失效。"""

    default_status_code = status.HTTP_401_UNAUTHORIZED

    def __init__(
        self,
        detail: Any = "未提供有效的 Bearer 认证令牌",
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            detail=detail,
            headers=headers if headers is not None else {"WWW-Authenticate": "Bearer"},
        )


class ForbiddenError(AppError):
    """403 角色权限不足或跨租户归属越权。"""

    default_status_code = status.HTTP_403_FORBIDDEN


class NotFoundError(AppError):
    """404 目标资源不存在或不可见。"""

    default_status_code = status.HTTP_404_NOT_FOUND


class ConflictError(AppError):
    """409 状态机冲突、重复提交、唯一键或外键引用冲突。"""

    default_status_code = status.HTTP_409_CONFLICT


class UnprocessableDomainError(AppError):
    """422 业务领域校验未通过。"""

    default_status_code = status.HTTP_422_UNPROCESSABLE_CONTENT


class TooManyRequestsError(AppError):
    """429 并发限流保护触发。"""

    default_status_code = status.HTTP_429_TOO_MANY_REQUESTS


def register_exception_handlers(application: FastAPI) -> None:
    """在 FastAPI 应用实例上集中注册领域与内核异常兜底处理器。"""

    @application.exception_handler(PathTraversalError)
    async def _handle_path_traversal(
        request: Request,
        exc: PathTraversalError,
    ) -> JSONResponse:
        logger.warning(
            "拦截非法路径穿越请求 (path=%s, request_id=%s): %s",
            request.url.path,
            getattr(request.state, "request_id", "-"),
            exc,
        )
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": str(exc)},
        )

    @application.exception_handler(RuffExecutionError)
    async def _handle_ruff_execution_error(
        request: Request,
        exc: RuffExecutionError,
    ) -> JSONResponse:
        logger.error(
            "静态检查工具 Ruff 执行异常 (path=%s, request_id=%s): %s",
            request.url.path,
            getattr(request.state, "request_id", "-"),
            exc,
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "代码静态检查服务暂不可用，请稍后重试或联系管理员"},
        )
