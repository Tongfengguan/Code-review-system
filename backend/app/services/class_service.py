"""教师端班级管理与班级学生成员服务。"""

from __future__ import annotations

import asyncio
import secrets
import string
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import case, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import hash_password
from app.models.assignment_set import (
    AssignmentSetClass,
    AssignmentSetItem,
    SetSubmission,
)
from app.models.course_class import ClassStudent, CourseClass
from app.models.user import User
from app.schemas.auth import StudentImportInvalidItem
from app.schemas.classes import (
    AvailableStudentDTO,
    ClassAddStudentIdsRequest,
    ClassAssignedSetSummaryDTO,
    ClassCreateRequest,
    ClassDetailResponse,
    ClassListItemResponse,
    ClassStudentBatchAddRequest,
    ClassStudentBatchAddResponse,
    ClassStudentItemDTO,
    ClassStudentResetPasswordResponse,
    ClassUpdateRequest,
)
from app.schemas.enums import SetSubmissionStatus, UserRole
from app.services._common import build_ilike_pattern, get_teacher_owned_class
from app.services.student_import import (
    bulk_insert_student_accounts,
    describe_non_student_role,
    lookup_users_by_student_keys,
    validate_student_import_batch,
)

_CLASS_CODE_ALPHABET = string.ascii_uppercase + string.digits


def _generate_class_code() -> str:
    suffix = "".join(secrets.choice(_CLASS_CODE_ALPHABET) for _ in range(6))
    return f"CLS-{suffix}"


async def list_teacher_classes(
    db: AsyncSession,
    teacher: User,
) -> list[ClassListItemResponse]:
    stmt = (
        select(CourseClass)
        .where(CourseClass.teacher_id == teacher.id)
        .order_by(CourseClass.created_at.desc(), CourseClass.id.asc())
    )
    classes = list((await db.execute(stmt)).scalars().all())
    if not classes:
        return []

    class_ids = [c.id for c in classes]

    stu_cnt_rows = (
        await db.execute(
            select(ClassStudent.class_id, func.count(ClassStudent.id))
            .where(ClassStudent.class_id.in_(class_ids))
            .group_by(ClassStudent.class_id)
        )
    ).all()
    stu_cnt_map = {row[0]: int(row[1] or 0) for row in stu_cnt_rows}

    set_cnt_rows = (
        await db.execute(
            select(AssignmentSetClass.class_id, func.count(AssignmentSetClass.id))
            .where(AssignmentSetClass.class_id.in_(class_ids))
            .group_by(AssignmentSetClass.class_id)
        )
    ).all()
    set_cnt_map = {row[0]: int(row[1] or 0) for row in set_cnt_rows}

    return [
        ClassListItemResponse(
            id=c.id,
            teacher_id=c.teacher_id,
            name=c.name,
            class_code=c.class_code,
            description=c.description,
            student_count=stu_cnt_map.get(c.id, 0),
            set_count=set_cnt_map.get(c.id, 0),
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
        for c in classes
    ]


async def create_teacher_class(
    db: AsyncSession,
    teacher: User,
    req: ClassCreateRequest,
) -> ClassListItemResponse:
    now = datetime.now(UTC)
    name = req.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="班级名称不能为空",
        )
    raw_code = (req.class_code or "").strip().upper()
    class_code = raw_code or _generate_class_code()

    if raw_code:
        dup = (
            await db.execute(select(CourseClass.id).where(CourseClass.class_code == class_code))
        ).scalar_one_or_none()
        if dup is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"班级编号 {class_code} 已存在，请更换其他编号",
            )

    new_cls = CourseClass(
        teacher_id=teacher.id,
        name=name,
        class_code=class_code,
        description=req.description.strip(),
        created_at=now,
        updated_at=now,
    )
    db.add(new_cls)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="班级编号已存在，请重试",
        ) from exc

    await db.refresh(new_cls)
    return ClassListItemResponse(
        id=new_cls.id,
        teacher_id=new_cls.teacher_id,
        name=new_cls.name,
        class_code=new_cls.class_code,
        description=new_cls.description,
        student_count=0,
        set_count=0,
        created_at=new_cls.created_at,
        updated_at=new_cls.updated_at,
    )


