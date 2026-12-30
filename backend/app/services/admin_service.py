"""系统管理员（admin）账号管理、系统看板聚合与运维维护业务服务。"""

from __future__ import annotations

import asyncio
import logging
import secrets
import string
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.security import hash_password
from app.models import (
    Assignment,
    AssignmentSet,
    CourseClass,
    ReviewReport,
    SetSubmission,
    SolutionPost,
    Submission,
    TeacherReview,
    User,
)
from app.schemas.admin import (
    AdminDailySubmissionPoint,
    AdminDashboardResponse,
    AdminResetPasswordRequest,
    AdminResetPasswordResponse,
    AdminRevokeTokensResponse,
    AdminSandboxCleanupResponse,
    AdminSystemHealthDTO,
    AdminUserCreateRequest,
    AdminUserItemDTO,
    AdminUserListResponse,
    AdminUserUpdateRequest,
    AdminZombieRecoveryResponse,
)
from app.schemas.enums import (
    AssignmentScope,
    SetSubmissionStatus,
    SubmissionStatus,
    UserRole,
)
from app.services._common import build_ilike_pattern
from app.services.review_service import recover_zombie_reviews_with_ids
from review_engine.sandbox_runner import (
    cleanup_orphan_containers_with_ids,
    cleanup_stale_runtime_dirs,
    inspect_sandbox_health,
)
from review_engine.static_analyzer import ensure_ruff_available

logger = logging.getLogger(__name__)
_TEMP_PWD_ALPHABET = string.ascii_letters + string.digits


