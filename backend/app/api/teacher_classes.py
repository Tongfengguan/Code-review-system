"""教师端班级管理与学生成员维护路由模块。"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_teacher
from app.models.user import User
from app.schemas.classes import (
    AvailableStudentDTO,
    ClassAddStudentIdsRequest,
    ClassCreateRequest,
    ClassDetailResponse,
    ClassListItemResponse,
    ClassStudentBatchAddRequest,
    ClassStudentBatchAddResponse,
    ClassStudentResetPasswordResponse,
    ClassUpdateRequest,
)
from app.services.class_service import (
    add_student_ids_to_class,
    batch_add_students_to_class,
    create_teacher_class,
    delete_teacher_class,
    get_teacher_class_detail,
    list_available_students_for_class,
    list_teacher_classes,
    remove_student_from_class,
    reset_class_student_password,
    update_teacher_class,
)

router = APIRouter(prefix="/teacher/classes", tags=["teacher-classes"])


@router.get("", response_model=list[ClassListItemResponse])
async def get_classes(
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[ClassListItemResponse]:
    """查询当前教师管理的全部班级。"""
    return await list_teacher_classes(db=db, teacher=current_teacher)


@router.post("", response_model=ClassListItemResponse, status_code=status.HTTP_201_CREATED)
async def create_class(
    payload: ClassCreateRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ClassListItemResponse:
    """教师新建教学班级。"""
    return await create_teacher_class(db=db, teacher=current_teacher, req=payload)


@router.get("/{class_id}", response_model=ClassDetailResponse)
async def get_class_detail(
    class_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ClassDetailResponse:
    """查看班级详情（含学生名单与分配到该班的作业套题进度）。"""
    return await get_teacher_class_detail(db=db, class_id=class_id, teacher=current_teacher)


@router.put("/{class_id}", response_model=ClassListItemResponse)
async def update_class(
    class_id: UUID,
    payload: ClassUpdateRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ClassListItemResponse:
    """修改班级名称、编号或说明。"""
    return await update_teacher_class(
        db=db,
        class_id=class_id,
        teacher=current_teacher,
        req=payload,
    )


@router.delete("/{class_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_class(
    class_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """删除班级（仅归属教师）。"""
    await delete_teacher_class(db=db, class_id=class_id, teacher=current_teacher)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{class_id}/students", response_model=ClassStudentBatchAddResponse)
async def import_students_into_class(
    class_id: UUID,
    payload: ClassStudentBatchAddRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ClassStudentBatchAddResponse:
    """批量导入/添加学生到班级（新学号自动建号且初始密码=学号，已有学生直接入班）。"""
    return await batch_add_students_to_class(
        db=db,
        class_id=class_id,
        teacher=current_teacher,
        req=payload,
    )


@router.post("/{class_id}/students/by-ids", response_model=ClassStudentBatchAddResponse)
async def add_existing_students_to_class(
    class_id: UUID,
    payload: ClassAddStudentIdsRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ClassStudentBatchAddResponse:
    """从系统已有学生账号中勾选加入当前班级。"""
    return await add_student_ids_to_class(
        db=db,
        class_id=class_id,
        teacher=current_teacher,
        req=payload,
    )


@router.delete("/{class_id}/students/{student_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_class_student(
    class_id: UUID,
    student_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """从当前班级移出指定学生（不删除学生账号）。"""
    await remove_student_from_class(
        db=db,
        class_id=class_id,
        student_id=student_id,
        teacher=current_teacher,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{class_id}/students/{student_id}/reset-password",
    response_model=ClassStudentResetPasswordResponse,
)
async def reset_student_password_in_class(
    class_id: UUID,
    student_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> ClassStudentResetPasswordResponse:
    """任课教师将本班指定学生的密码重置为初始学号。"""
    return await reset_class_student_password(
        db=db,
        class_id=class_id,
        student_id=student_id,
        teacher=current_teacher,
    )


@router.get("/{class_id}/available-students", response_model=list[AvailableStudentDTO])
async def search_available_students(
    class_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    keyword: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AvailableStudentDTO]:
    """搜索系统中尚未加入当前班级的学生列表。"""
    return await list_available_students_for_class(
        db=db,
        class_id=class_id,
        teacher=current_teacher,
        keyword=keyword,
        limit=limit,
    )