async def update_teacher_class(
    db: AsyncSession,
    class_id: UUID,
    teacher: User,
    req: ClassUpdateRequest,
) -> ClassListItemResponse:
    cls = await get_teacher_owned_class(db, class_id, teacher)
    name = req.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="班级名称不能为空",
        )
    cls.name = name
    cls.description = req.description.strip()
    if req.class_code is not None and req.class_code.strip():
        new_code = req.class_code.strip().upper()
        if new_code != cls.class_code:
            dup = (
                await db.execute(
                    select(CourseClass.id).where(
                        CourseClass.class_code == new_code,
                        CourseClass.id != cls.id,
                    )
                )
            ).scalar_one_or_none()
            if dup is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"班级编号 {new_code} 已被其他班级占用",
                )
            cls.class_code = new_code
    cls.updated_at = datetime.now(UTC)

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="班级编号冲突，请更换其他编号",
        ) from exc
    await db.refresh(cls)

    stu_cnt = int(
        (
            await db.execute(
                select(func.count(ClassStudent.id)).where(ClassStudent.class_id == cls.id)
            )
        ).scalar_one()
        or 0
    )
    set_cnt = int(
        (
            await db.execute(
                select(func.count(AssignmentSetClass.id)).where(
                    AssignmentSetClass.class_id == cls.id
                )
            )
        ).scalar_one()
        or 0
    )
    return ClassListItemResponse(
        id=cls.id,
        teacher_id=cls.teacher_id,
        name=cls.name,
        class_code=cls.class_code,
        description=cls.description,
        student_count=stu_cnt,
        set_count=set_cnt,
        created_at=cls.created_at,
        updated_at=cls.updated_at,
    )


async def delete_teacher_class(
    db: AsyncSession,
    class_id: UUID,
    teacher: User,
) -> None:
    cls = await get_teacher_owned_class(db, class_id, teacher)
    await db.delete(cls)
    await db.commit()


