"""教师端学生账号一键批量导入路由模块。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_teacher
from app.models.user import User
from app.schemas.auth import StudentBatchImportRequest, StudentBatchImportResponse
from app.services.auth_service import batch_import_students

router = APIRouter(prefix="/teacher/students", tags=["teacher-students"])


@router.post("/import", response_model=StudentBatchImportResponse)
async def import_students(
    payload: StudentBatchImportRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> StudentBatchImportResponse:
    """教师一键批量导入学生账号（账号为学号，初始密码自动设置为学号）。"""
    _ = current_teacher
    return await batch_import_students(db=db, req=payload)
