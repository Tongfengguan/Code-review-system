"""认证鉴权、教师注册与批量导入学生账号业务服务。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DEMO_USERNAMES, settings
from app.core.security import (
    create_access_token,
    get_dummy_password_hash,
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
    TeacherRegisterRequest,
    TokenResponse,
    UserProfileResponse,
)
from app.services.student_import import (
    bulk_insert_student_accounts,
    lookup_users_by_student_keys,
    validate_student_import_batch,
)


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
        await asyncio.to_thread(verify_password, req.password, get_dummy_password_hash())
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


async def batch_import_students(
    db: AsyncSession,
    req: StudentBatchImportRequest,
) -> StudentBatchImportResponse:
    """教师一键批量导入学生账号：登录账号与初始密码均自动设为学号，自动跳过已存在学号。"""
    valid_candidates, skipped_student_nos, invalid_items = validate_student_import_batch(
        req.students,
        record_batch_dups_as_skipped=True,
    )

    if not valid_candidates:
        return StudentBatchImportResponse(
            created_count=0,
            skipped_count=len(skipped_student_nos),
            invalid_count=len(invalid_items),
            created_student_nos=[],
            skipped_student_nos=skipped_student_nos,
            invalid_items=invalid_items,
        )

    existing_map = await lookup_users_by_student_keys(db, [c[0] for c in valid_candidates])
    to_create: list[tuple[str, str]] = []
    for stu_no, disp in valid_candidates:
        if stu_no in existing_map:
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

    inserted_by_username = await bulk_insert_student_accounts(
        db, to_create, now=datetime.now(UTC)
    )
    await db.commit()

    created_nos: list[str] = []
    for stu_no, _ in to_create:
        if stu_no in inserted_by_username:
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