async def get_teacher_class_detail(
    db: AsyncSession,
    class_id: UUID,
    teacher: User,
) -> ClassDetailResponse:
    cls = await get_teacher_owned_class(db, class_id, teacher)

    mem_stmt = (
        select(ClassStudent)
        .options(selectinload(ClassStudent.student))
        .where(ClassStudent.class_id == cls.id)
        .order_by(ClassStudent.joined_at.asc(), ClassStudent.id.asc())
    )
    memberships = list((await db.execute(mem_stmt)).scalars().all())
    memberships.sort(
        key=lambda m: (
            (m.student.student_no or m.student.username or ""),
            m.student.display_name,
        )
    )
    student_ids = [m.student_id for m in memberships]

    student_dtos = [
        ClassStudentItemDTO(
            student_id=m.student_id,
            username=m.student.username,
            display_name=m.student.display_name,
            student_no=m.student.student_no,
            joined_at=m.joined_at,
        )
        for m in memberships
    ]

    # 查询分配到该班级的全部套题，并通过 SQL 聚合本班完成进度（避免跨班加载全部 SetSubmission）
    link_stmt = (
        select(AssignmentSetClass)
        .options(selectinload(AssignmentSetClass.assignment_set))
        .where(AssignmentSetClass.class_id == cls.id)
        .order_by(AssignmentSetClass.assigned_at.desc())
    )
    links = list((await db.execute(link_stmt)).scalars().all())
    set_ids = [lk.set_id for lk in links]

    item_cnt_map: dict[UUID, int] = {}
    sub_agg_map: dict[UUID, tuple[int, int, int]] = {}
    if set_ids:
        item_cnt_rows = (
            await db.execute(
                select(AssignmentSetItem.set_id, func.count(AssignmentSetItem.id))
                .where(AssignmentSetItem.set_id.in_(set_ids))
                .group_by(AssignmentSetItem.set_id)
            )
        ).all()
        item_cnt_map = {row[0]: int(row[1] or 0) for row in item_cnt_rows}

        if student_ids:
            sub_agg_rows = (
                await db.execute(
                    select(
                        SetSubmission.set_id,
                        func.count(
                            case(
                                (
                                    or_(
                                        SetSubmission.status.in_(
                                            (
                                                SetSubmissionStatus.PENDING_TEACHER.value,
                                                SetSubmissionStatus.CORRECT.value,
                                                SetSubmissionStatus.RETURNED.value,
                                            )
                                        ),
                                        SetSubmission.attempt_count > 0,
                                    ),
                                    1,
                                ),
                                else_=None,
                            )
                        ),
                        func.count(
                            case(
                                (
                                    SetSubmission.status
                                    == SetSubmissionStatus.PENDING_TEACHER.value,
                                    1,
                                ),
                                else_=None,
                            )
                        ),
                        func.count(
                            case(
                                (
                                    SetSubmission.status == SetSubmissionStatus.CORRECT.value,
                                    1,
                                ),
                                else_=None,
                            )
                        ),
                    )
                    .where(
                        SetSubmission.set_id.in_(set_ids),
                        SetSubmission.student_id.in_(student_ids),
                    )
                    .group_by(SetSubmission.set_id)
                )
            ).all()
            sub_agg_map = {
                row[0]: (int(row[1] or 0), int(row[2] or 0), int(row[3] or 0))
                for row in sub_agg_rows
            }

    assigned_sets: list[ClassAssignedSetSummaryDTO] = []
    for lk in links:
        aset = lk.assignment_set
        submitted_cnt, pending_cnt, correct_cnt = sub_agg_map.get(aset.id, (0, 0, 0))
        assigned_sets.append(
            ClassAssignedSetSummaryDTO(
                set_id=aset.id,
                title=aset.title,
                deadline=aset.deadline,
                is_published=aset.is_published,
                item_count=item_cnt_map.get(aset.id, 0),
                total_students=len(student_ids),
                submitted_count=submitted_cnt,
                pending_teacher_count=pending_cnt,
                correct_count=correct_cnt,
                assigned_at=lk.assigned_at,
            )
        )

    return ClassDetailResponse(
        id=cls.id,
        teacher_id=cls.teacher_id,
        name=cls.name,
        class_code=cls.class_code,
        description=cls.description,
        student_count=len(student_dtos),
        set_count=len(assigned_sets),
        created_at=cls.created_at,
        updated_at=cls.updated_at,
        students=student_dtos,
        assigned_sets=assigned_sets,
    )


