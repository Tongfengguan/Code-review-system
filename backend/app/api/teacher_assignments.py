"""教师端发题管理与单题学情统计路由模块（接口 6~8）。"""

import asyncio
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import get_current_teacher, get_short_lived_teacher
from app.models.user import User
from app.schemas.assignments import (
    AssignmentCreateRequest,
    AssignmentUpdateRequest,
    TeacherAssignmentDetailResponse,
    ZipTestCaseParseResponse,
)
from app.schemas.enums import AssignmentLanguage, StudentAssignmentViewStatus
from app.schemas.teacher import (
    TeacherAssignmentStatsResponse,
    TeacherVerifyCasesRequest,
    TeacherVerifyCasesResponse,
)
from app.services.assignment_service import create_assignment, update_assignment
from app.services.review_service import run_teacher_verify_cases
from app.services.teacher_service import get_teacher_assignment_stats
from app.services.testcase_zip_service import (
    MAX_ZIP_BYTES,
    build_testcases_template_zip,
    parse_testcases_zip,
)

router = APIRouter(prefix="/teacher/assignments", tags=["teacher-assignments"])


@router.get("/testcases-template-zip")
async def download_teacher_testcases_template_zip(
    current_teacher: Annotated[User, Depends(get_short_lived_teacher)],
    language: Annotated[AssignmentLanguage, Query()] = AssignmentLanguage.CPP,
) -> Response:
    """教师端下载标准测试样例 .zip 模板（1.in/1.out ~ 6.in/6.out）。"""
    _ = current_teacher
    zip_bytes = await asyncio.to_thread(build_testcases_template_zip, language=language)
    utf8_name = quote("样例模板.zip")
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="testcase_template.zip"; filename*=UTF-8\'\'{utf8_name}'
            ),
            "Cache-Control": "no-store",
        },
    )


@router.post("/parse-testcases-zip", response_model=ZipTestCaseParseResponse)
async def parse_teacher_testcases_zip(
    current_teacher: Annotated[User, Depends(get_short_lived_teacher)],
    file: Annotated[UploadFile, File(...)],
    language: Annotated[AssignmentLanguage, Form()] = AssignmentLanguage.CPP,
    existing_case_ids: Annotated[str, Form()] = "",
) -> ZipTestCaseParseResponse:
    """教师端上传 .zip 测试样例压缩包，解析成对 1.in / 1.out 为隐藏测试用例。"""
    _ = current_teacher
    zip_bytes = await file.read(MAX_ZIP_BYTES + 1)
    if len(zip_bytes) > MAX_ZIP_BYTES:
        http_413 = getattr(status, "HTTP_413_CONTENT_TOO_LARGE", 413)
        raise HTTPException(
            status_code=http_413,
            detail=f"压缩包体积超过限制（最大 {MAX_ZIP_BYTES // (1024 * 1024)} MB）",
        )
    used_ids = {item.strip() for item in existing_case_ids.split(",") if item.strip()}
    return await asyncio.to_thread(
        parse_testcases_zip,
        zip_bytes=zip_bytes,
        language=language,
        existing_case_ids=used_ids,
    )


@router.post("/verify-cases", response_model=TeacherVerifyCasesResponse)
async def verify_teacher_cases_with_reference_solution(
    payload: TeacherVerifyCasesRequest,
    current_teacher: Annotated[User, Depends(get_short_lived_teacher)],
) -> TeacherVerifyCasesResponse:
    """教师出题阶段：用标准参考答案 (std) 在加固沙箱中试跑全部公开与隐藏用例（0 AI）。"""
    _ = current_teacher
    return await run_teacher_verify_cases(req=payload)


@router.post(
    "",
    response_model=TeacherAssignmentDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_teacher_assignment(
    payload: AssignmentCreateRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherAssignmentDetailResponse:
    """接口 6：教师新建发布课程作业（仅教师，返回 201）。"""
    return await create_assignment(db=db, teacher=current_teacher, req=payload)


@router.put("/{assignment_id}", response_model=TeacherAssignmentDetailResponse)
async def update_teacher_assignment(
    assignment_id: UUID,
    payload: AssignmentUpdateRequest,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeacherAssignmentDetailResponse:
    """接口 7：教师更新已有课程作业配置（仅限作业归属教师）。"""
    return await update_assignment(
        db=db,
        assignment_id=assignment_id,
        teacher=current_teacher,
        req=payload,
    )


@router.get("/{assignment_id}/stats", response_model=TeacherAssignmentStatsResponse)
async def get_assignment_stats(
    assignment_id: UUID,
    current_teacher: Annotated[User, Depends(get_current_teacher)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    class_id: Annotated[UUID | None, Query()] = None,
    status_param: Annotated[str | None, Query(alias="status")] = None,
    keyword: Annotated[str | None, Query(max_length=64)] = None,
) -> TeacherAssignmentStatsResponse:
    """接口 8：教师查询本人作业的单题学情统计（支持按教学班级筛选）、状态分布与失败用例 Top 3。"""
    parsed_status: StudentAssignmentViewStatus | None = None
    if status_param is not None:
        clean = status_param.strip()
        if clean and clean != "all":
            try:
                parsed_status = StudentAssignmentViewStatus(clean)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"非法的学生学情状态筛选值: {clean}",
                ) from exc

    return await get_teacher_assignment_stats(
        db=db,
        assignment_id=assignment_id,
        teacher=current_teacher,
        class_id=class_id,
        status_filter=parsed_status,
        keyword=keyword,
    )