async def _ensure_not_last_admin_locked(
    db: AsyncSession,
    *,
    detail: str,
) -> None:
    """按主键升序锁住全部管理员行，防止并发降权/删除导致系统无管理员可用。"""
    admin_ids = list(
        (
            await db.execute(
                select(User.id)
                .where(User.role == UserRole.ADMIN.value)
                .order_by(User.id.asc())
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if len(admin_ids) <= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        )


def _generate_temporary_password(length: int = 10) -> str:
    """生成高熵随机临时密码（至少含字母与数字，避免使用公开学号）。"""
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        *(secrets.choice(_TEMP_PWD_ALPHABET) for _ in range(max(4, length - 3))),
    ]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _inspect_runtime_dir_stats(runtime_dir: Path) -> tuple[int, int]:
    """统计宿主机沙箱临时运行目录下的子项数量与总字节数。"""
    if not runtime_dir.exists() or not runtime_dir.is_dir():
        return 0, 0
    entries = 0
    total_bytes = 0
    try:
        for child in runtime_dir.iterdir():
            entries += 1
            if child.is_file():
                try:
                    total_bytes += child.stat().st_size
                except OSError:
                    pass
            elif child.is_dir():
                for fp in child.rglob("*"):
                    if fp.is_file():
                        try:
                            total_bytes += fp.stat().st_size
                        except OSError:
                            pass
    except OSError:
        return entries, total_bytes
    return entries, total_bytes


def _check_ruff_ok() -> bool:
    try:
        ensure_ruff_available()
        return True
    except Exception:
        return False


async def get_admin_dashboard(
    session_factory: async_sessionmaker[AsyncSession],
) -> AdminDashboardResponse:
    """聚合系统运行看板：账号统计、业务规模、评审质量、14 日趋势与实时基础设施健康状态。"""
    now = datetime.now(UTC)
    zombie_cutoff = now - timedelta(seconds=settings.ZOMBIE_REVIEW_TIMEOUT_SEC)
    trend_start = (now - timedelta(days=13)).replace(hour=0, minute=0, second=0, microsecond=0)

    db_status = "ok"
    admin_cnt = teacher_cnt = student_cnt = total_users = 0
    total_classes = total_public_asgs = total_bank_problems = total_sets = total_solutions = 0
    sub_status_counts: dict[str, int] = {}
    total_submissions = zombie_cnt = active_reviewing_cnt = pending_teacher_subs = 0
    total_set_subs = pending_teacher_sets = 0
    total_reports = degraded_reports = guardrail_cnt = 0
    avg_ai_score: float | None = None
    avg_final_score: float | None = None
    trend_rows: list[Any] = []

    try:
        async with session_factory() as db:
            # 1. 账号角色统计
            role_rows = (
                await db.execute(select(User.role, func.count(User.id)).group_by(User.role))
            ).all()
            role_map = {str(r): int(cnt) for r, cnt in role_rows}
            admin_cnt = role_map.get(UserRole.ADMIN.value, 0)
            teacher_cnt = role_map.get(UserRole.TEACHER.value, 0)
            student_cnt = role_map.get(UserRole.STUDENT.value, 0)
            total_users = sum(role_map.values())

            # 2. 教学资产规模（单条标量子查询合并班级/套题/题解计数）
            asset_counts = (
                await db.execute(
                    select(
                        select(func.count(CourseClass.id)).scalar_subquery(),
                        select(func.count(AssignmentSet.id)).scalar_subquery(),
                        select(func.count(SolutionPost.id)).scalar_subquery(),
                    )
                )
            ).one()
            total_classes = int(asset_counts[0] or 0)
            total_sets = int(asset_counts[1] or 0)
            total_solutions = int(asset_counts[2] or 0)

            scope_rows = (
                await db.execute(
                    select(Assignment.scope, func.count(Assignment.id)).group_by(Assignment.scope)
                )
            ).all()
            scope_map = {str(sc): int(cnt) for sc, cnt in scope_rows}
            total_public_asgs = scope_map.get(AssignmentScope.PUBLIC.value, 0) + scope_map.get(
                AssignmentScope.STANDALONE.value, 0
            )
            total_bank_problems = scope_map.get(AssignmentScope.BANK.value, 0)

            # 3. 提交与终审状态统计
            sub_rows = (
                await db.execute(
                    select(
                        Submission.status,
                        func.count(Submission.id),
                        func.sum(
                            case(
                                (
                                    (Submission.status == SubmissionStatus.AI_REVIEWING.value)
                                    & (Submission.created_at < zombie_cutoff),
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                    ).group_by(Submission.status)
                )
            ).all()
            sub_status_counts = {str(st): int(cnt) for st, cnt, _ in sub_rows}
            total_submissions = sum(sub_status_counts.values())
            zombie_cnt = sum(int(z or 0) for _, _, z in sub_rows)
            active_reviewing_cnt = max(
                0,
                sub_status_counts.get(SubmissionStatus.AI_REVIEWING.value, 0) - zombie_cnt,
            )
            pending_teacher_subs = sub_status_counts.get(SubmissionStatus.PENDING_TEACHER.value, 0)

            set_sub_rows = (
                await db.execute(
                    select(SetSubmission.status, func.count(SetSubmission.id)).group_by(
                        SetSubmission.status
                    )
                )
            ).all()
            set_sub_map = {str(st): int(cnt) for st, cnt in set_sub_rows}
            total_set_subs = sum(set_sub_map.values())
            pending_teacher_sets = set_sub_map.get(SetSubmissionStatus.PENDING_TEACHER.value, 0)

            # 4. AI 评审报告质量指标（单次扫描合并总计、降级、均分与护栏触发次数）
            rep_agg = (
                await db.execute(
                    select(
                        func.count(ReviewReport.id),
                        func.sum(case((ReviewReport.is_degraded.is_(True), 1), else_=0)),
                        func.avg(ReviewReport.ai_score),
                        func.sum(
                            case(
                                (
                                    ReviewReport.guardrail_audit["l1_l2_triggered"].astext
                                    == "true",
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                    )
                )
            ).first()
            total_reports = int(rep_agg[0] or 0) if rep_agg else 0
            degraded_reports = int(rep_agg[1] or 0) if rep_agg and rep_agg[1] is not None else 0
            avg_ai_score = (
                round(float(rep_agg[2]), 2) if rep_agg and rep_agg[2] is not None else None
            )
            guardrail_cnt = int(rep_agg[3] or 0) if rep_agg and rep_agg[3] is not None else 0

            avg_final_raw = (
                await db.execute(
                    select(func.avg(TeacherReview.final_score)).where(
                        TeacherReview.final_score.is_not(None)
                    )
                )
            ).scalar()
            avg_final_score = round(float(avg_final_raw), 2) if avg_final_raw is not None else None

            # 5. 近 14 天每日提交趋势
            day_col = func.date_trunc("day", Submission.created_at)
            trend_rows = list(
                (
                    await db.execute(
                        select(
                            day_col.label("day"),
                            func.count(Submission.id).label("total"),
                            func.sum(
                                case(
                                    (
                                        Submission.status.in_(
                                            (
                                                SubmissionStatus.CORRECT.value,
                                                SubmissionStatus.PENDING_TEACHER.value,
                                                SubmissionStatus.AI_PASSED.value,
                                            )
                                        ),
                                        1,
                                    ),
                                    else_=0,
                                )
                            ).label("passed"),
                            func.sum(
                                case(
                                    (
                                        Submission.status.in_(
                                            (
                                                SubmissionStatus.AI_REJECTED.value,
                                                SubmissionStatus.FAILED.value,
                                                SubmissionStatus.RETURNED.value,
                                            )
                                        ),
                                        1,
                                    ),
                                    else_=0,
                                )
                            ).label("bad"),
                        )
                        .where(Submission.created_at >= trend_start)
                        .group_by(day_col)
                        .order_by(day_col.asc())
                    )
                ).all()
            )
    except SQLAlchemyError as exc:
        logger.error("管理员看板数据库查询异常: %s", exc)
        db_status = "error"

    trend_by_date: dict[str, tuple[int, int, int]] = {}
    for row in trend_rows:
        dt_val = row.day
        if isinstance(dt_val, datetime):
            key = dt_val.strftime("%Y-%m-%d")
            trend_by_date[key] = (int(row.total or 0), int(row.passed or 0), int(row.bad or 0))

    daily_trend: list[AdminDailySubmissionPoint] = []
    for offset in range(14):
        d = (trend_start + timedelta(days=offset)).strftime("%Y-%m-%d")
        tot, pas, bad = trend_by_date.get(d, (0, 0, 0))
        daily_trend.append(
            AdminDailySubmissionPoint(
                date=d,
                total_submissions=tot,
                passed_submissions=pas,
                failed_or_rejected=bad,
            )
        )

    # 6. 基础设施健康探测（全部脱离 DB 会话在线程池/异步执行）
    sb_health: dict[str, Any] = await inspect_sandbox_health(
        max_age_sec=settings.ORPHAN_CONTAINER_MAX_AGE_SEC
    )
    runtime_entries, runtime_bytes = await asyncio.to_thread(
        _inspect_runtime_dir_stats, settings.runtime_dir
    )
    ruff_ok = await asyncio.to_thread(_check_ruff_ok)
    llm_configured = settings.llm_api_key_configured

    health = AdminSystemHealthDTO(
        app_env=settings.APP_ENV,
        database_status="ok" if db_status == "ok" else "error",
        docker_status="ok" if sb_health.get("docker_ok") else "error",
        sandbox_image=settings.SANDBOX_IMAGE,
        sandbox_image_ready=bool(sb_health.get("image_ready", False)),
        active_sandbox_containers=int(sb_health.get("active_containers", 0)),
        orphan_sandbox_containers=int(sb_health.get("orphan_containers", 0)),
        runtime_dir_path=str(settings.runtime_dir),
        runtime_dir_entries=runtime_entries,
        runtime_dir_bytes=runtime_bytes,
        ruff_available=ruff_ok,
        llm_model=settings.LLM_MODEL,
        llm_configured=llm_configured,
        review_concurrency_limit=settings.REVIEW_CONCURRENCY_LIMIT,
        sandbox_concurrency_limit=settings.SANDBOX_CONCURRENCY_LIMIT,
        zombie_review_timeout_sec=settings.ZOMBIE_REVIEW_TIMEOUT_SEC,
        orphan_container_max_age_sec=settings.ORPHAN_CONTAINER_MAX_AGE_SEC,
    )

    return AdminDashboardResponse(
        generated_at=now,
        total_users=total_users,
        admin_count=admin_cnt,
        teacher_count=teacher_cnt,
        student_count=student_cnt,
        total_classes=total_classes,
        total_public_assignments=total_public_asgs,
        total_bank_problems=total_bank_problems,
        total_assignment_sets=total_sets,
        total_solution_posts=total_solutions,
        total_submissions=total_submissions,
        total_set_submissions=total_set_subs,
        submission_status_counts=sub_status_counts,
        zombie_reviewing_count=zombie_cnt,
        active_reviewing_count=active_reviewing_cnt,
        pending_teacher_submissions=pending_teacher_subs,
        pending_teacher_sets=pending_teacher_sets,
        total_review_reports=total_reports,
        degraded_reports_count=degraded_reports,
        guardrail_triggered_count=guardrail_cnt,
        avg_ai_score=avg_ai_score,
        avg_final_score=avg_final_score,
        daily_trend=daily_trend,
        health=health,
    )


async def list_admin_users(
    db: AsyncSession,
    *,
    role: UserRole | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> AdminUserListResponse:
    """分页检索全站用户账号列表。"""
    role_rows = (
        await db.execute(select(User.role, func.count(User.id)).group_by(User.role))
    ).all()
    role_map = {str(r): int(cnt) for r, cnt in role_rows}

    filters: list[Any] = []
    if role is not None:
        filters.append(User.role == role.value)
    kw = (keyword or "").strip()
    if kw:
        pattern = build_ilike_pattern(kw)
        filters.append(
            or_(
                User.username.ilike(pattern, escape="\\"),
                User.display_name.ilike(pattern, escape="\\"),
                User.student_no.ilike(pattern, escape="\\"),
                User.phone.ilike(pattern, escape="\\"),
            )
        )

    total_stmt = select(func.count(User.id))
    list_stmt = select(User).order_by(User.created_at.desc(), User.username.asc())
    if filters:
        total_stmt = total_stmt.where(*filters)
        list_stmt = list_stmt.where(*filters)

    total = int((await db.execute(total_stmt)).scalar() or 0)
    offset = (page - 1) * page_size
    rows = list((await db.execute(list_stmt.offset(offset).limit(page_size))).scalars().all())

    return AdminUserListResponse(
        items=[AdminUserItemDTO.model_validate(u) for u in rows],
        total=total,
        page=page,
        page_size=page_size,
        admin_count=role_map.get(UserRole.ADMIN.value, 0),
        teacher_count=role_map.get(UserRole.TEACHER.value, 0),
        student_count=role_map.get(UserRole.STUDENT.value, 0),
    )


async def create_admin_user(
    db: AsyncSession,
    req: AdminUserCreateRequest,
) -> AdminUserItemDTO:
    """管理员创建教师、学生或管理员账号。"""
    dup_conditions = [User.username == req.username]
    if req.phone:
        dup_conditions.append(User.phone == req.phone)

    existing = list((await db.execute(select(User).where(or_(*dup_conditions)))).scalars().all())
    for u in existing:
        if u.username == req.username:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"账号 {req.username} 已存在",
            )
        if req.phone and u.phone == req.phone:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"手机号 {req.phone} 已被其他账号绑定",
            )

    pw_hash = await asyncio.to_thread(hash_password, req.password)
    now = datetime.now(UTC)
    new_user = User(
        username=req.username,
        display_name=req.display_name,
        student_no=req.student_no if req.role == UserRole.STUDENT else None,
        phone=req.phone,
        password_hash=pw_hash,
        role=req.role.value,
        created_at=now,
        updated_at=now,
    )
    db.add(new_user)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="账号或手机号已存在",
        ) from exc

    await db.refresh(new_user)
    return AdminUserItemDTO.model_validate(new_user)


async def update_admin_user(
    db: AsyncSession,
    user_id: UUID,
    admin_user: User,
    req: AdminUserUpdateRequest,
) -> AdminUserItemDTO:
    """管理员编辑指定账号的基础资料与角色（严防移除或降权最后一个管理员）。"""
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标账号不存在")

    if target.id == admin_user.id and req.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能修改当前登录管理员自身的角色",
        )

    if target.role == UserRole.ADMIN.value and req.role != UserRole.ADMIN:
        await _ensure_not_last_admin_locked(
            db,
            detail="系统至少需保留 1 个管理员账号，无法降权最后一个管理员",
        )

    if req.phone and req.phone != target.phone:
        dup_phone = (
            await db.execute(select(User.id).where(User.phone == req.phone, User.id != target.id))
        ).scalar_one_or_none()
        if dup_phone is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"手机号 {req.phone} 已被其他账号绑定",
            )

    role_changed = target.role != req.role.value
    target.display_name = req.display_name
    target.role = req.role.value
    target.phone = req.phone
    target.student_no = (
        (req.student_no or target.username[:32]) if req.role == UserRole.STUDENT else None
    )
    now = datetime.now(UTC)
    if role_changed:
        # 角色变化立即吊销旧 JWT，确保新权限即时生效
        target.token_valid_after = now
    target.updated_at = now

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="手机号与其他账号冲突",
        ) from exc

    await db.refresh(target)
    return AdminUserItemDTO.model_validate(target)


async def reset_user_password_by_admin(
    db: AsyncSession,
    user_id: UUID,
    req: AdminResetPasswordRequest,
) -> AdminResetPasswordResponse:
    """管理员重置任意账号密码（留空自动生成随机临时密码）并立即吊销其历史 JWT。"""
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标账号不存在")

    plain_pwd = (
        req.new_password.strip()
        if req.new_password and req.new_password.strip()
        else _generate_temporary_password(10)
    )
    if len(plain_pwd) < 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="密码长度至少为 5 位",
        )

    now = datetime.now(UTC)
    target.password_hash = await asyncio.to_thread(hash_password, plain_pwd)
    target.token_valid_after = now
    target.updated_at = now
    await db.commit()

    return AdminResetPasswordResponse(
        user_id=target.id,
        username=target.username,
        display_name=target.display_name,
        temporary_password=plain_pwd,
        revoked_existing_tokens=True,
        message=f"已重置 {target.display_name}（{target.username}）密码并吊销既有登录凭证",
    )


async def revoke_user_tokens_by_admin(
    db: AsyncSession,
    user_id: UUID,
) -> AdminRevokeTokensResponse:
    """强制指定用户所有已签发 JWT 立即失效（强制下线）。"""
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标账号不存在")

    now = datetime.now(UTC)
    target.token_valid_after = now
    target.updated_at = now
    await db.commit()
    return AdminRevokeTokensResponse(
        user_id=target.id,
        username=target.username,
        token_valid_after=now,
        message=f"已强制注销 {target.display_name}（{target.username}）的全部既有会话",
    )


async def delete_admin_user(
    db: AsyncSession,
    user_id: UUID,
    admin_user: User,
) -> None:
    """管理员删除账号（禁止删除自己或最后一个管理员）。"""
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标账号不存在")

    if target.id == admin_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能删除当前登录的管理员账号",
        )

    if target.role == UserRole.ADMIN.value:
        await _ensure_not_last_admin_locked(
            db,
            detail="系统至少需保留 1 个管理员账号",
        )

    # 预检查未配置 CASCADE 的外键归属（assignments.teacher_id / teacher_reviews.teacher_id）
    owned_asg_id = (
        await db.execute(
            select(Assignment.id).where(Assignment.teacher_id == target.id).limit(1)
        )
    ).scalar_one_or_none()
    if owned_asg_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该账号下仍有关联的课程作业或题库题目，请先清理或交接后再删除账号",
        )
    authored_review_id = (
        await db.execute(
            select(TeacherReview.id).where(TeacherReview.teacher_id == target.id).limit(1)
        )
    ).scalar_one_or_none()
    if authored_review_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该账号存在历史教师终审归档记录，为保留教学审计追踪无法直接删除",
        )

    await db.delete(target)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该账号仍存在关联业务数据，无法直接删除",
        ) from exc
    logger.info("管理员 %s 已删除账号 %s (%s)", admin_user.username, target.username, target.role)