async def batch_add_students_to_class(
    db: AsyncSession,
    class_id: UUID,
    teacher: User,
    req: ClassStudentBatchAddRequest,
) -> ClassStudentBatchAddResponse:
    """批量导入/添加学生到班级：不存在的学号自动建号（密码=学号）并入班，已存在学生直接入班。"""
    cls = await get_teacher_owned_class(db, class_id, teacher)

    valid_candidates, _, invalid_items = validate_student_import_batch(
        req.students,
        record_batch_dups_as_skipped=False,
    )
    if not valid_candidates:
        return ClassStudentBatchAddResponse(
            invalid_count=len(invalid_items),
            invalid_items=invalid_items,
        )

    user_by_key = await lookup_users_by_student_keys(db, [c[0] for c in valid_candidates])

    to_create: list[tuple[str, str]] = []
    matched_students: list[tuple[str, User]] = []
    for stu_no, disp in valid_candidates:
        found = user_by_key.get(stu_no)
        if found is None:
            to_create.append((stu_no, disp))
        elif found.role != UserRole.STUDENT.value:
            invalid_items.append(
                StudentImportInvalidItem(
                    student_no=stu_no,
                    reason=f"该账号为{describe_non_student_role(found.role)}，无法加入学生班级",
                )
            )
        else:
            matched_students.append((stu_no, found))

    now = datetime.now(UTC)
    created_nos: list[str] = []
    target_students: list[tuple[str, UUID]] = [(sno, u.id) for sno, u in matched_students]
    if to_create:
        inserted_by_username = await bulk_insert_student_accounts(db, to_create, now=now)
        missing_nos: list[str] = []
        for stu_no, _ in to_create:
            if stu_no in inserted_by_username:
                created_nos.append(stu_no)
                target_students.append((stu_no, inserted_by_username[stu_no]))
            else:
                missing_nos.append(stu_no)

        if missing_nos:
            # 并发请求抢先建号时，回查已存在账号并纳入班级成员校验
            concurrent_map = await lookup_users_by_student_keys(db, missing_nos)
            for stu_no in missing_nos:
                cu = concurrent_map.get(stu_no)
                if cu is None:
                    continue
                if cu.role != UserRole.STUDENT.value:
                    invalid_items.append(
                        StudentImportInvalidItem(
                            student_no=stu_no,
                            reason=f"该账号为{describe_non_student_role(cu.role)}，无法加入学生班级",
                        )
                    )
                else:
                    target_students.append((stu_no, cu.id))

    added_nos: list[str] = []
    already_nos: list[str] = []
    if target_students:
        membership_rows = [
            {
                "id": uuid4(),
                "class_id": cls.id,
                "student_id": uid,
                "joined_at": now,
            }
            for _, uid in target_students
        ]
        inserted_member_ids = set(
            (
                await db.execute(
                    pg_insert(ClassStudent)
                    .values(membership_rows)
                    .on_conflict_do_nothing(index_elements=["class_id", "student_id"])
                    .returning(ClassStudent.student_id)
                )
            )
            .scalars()
            .all()
        )
        for stu_no, uid in target_students:
            if uid in inserted_member_ids:
                added_nos.append(stu_no)
            else:
                already_nos.append(stu_no)

    cls.updated_at = now
    await db.commit()

    return ClassStudentBatchAddResponse(
        created_accounts_count=len(created_nos),
        added_to_class_count=len(added_nos),
        already_in_class_count=len(already_nos),
        invalid_count=len(invalid_items),
        created_student_nos=created_nos,
        added_student_nos=added_nos,
        already_in_class_nos=already_nos,
        invalid_items=invalid_items,
    )


async def add_student_ids_to_class(
    db: AsyncSession,
    class_id: UUID,
    teacher: User,
    req: ClassAddStudentIdsRequest,
) -> ClassStudentBatchAddResponse:
    """勾选系统已有学生账号加入指定班级。"""
    cls = await get_teacher_owned_class(db, class_id, teacher)
    unique_ids = list(dict.fromkeys(req.student_ids))
    users = list(
        (
            await db.execute(
                select(User).where(User.id.in_(unique_ids), User.role == UserRole.STUDENT.value)
            )
        )
        .scalars()
        .all()
    )
    if not users:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="未找到有效的学生账号",
        )

    now = datetime.now(UTC)
    membership_rows = [
        {
            "id": uuid4(),
            "class_id": cls.id,
            "student_id": u.id,
            "joined_at": now,
        }
        for u in users
    ]
    inserted_ids = set(
        (
            await db.execute(
                pg_insert(ClassStudent)
                .values(membership_rows)
                .on_conflict_do_nothing(index_elements=["class_id", "student_id"])
                .returning(ClassStudent.student_id)
            )
        )
        .scalars()
        .all()
    )
    added_nos: list[str] = []
    already_nos: list[str] = []
    for u in users:
        label = u.student_no or u.username
        if u.id in inserted_ids:
            added_nos.append(label)
        else:
            already_nos.append(label)

    cls.updated_at = now
    await db.commit()
    return ClassStudentBatchAddResponse(
        created_accounts_count=0,
        added_to_class_count=len(added_nos),
        already_in_class_count=len(already_nos),
        invalid_count=0,
        created_student_nos=[],
        added_student_nos=added_nos,
        already_in_class_nos=already_nos,
        invalid_items=[],
    )


