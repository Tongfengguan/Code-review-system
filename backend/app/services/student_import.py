"""学生账号批量校验与建号公共服务（供 auth_service 与 class_service 共用）。"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.user import User
from app.schemas.auth import StudentImportInvalidItem
from app.schemas.enums import UserRole

STUDENT_NO_RE = re.compile(r"^(?=.*\d)[A-Za-z0-9_-]{6,32}$")
STUDENT_NO_RULE_MSG = "学号需为 6~32 位字母、数字、下划线或连字符，且至少包含 1 位数字"


class StudentImportCandidate(Protocol):
    student_no: str
    display_name: str | None


def describe_non_student_role(role: str) -> str:
    """准确区分非学生账号的角色文案（避免把管理员误报为教师账号）。"""
    if role == UserRole.ADMIN.value:
        return "管理员账号"
    if role == UserRole.TEACHER.value:
        return "教师账号"
    return "非学生账号"


def validate_student_import_batch(
    students: Sequence[StudentImportCandidate],
    *,
    record_batch_dups_as_skipped: bool = False,
) -> tuple[list[tuple[str, str]], list[str], list[StudentImportInvalidItem]]:
    """清洗、正则校验并批内去重学生导入条目，返回 (valid_candidates, dup_skipped, invalid)。"""
    valid_candidates: list[tuple[str, str]] = []
    seen_in_batch: set[str] = set()
    dup_skipped: list[str] = []
    invalid_items: list[StudentImportInvalidItem] = []

    for item in students:
        stu_no = item.student_no.strip()
        if not stu_no or not STUDENT_NO_RE.match(stu_no):
            invalid_items.append(
                StudentImportInvalidItem(
                    student_no=stu_no or "(空)",
                    reason=STUDENT_NO_RULE_MSG,
                )
            )
            continue

        if stu_no in seen_in_batch:
            if record_batch_dups_as_skipped:
                dup_skipped.append(stu_no)
            continue
        seen_in_batch.add(stu_no)

        disp = (item.display_name or "").strip() or stu_no
        valid_candidates.append((stu_no, disp[:64]))

    return valid_candidates, dup_skipped, invalid_items


def _hash_student_passwords(student_nos: list[str]) -> dict[str, str]:
    """在后台线程批量计算学生初始密码（密码 = 学号）Argon2 哈希。"""
    return {sno: hash_password(sno) for sno in student_nos}


async def lookup_users_by_student_keys(
    db: AsyncSession,
    student_nos: list[str],
) -> dict[str, User]:
    """按 username 或 student_no 批量回查已存在账号，返回双键索引映射。"""
    if not student_nos:
        return {}
    existing_users = list(
        (
            await db.execute(
                select(User).where(
                    or_(User.username.in_(student_nos), User.student_no.in_(student_nos))
                )
            )
        )
        .scalars()
        .all()
    )
    user_by_key: dict[str, User] = {}
    for u in existing_users:
        user_by_key[u.username] = u
        if u.student_no:
            user_by_key[u.student_no] = u
    return user_by_key


async def bulk_insert_student_accounts(
    db: AsyncSession,
    to_create: list[tuple[str, str]],
    *,
    now: datetime,
) -> dict[str, UUID]:
    """后台线程池哈希密码并幂等批量建号（ON CONFLICT DO NOTHING），返回 {username: id}。"""
    if not to_create:
        return {}
    pw_map = await asyncio.to_thread(_hash_student_passwords, [c[0] for c in to_create])
    user_rows = [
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
    inserted_rows = (
        await db.execute(
            pg_insert(User)
            .values(user_rows)
            .on_conflict_do_nothing()
            .returning(User.id, User.username)
        )
    ).all()
    return {row.username: row.id for row in inserted_rows}
