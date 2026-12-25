"""公开题目列表与学生个人中心（个人信息、我的班级、我的题目、提交记录）聚合服务。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assignment import Assignment
from app.models.submission import Submission
from app.models.user import User
from app.schemas.auth import UserProfileResponse
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentPolicyLevel,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    TeacherDecision,
    UserRole,
)
from app.schemas.profile import (
    ProfileOverviewResponse,
    ProfileProblemItemDTO,
    ProfileProblemListResponse,
    ProfileStatsDTO,
    ProfileSubmissionItemDTO,
    ProfileSubmissionListResponse,
    PublicProblemItemDTO,
    PublicProblemListResponse,
    ScoreTrendPointDTO,
    StudentClassSummaryDTO,
)
from app.services.assignment_service import (
    _fetch_assignment_aggregates,
    _fetch_student_latest_progress,
)
from review_engine.schemas import compute_hidden_test_status

PublicProblemStatusFilter = Literal["all", "passed", "attempted", "unsubmitted"]
PublicProblemSortBy = Literal["default", "pass_rate_desc", "participants_desc", "newest"]
ProfileProblemScope = Literal["submitted", "passed", "unpassed", "all"]


def _ensure_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _format_entry_hint_text(language: str, entry_signature: dict[str, object] | None) -> str:
    if language == AssignmentLanguage.PYTHON.value and isinstance(entry_signature, dict):
        fn_name = str(entry_signature.get("name") or "")
        return f"python 函数模式 def {fn_name}"
    return f"{language} main stdin stdout"


def _build_profile_submission_dto(sub: Submission) -> ProfileSubmissionItemDTO:
    rep = sub.review_report
    tr = sub.teacher_review
    asg = sub.assignment

    hidden_status = None
    if rep is not None:
        raw_cases = asg.test_cases_config or []
        config_hidden_total = sum(
            1 for c in raw_cases if isinstance(c, dict) and not bool(c.get("is_public", True))
        )
        effective_hidden_total = max(int(rep.hidden_total_count or 0), config_hidden_total)
        tests_evaluated = isinstance(rep.tool_evidence, dict) and isinstance(
            rep.tool_evidence.get("tests"), dict
        )
        hidden_status = compute_hidden_test_status(
            int(rep.hidden_passed_count or 0),
            effective_hidden_total,
            evaluated=tests_evaluated,
        )

    return ProfileSubmissionItemDTO(
        id=sub.id,
        assignment_id=sub.assignment_id,
        assignment_title=asg.title,
        language=AssignmentLanguage(asg.language),
        max_score=float(asg.max_score),
        version_no=sub.version_no,
        filename=sub.filename,
        status=SubmissionStatus(sub.status),
        ai_score=float(rep.ai_score) if rep is not None else None,
        passed_ai_gate=rep.passed_ai_gate if rep is not None else None,
        public_passed_count=rep.public_passed_count if rep is not None else None,
        public_total_count=rep.public_total_count if rep is not None else None,
        hidden_test_status=hidden_status,
        short_circuited=rep.short_circuited if rep is not None else False,
        signature_gated=rep.signature_gated if rep is not None else False,
        is_degraded=rep.is_degraded if rep is not None else False,
        final_score=(
            float(tr.final_score) if (tr is not None and tr.final_score is not None) else None
        ),
        teacher_decision=TeacherDecision(tr.decision) if tr is not None else None,
        teacher_comment=tr.teacher_comment if tr is not None else None,
        created_at=sub.created_at,
        reviewed_at=tr.reviewed_at if tr is not None else None,
    )


async def list_public_problems(
    db: AsyncSession,
    current_user: User,
    *,
    keyword: str | None = None,
    language: AssignmentLanguage | None = None,
    status_filter: PublicProblemStatusFilter = "all",
    sort_by: PublicProblemSortBy = "default",
    page: int = 1,
    page_size: int = 15,
) -> PublicProblemListResponse:
    """查询全平台已发布的公开题目列表（学生/教师均可浏览，服务端筛选、排序与分页）。"""
    stmt = (
        select(Assignment)
        .options(selectinload(Assignment.teacher))
        .where(Assignment.is_published.is_(True))
        .order_by(Assignment.created_at.desc(), Assignment.id.asc())
    )
    assignments = (await db.execute(stmt)).scalars().all()
    asg_ids = [a.id for a in assignments]

    agg_map = await _fetch_assignment_aggregates(db, asg_ids)
    stu_map = (
        await _fetch_student_latest_progress(db, current_user.id, asg_ids)
        if current_user.role == UserRole.STUDENT.value
        else {}
    )

    all_items: list[PublicProblemItemDTO] = []
    python_count = 0
    clike_count = 0
    passed_count = 0
    attempted_count = 0
    unsubmitted_count = 0

    for asg in assignments:
        p_cnt, part_cnt, _ = agg_map.get(asg.id, (0, 0, 0))
        my_status, my_ai, my_final, _ = stu_map.get(
            asg.id,
            (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
        )
        lang_enum = AssignmentLanguage(asg.language)
        if lang_enum == AssignmentLanguage.PYTHON:
            python_count += 1
        else:
            clike_count += 1

        if my_status == StudentAssignmentViewStatus.CORRECT:
            passed_count += 1
        elif my_status == StudentAssignmentViewStatus.UNSUBMITTED:
            unsubmitted_count += 1
        else:
            attempted_count += 1

        pass_rate = round(p_cnt / part_cnt, 4) if part_cnt > 0 else 0.0
        all_items.append(
            PublicProblemItemDTO(
                id=asg.id,
                teacher_id=asg.teacher_id,
                teacher_display_name=asg.teacher.display_name if asg.teacher else "任课教师",
                title=asg.title,
                language=lang_enum,
                entry_signature=asg.entry_signature or {},
                ai_pass_threshold=float(asg.ai_pass_threshold),
                max_score=float(asg.max_score),
                policy_level=AssignmentPolicyLevel(asg.policy_level),
                deadline=asg.deadline,
                is_published=asg.is_published,
                passed_count=p_cnt,
                participant_count=part_cnt,
                pass_rate=pass_rate,
                my_latest_status=my_status,
                my_latest_ai_score=my_ai,
                my_final_score=my_final,
                created_at=asg.created_at,
                updated_at=asg.updated_at,
            )
        )

    kw = (keyword or "").strip().lower()
    filtered: list[PublicProblemItemDTO] = []
    for item in all_items:
        if language is not None and item.language != language:
            continue
        if current_user.role == UserRole.STUDENT.value:
            if (
                status_filter == "passed"
                and item.my_latest_status != StudentAssignmentViewStatus.CORRECT
            ):
                continue
            if status_filter == "attempted" and item.my_latest_status in {
                StudentAssignmentViewStatus.UNSUBMITTED,
                StudentAssignmentViewStatus.CORRECT,
            }:
                continue
            if (
                status_filter == "unsubmitted"
                and item.my_latest_status != StudentAssignmentViewStatus.UNSUBMITTED
            ):
                continue
        if kw:
            sig_dict = (
                item.entry_signature.model_dump()
                if hasattr(item.entry_signature, "model_dump")
                else item.entry_signature
            )
            hay = (
                f"{item.title} {item.language.value} {item.teacher_display_name} "
                f"{_format_entry_hint_text(item.language.value, sig_dict)}"
            ).lower()
            if kw not in hay:
                continue
        filtered.append(item)

    if sort_by == "pass_rate_desc":
        filtered.sort(key=lambda x: (x.pass_rate, x.passed_count), reverse=True)
    elif sort_by == "participants_desc":
        filtered.sort(key=lambda x: (x.participant_count, x.passed_count), reverse=True)
    elif sort_by == "newest":
        filtered.sort(key=lambda x: _ensure_utc(x.created_at), reverse=True)

    total_filtered = len(filtered)
    start = (page - 1) * page_size
    paged = filtered[start : start + page_size]

    return PublicProblemListResponse(
        total=total_filtered,
        page=page,
        page_size=page_size,
        total_public=len(all_items),
        python_count=python_count,
        clike_count=clike_count,
        passed_count=passed_count,
        attempted_count=attempted_count,
        unsubmitted_count=unsubmitted_count,
        items=paged,
    )


async def _load_student_all_submissions(
    db: AsyncSession,
    student_id: UUID,
) -> list[Submission]:
    stmt = (
        select(Submission)
        .options(
            selectinload(Submission.assignment),
            selectinload(Submission.review_report),
            selectinload(Submission.teacher_review),
        )
        .where(Submission.student_id == student_id)
        .order_by(Submission.created_at.desc(), Submission.version_no.desc())
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_profile_overview(
    db: AsyncSession,
    current_user: User,
) -> ProfileOverviewResponse:
    """一次请求聚合个人中心总览：个人信息、学习统计、真实课程班级、得分走势与最近提交。"""
    asg_stmt = (
        select(Assignment)
        .options(selectinload(Assignment.teacher))
        .where(Assignment.is_published.is_(True))
        .order_by(Assignment.created_at.desc(), Assignment.id.asc())
    )
    published_asgs = list((await db.execute(asg_stmt)).scalars().all())
    asg_ids = [a.id for a in published_asgs]

    stu_progress = await _fetch_student_latest_progress(db, current_user.id, asg_ids)
    all_subs = await _load_student_all_submissions(db, current_user.id)
    published_id_set = set(asg_ids)
    visible_subs = [s for s in all_subs if s.assignment_id in published_id_set]

    submitted_asg_cnt = 0
    passed_asg_cnt = 0
    unpassed_asg_cnt = 0
    final_scores: list[float] = []

    for asg in published_asgs:
        st, _, f_score, _ = stu_progress.get(
            asg.id,
            (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
        )
        if st != StudentAssignmentViewStatus.UNSUBMITTED:
            submitted_asg_cnt += 1
            if st == StudentAssignmentViewStatus.CORRECT:
                passed_asg_cnt += 1
                if f_score is not None:
                    final_scores.append(f_score)
            else:
                unpassed_asg_cnt += 1

    pass_rate = round(passed_asg_cnt / submitted_asg_cnt, 4) if submitted_asg_cnt > 0 else 0.0
    avg_final = round(sum(final_scores) / len(final_scores), 1) if final_scores else None

    # 统计常用语言
    lang_counts: dict[AssignmentLanguage, int] = {
        AssignmentLanguage.PYTHON: 0,
        AssignmentLanguage.C: 0,
        AssignmentLanguage.CPP: 0,
    }
    sub_count_by_teacher: dict[UUID, int] = {}
    for sub in visible_subs:
        lang = AssignmentLanguage(sub.assignment.language)
        lang_counts[lang] += 1
        tid = sub.assignment.teacher_id
        sub_count_by_teacher[tid] = sub_count_by_teacher.get(tid, 0) + 1

    dominant_lang: AssignmentLanguage | None = None
    top_lang, top_cnt = max(lang_counts.items(), key=lambda kv: kv[1])
    if top_cnt > 0:
        dominant_lang = top_lang

    # 按真实授课教师聚合「我的班级」
    teacher_groups: dict[UUID, list[Assignment]] = {}
    for asg in published_asgs:
        teacher_groups.setdefault(asg.teacher_id, []).append(asg)

    classes: list[StudentClassSummaryDTO] = []
    for idx, (tid, t_asgs) in enumerate(teacher_groups.items(), start=1):
        teacher_name = t_asgs[0].teacher.display_name if t_asgs[0].teacher else "任课教师"
        langs_used = sorted({AssignmentLanguage(a.language).value.upper() for a in t_asgs})
        lang_tag = " / ".join(langs_used)
        t_passed = sum(
            1
            for a in t_asgs
            if stu_progress.get(a.id, (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False))[
                0
            ]
            == StudentAssignmentViewStatus.CORRECT
        )
        latest_upd = max((_ensure_utc(a.updated_at) for a in t_asgs), default=None)
        classes.append(
            StudentClassSummaryDTO(
                class_no=f"CS-2026-{idx:02d}",
                class_type="课程教学班",
                class_name=f"程序设计课程实践（{lang_tag}）",
                teacher_id=tid,
                creator=teacher_name,
                assignment_count=len(t_asgs),
                passed_count=t_passed,
                submission_count=sub_count_by_teacher.get(tid, 0),
                updated_at=latest_upd,
            )
        )

    # 得分走势（最近 16 次含评分提交，按时间正序）
    scored_subs = [
        s
        for s in visible_subs
        if (s.teacher_review is not None and s.teacher_review.final_score is not None)
        or (s.review_report is not None)
    ][:16]
    scored_subs.reverse()

    score_trend: list[ScoreTrendPointDTO] = []
    for s in scored_subs:
        raw_score = (
            float(s.teacher_review.final_score)
            if (s.teacher_review is not None and s.teacher_review.final_score is not None)
            else float(s.review_report.ai_score)
            if s.review_report is not None
            else 0.0
        )
        clamped = max(0.0, min(100.0, round(raw_score, 1)))
        score_trend.append(
            ScoreTrendPointDTO(
                submission_id=s.id,
                assignment_id=s.assignment_id,
                assignment_title=s.assignment.title,
                version_no=s.version_no,
                score=clamped,
                status=SubmissionStatus(s.status),
                created_at=s.created_at,
            )
        )

    recent_dtos = [_build_profile_submission_dto(s) for s in visible_subs[:10]]

    return ProfileOverviewResponse(
        user=UserProfileResponse(
            id=current_user.id,
            username=current_user.username,
            display_name=current_user.display_name,
            student_no=current_user.student_no,
            role=UserRole(current_user.role),
            created_at=current_user.created_at,
        ),
        stats=ProfileStatsDTO(
            total_public_assignments=len(published_asgs),
            submitted_assignment_count=submitted_asg_cnt,
            passed_assignment_count=passed_asg_cnt,
            unpassed_assignment_count=unpassed_asg_cnt,
            total_submission_count=len(visible_subs),
            pass_rate=pass_rate,
            avg_final_score=avg_final,
            dominant_language=dominant_lang,
            latest_submitted_at=visible_subs[0].created_at if visible_subs else None,
        ),
        classes=classes,
        score_trend=score_trend,
        recent_submissions=recent_dtos,
    )


async def list_profile_problems(
    db: AsyncSession,
    current_user: User,
    *,
    scope: ProfileProblemScope = "submitted",
    language: AssignmentLanguage | None = None,
    keyword: str | None = None,
) -> ProfileProblemListResponse:
    """查询个人中心「我的题目」（按已提交/已通过/未通过/全部筛选，附带每题提交次数）。"""
    stmt = (
        select(Assignment)
        .where(Assignment.is_published.is_(True))
        .order_by(Assignment.created_at.desc(), Assignment.id.asc())
    )
    published_asgs = list((await db.execute(stmt)).scalars().all())
    asg_ids = [a.id for a in published_asgs]

    agg_map = await _fetch_assignment_aggregates(db, asg_ids)
    stu_progress = await _fetch_student_latest_progress(db, current_user.id, asg_ids)
    all_subs = await _load_student_all_submissions(db, current_user.id)

    sub_count_map: dict[UUID, int] = {}
    latest_time_map: dict[UUID, datetime] = {}
    for s in all_subs:
        sub_count_map[s.assignment_id] = sub_count_map.get(s.assignment_id, 0) + 1
        if s.assignment_id not in latest_time_map:
            latest_time_map[s.assignment_id] = s.created_at

    submitted_cnt = 0
    passed_cnt = 0
    unpassed_cnt = 0
    all_dtos: list[ProfileProblemItemDTO] = []

    for asg in published_asgs:
        p_cnt, part_cnt, _ = agg_map.get(asg.id, (0, 0, 0))
        my_status, my_ai, my_final, _ = stu_progress.get(
            asg.id,
            (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
        )
        if my_status != StudentAssignmentViewStatus.UNSUBMITTED:
            submitted_cnt += 1
            if my_status == StudentAssignmentViewStatus.CORRECT:
                passed_cnt += 1
            else:
                unpassed_cnt += 1

        all_dtos.append(
            ProfileProblemItemDTO(
                id=asg.id,
                teacher_id=asg.teacher_id,
                title=asg.title,
                language=AssignmentLanguage(asg.language),
                ai_pass_threshold=float(asg.ai_pass_threshold),
                max_score=float(asg.max_score),
                deadline=asg.deadline,
                passed_count=p_cnt,
                participant_count=part_cnt,
                my_latest_status=my_status,
                my_latest_ai_score=my_ai,
                my_final_score=my_final,
                my_submission_count=sub_count_map.get(asg.id, 0),
                my_latest_submitted_at=latest_time_map.get(asg.id),
            )
        )

    kw = (keyword or "").strip().lower()
    filtered: list[ProfileProblemItemDTO] = []
    for dto in all_dtos:
        if scope == "submitted" and dto.my_latest_status == StudentAssignmentViewStatus.UNSUBMITTED:
            continue
        if scope == "passed" and dto.my_latest_status != StudentAssignmentViewStatus.CORRECT:
            continue
        if scope == "unpassed" and dto.my_latest_status in {
            StudentAssignmentViewStatus.UNSUBMITTED,
            StudentAssignmentViewStatus.CORRECT,
        }:
            continue
        if language is not None and dto.language != language:
            continue
        if kw and kw not in f"{dto.title} {dto.language.value}".lower():
            continue
        filtered.append(dto)

    return ProfileProblemListResponse(
        scope=scope,
        total=len(filtered),
        submitted_count=submitted_cnt,
        passed_count=passed_cnt,
        unpassed_count=unpassed_cnt,
        all_count=len(all_dtos),
        items=filtered,
    )


async def list_profile_submissions(
    db: AsyncSession,
    current_user: User,
    *,
    keyword: str | None = None,
    status_filter: SubmissionStatus | None = None,
    language: AssignmentLanguage | None = None,
    page: int = 1,
    page_size: int = 12,
) -> ProfileSubmissionListResponse:
    """单次查询返回当前学生跨作业的全局提交记录（支持按关键词/状态/语言筛选与分页）。"""
    all_subs = await _load_student_all_submissions(db, current_user.id)
    visible_subs = [s for s in all_subs if s.assignment is not None and s.assignment.is_published]

    kw = (keyword or "").strip().lower()
    filtered: list[Submission] = []
    for s in visible_subs:
        if status_filter is not None and s.status != status_filter.value:
            continue
        if language is not None and s.assignment.language != language.value:
            continue
        if kw:
            hay = f"{s.assignment.title} v{s.version_no} {s.id}".lower()
            if kw not in hay:
                continue
        filtered.append(s)

    total = len(filtered)
    start = (page - 1) * page_size
    paged = filtered[start : start + page_size]
    items = [_build_profile_submission_dto(s) for s in paged]

    return ProfileSubmissionListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=items,
    )