async def remove_student_from_class(
    db: AsyncSession,
    class_id: UUID,
    student_id: UUID,
    teacher: User,
) -> None:
    cls = await get_teacher_owned_class(db, class_id, teacher)
    membership = (
        await db.execute(
            select(ClassStudent).where(
                ClassStudent.class_id == cls.id,
                ClassStudent.student_id == student_id,
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该学生不在此班级中")
    await db.delete(membership)
    cls.updated_at = datetime.now(UTC)
    await db.commit()


async def list_available_students_for_class(
    db: AsyncSession,
    class_id: UUID,
    teacher: User,
    keyword: str | None = None,
    limit: int = 50,
) -> list[AvailableStudentDTO]:
    """查询系统中尚未加入该班级的学生账号，支持按学号或姓名模糊检索。"""
    cls = await get_teacher_owned_class(db, class_id, teacher)
    enrolled_subq = select(ClassStudent.student_id).where(ClassStudent.class_id == cls.id)
    stmt = (
        select(User)
        .where(
            User.role == UserRole.STUDENT.value,
            User.id.notin_(enrolled_subq),
        )
        .order_by(User.student_no.asc().nulls_last(), User.username.asc())
        .limit(limit)
    )
    kw = (keyword or "").strip()
    if kw:
        pattern = build_ilike_pattern(kw)
        stmt = stmt.where(
            or_(
                User.username.ilike(pattern, escape="\\"),
                User.display_name.ilike(pattern, escape="\\"),
                User.student_no.ilike(pattern, escape="\\"),
            )
        )
    students = list((await db.execute(stmt)).scalars().all())
    return [
        AvailableStudentDTO(
            id=u.id,
            username=u.username,
            display_name=u.display_name,
            student_no=u.student_no,
        )
        for u in students
    ]


async def reset_class_student_password(
    db: AsyncSession,
    class_id: UUID,
    student_id: UUID,
    teacher: User,
) -> ClassStudentResetPasswordResponse:
    """任课教师将本班指定学生的登录密码重置为初始学号/账号。"""
    cls = await get_teacher_owned_class(db, class_id, teacher)
    membership = (
        await db.execute(
            select(ClassStudent)
            .options(selectinload(ClassStudent.student))
            .where(
                ClassStudent.class_id == cls.id,
                ClassStudent.student_id == student_id,
            )
        )
    ).scalar_one_or_none()
    if membership is None or membership.student is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该学生不在此班级中")

    student = membership.student
    if student.role != UserRole.STUDENT.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="仅允许对学生账号执行密码重置",
        )

    # C-01 跨租户防越权：若该学生同时加入了其他教师的班级，禁止当前教师擅自重置其全局密码
    other_teacher_class = (
        await db.execute(
            select(CourseClass.id)
            .join(ClassStudent, ClassStudent.class_id == CourseClass.id)
            .where(
                ClassStudent.student_id == student.id,
                CourseClass.teacher_id != teacher.id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if other_teacher_class is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="该学生同时归属于其他教师的班级，为防范跨班越权，请由系统管理员统一重置密码",
        )

    now = datetime.now(UTC)
    reset_plain = (student.student_no or student.username).strip()
    student.password_hash = await asyncio.to_thread(hash_password, reset_plain)
    student.token_valid_after = now
    student.updated_at = now
    await db.commit()
    return ClassStudentResetPasswordResponse(
        student_id=student.id,
        username=student.username,
        display_name=student.display_name,
        reset_password_hint=reset_plain,
        message=(
            f"已将 {student.display_name}（{student.username}）的登录密码"
            f"重置为初始学号 {reset_plain}，旧登录凭证已失效"
        ),
    )
