"""认证鉴权、教师注册与批量导入学生账号业务服务。"""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DEMO_USERNAMES, settings
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    hash_password,
    verify_and_update_password,
    verify_password,
)
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest,
    ChangePasswordResponse,
    LoginRequest,
    StudentBatchImportRequest,
    StudentBatchImportResponse,
    StudentImportInvalidItem,
    TeacherRegisterRequest,
    TokenResponse,
    UserProfileResponse,
)
from app.schemas.enums import UserRole

_STUDENT_NO_RE = re.compile(r"^(?=.*\d)[A-Za-z0-9_-]{6,32}$")


async def authenticate_and_issue_token(
    db: AsyncSession,
    req: LoginRequest,
) -> TokenResponse:
    """校验用户名与 pwdlib 密码哈希，成功则签发 JWT Bearer Token，失败返 401。"""
    username = req.username.strip()
    if not settings.demo_accounts_enabled and username in DEMO_USERNAMES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="当前环境已禁用默认演示账号登录",
        )

    stmt = select(User).where(User.username == username)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if user is None:
        # 对不存在账号同样在后台线程执行一次哑哈希校验，抵御响应耗时差异引发的账号枚举
        await asyncio.to_thread(verify_password, req.password, DUMMY_PASSWORD_HASH)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="账号或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    valid, updated_hash = await asyncio.to_thread(
        verify_and_update_password,
        req.password,
        user.password_hash,
    )
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="账号或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if updated_hash is not None:
        user.password_hash = updated_hash
        user.updated_at = datetime.now(UTC)
        await db.commit()

    access_token, expires_in = create_access_token(user_id=user.id, role=user.role)
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserProfileResponse.model_validate(user),
    )


async def register_teacher_and_issue_token(
    db: AsyncSession,
    req: TeacherRegisterRequest,
) -> TokenResponse:
    """安全收口（C-01）：禁止免鉴权自助注册教师账号，统一由系统管理员后台开通。"""
    _ = (db, req)
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="教师自助注册已关闭，请联系系统管理员在后台统一创建教师账号",
    )


def _hash_student_passwords(student_nos: list[str]) -> dict[str, str]:
    """在后台线程批量计算学生初始密码（密码 = 学号）哈希。"""
    return {stu_no: hash_password(stu_no) for stu_no in student_nos}


async def batch_import_students(
    db: AsyncSession,
    req: StudentBatchImportRequest,
) -> StudentBatchImportResponse:
    """教师一键批量导入学生账号：登录账号与初始密码均自动设为学号，自动跳过已存在学号。"""
    valid_candidates: list[tuple[str, str]] = []
    seen_in_batch: set[str] = set()
    skipped_student_nos: list[str] = []
    invalid_items: list[StudentImportInvalidItem] = []

    for item in req.students:
        stu_no = item.student_no.strip()
        if not stu_no or not _STUDENT_NO_RE.match(stu_no):
            invalid_items.append(
                StudentImportInvalidItem(
                    student_no=stu_no or "(空)",
                    reason="学号需为 6~32 位字母、数字、下划线或连字符，且至少包含 1 位数字",
                )
            )
            continue

        if stu_no in seen_in_batch:
            skipped_student_nos.append(stu_no)
            continue
        seen_in_batch.add(stu_no)

        disp = (item.display_name or "").strip() or stu_no
        valid_candidates.append((stu_no, disp[:64]))

    if not valid_candidates:
        return StudentBatchImportResponse(
            created_count=0,
            skipped_count=len(skipped_student_nos),
            invalid_count=len(invalid_items),
            created_student_nos=[],
            skipped_student_nos=skipped_student_nos,
            invalid_items=invalid_items,
        )

    candidate_nos = [c[0] for c in valid_candidates]
    existing_stmt = select(User.username).where(User.username.in_(candidate_nos))
    existing_set = set((await db.execute(existing_stmt)).scalars().all())

    to_create: list[tuple[str, str]] = []
    for stu_no, disp in valid_candidates:
        if stu_no in existing_set:
            skipped_student_nos.append(stu_no)
        else:
            to_create.append((stu_no, disp))

    if not to_create:
        return StudentBatchImportResponse(
            created_count=0,
            skipped_count=len(skipped_student_nos),
            invalid_count=len(invalid_items),
            created_student_nos=[],
            skipped_student_nos=skipped_student_nos,
            invalid_items=invalid_items,
        )

    pw_map = await asyncio.to_thread(
        _hash_student_passwords,
        [c[0] for c in to_create],
    )
    now = datetime.now(UTC)
    insert_rows = [
        {
            "id": uuid4(),
            "username": stu_no,
            "display_name": disp,
            "student_no": stu_no,
            "phone": None,
            "password_hash": pw_map[stu_no],
            "role": UserRole.STUDENT.value,
            "created_at": now,
            "updated_at": now,
        }
        for stu_no, disp in to_create
    ]
    inserted_set = set(
        (
            await db.execute(
                pg_insert(User)
                .values(insert_rows)
                .on_conflict_do_nothing()
                .returning(User.username)
            )
        )
        .scalars()
        .all()
    )
    await db.commit()

    created_nos: list[str] = []
    for stu_no, _ in to_create:
        if stu_no in inserted_set:
            created_nos.append(stu_no)
        else:
            skipped_student_nos.append(stu_no)

    return StudentBatchImportResponse(
        created_count=len(created_nos),
        skipped_count=len(skipped_student_nos),
        invalid_count=len(invalid_items),
        created_student_nos=created_nos,
        skipped_student_nos=skipped_student_nos,
        invalid_items=invalid_items,
    )


async def change_current_user_password(
    db: AsyncSession,
    current_user: User,
    req: ChangePasswordRequest,
) -> ChangePasswordResponse:
    """校验当前登录用户的旧密码并安全更新密码哈希。"""
    db_user = await db.get(User, current_user.id)
    if db_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="当前用户不存在")

    old_ok = await asyncio.to_thread(verify_password, req.old_password, db_user.password_hash)
    if not old_ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="当前密码不正确，请核对后重试",
        )
    if req.new_password == req.old_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="新密码不能与当前密码相同",
        )

    now = datetime.now(UTC)
    db_user.password_hash = await asyncio.to_thread(hash_password, req.new_password)
    db_user.token_valid_after = now
    db_user.updated_at = now
    await db.commit()
    new_token, expires_in = create_access_token(user_id=db_user.id, role=db_user.role)
    return ChangePasswordResponse(
        message="登录密码修改成功，旧登录凭证已失效",
        access_token=new_token,
        expires_in=expires_in,
    )