async def trigger_admin_zombie_recovery(
    session_factory: async_sessionmaker[AsyncSession],
) -> AdminZombieRecoveryResponse:
    """管理员手动触发僵尸 ai_reviewing 提交记录回收。"""
    recovered_ids = await recover_zombie_reviews_with_ids(session_factory=session_factory)
    recovered_count = len(recovered_ids)
    return AdminZombieRecoveryResponse(
        recovered_count=recovered_count,
        recovered_submission_ids=recovered_ids,
        message=(
            f"已成功回收 {recovered_count} 条超时的僵尸评审记录"
            if recovered_count
            else "当前无超时的僵尸评审记录，队列状态健康"
        ),
    )


async def trigger_admin_sandbox_cleanup() -> AdminSandboxCleanupResponse:
    """管理员手动触发沙箱孤儿容器清理与宿主机过期临时运行目录清理。"""
    removed_container_ids = await cleanup_orphan_containers_with_ids(
        max_age_sec=settings.ORPHAN_CONTAINER_MAX_AGE_SEC
    )
    removed_containers = len(removed_container_ids)
    removed_dirs, freed_bytes = await cleanup_stale_runtime_dirs(
        max_age_sec=settings.ORPHAN_CONTAINER_MAX_AGE_SEC,
        runtime_dir=settings.runtime_dir,
    )
    return AdminSandboxCleanupResponse(
        removed_containers_count=removed_containers,
        removed_container_ids=removed_container_ids,
        removed_runtime_dirs_count=removed_dirs,
        freed_bytes=freed_bytes,
        message=(
            f"清理完成：移除孤儿容器 {removed_containers} 个，"
            f"清理过期临时目录 {removed_dirs} 个（释放 {freed_bytes} 字节）"
        ),
    )
