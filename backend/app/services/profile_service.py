"""公开题目列表与学生个人中心（个人信息、我的班级、我的题目、提交记录）聚合服务。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.models.assignment import Assignment
from app.models.assignment_set import (
    AssignmentSet,
    AssignmentSetClass,
    AssignmentSetItem,
    SetSubmission,
)
from app.models.course_class import ClassStudent, CourseClass
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.user import User
from app.schemas.auth import UserProfileResponse
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentPolicyLevel,
    AssignmentScope,
    SetSubmissionStatus,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    TeacherDecision,
    UserRole,
)
from app.schemas.profile import (
    ProfileOverviewResponse,
    ProfileProblemItemDTO,
    ProfileProblemListResponse,
    ProfileProblemScope,
    ProfileStatsDTO,
    ProfileSubmissionItemDTO,
    ProfileSubmissionListResponse,
    PublicProblemItemDTO,
    PublicProblemListResponse,
    PublicProblemSortBy,
    PublicProblemStatusFilter,
    ScoreTrendPointDTO,
    StudentClassSummaryDTO,
)
from app.services._common import (
    build_ilike_pattern,
    compute_report_hidden_status,
    is_public_training_assignment,
)
from app.services._common import (
    ensure_utc as _ensure_utc,
)
from app.services.analytics_helpers import (
    fetch_assignment_aggregates,
    fetch_student_latest_progress,
    project_public_training_view,
)


def _format_entry_hint_text(language: str, entry_signature: dict[str, object] | None) -> str:
    if language == AssignmentLanguage.PYTHON.value and isinstance(entry_signature, dict):
        fn_name = str(entry_signature.get("name") or "")
        return f"python 函数模式 def {fn_name}"
    return f"{language} main stdin stdout"


async def _load_set_info_by_assignment_ids(
    db: AsyncSession,
    assignment_ids: list[UUID],
) -> dict[UUID, tuple[UUID, str]]:
    """查询套题子题所属套题 (set_id, set_title)，便于个人中心区分班级套题与公开题库。"""
    if not assignment_ids:
        return {}
    rows = (
        await db.execute(
            select(
                AssignmentSetItem.assignment_id,
                AssignmentSet.id,
                AssignmentSet.title,
            )
            .join(AssignmentSet, AssignmentSetItem.set_id == AssignmentSet.id)
            .where(AssignmentSetItem.assignment_id.in_(assignment_ids))
        )
    ).all()
    return {row[0]: (row[1], row[2]) for row in rows}


def _build_profile_submission_dto(
    sub: Submission,
    set_info_map: dict[UUID, tuple[UUID, str]] | None = None,
) -> ProfileSubmissionItemDTO:
    rep = sub.review_report
    tr = sub.teacher_review
    asg = sub.assignment
    hidden_status = compute_report_hidden_status(rep, asg) if rep is not None else None
    is_set_item = asg.scope == AssignmentScope.SET_ITEM.value
    is_pub_train = is_public_training_assignment(asg)
    set_meta = (set_info_map or {}).get(asg.id)

    return ProfileSubmissionItemDTO(
        id=sub.id,
        assignment_id=sub.assignment_id,
        assignment_title=asg.title,
        source_type="set" if is_set_item else "public",
        is_public_training=is_pub_train,
        set_id=set_meta[0] if set_meta else None,
        set_title=set_meta[1] if set_meta else None,
        language=AssignmentLanguage(asg.language),
        max_score=float(asg.max_score),
        version_no=sub.version_no,
        filename=sub.filename,
        status=SubmissionStatus(sub.status),
        ai_score=None if is_pub_train else (float(rep.ai_score) if rep is not None else None),
        passed_ai_gate=rep.passed_ai_gate if rep is not None else None,
        public_passed_count=rep.public_passed_count if rep is not None else None,
        public_total_count=rep.public_total_count if rep is not None else None,
        hidden_test_status=hidden_status,
        short_circuited=rep.short_circuited if rep is not None else False,
        signature_gated=rep.signature_gated if rep is not None else False,
        is_degraded=rep.is_degraded if rep is not None else False,
        final_score=(
            None
            if is_pub_train
            else (
                float(tr.final_score) if (tr is not None and tr.final_score is not None) else None
            )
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
    """查询全平台已发布的公开题目列表（严格隔离教师私有题库与班级套题快照副本）。"""
    stmt = (
        select(Assignment)
        .options(
            selectinload(Assignment.teacher),
            defer(Assignment.description_md),
            defer(Assignment.starter_code),
            defer(Assignment.reference_solution),
            defer(Assignment.rubric_config),
            defer(Assignment.test_cases_config),
        )
        .where(
            Assignment.is_published.is_(True),
            Assignment.scope.in_((AssignmentScope.PUBLIC.value, AssignmentScope.STANDALONE.value)),
        )
        .order_by(Assignment.created_at.desc(), Assignment.id.asc())
    )
    assignments = (await db.execute(stmt)).scalars().all()
    asg_ids = [a.id for a in assignments]

    # 按发布时间正序（旧题在前、新题顺延）分配固定题号 P001/P002...，筛选排序后不漂移
    chronological_asgs = sorted(
        assignments,
        key=lambda a: (_ensure_utc(a.created_at), str(a.id)),
    )
    problem_code_map = {
        a.id: f"P{idx:03d}" for idx, a in enumerate(chronological_asgs, start=1)
    }

    agg_map = await fetch_assignment_aggregates(db, asg_ids)
    stu_map = (
        await fetch_student_latest_progress(db, current_user.id, asg_ids)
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
        is_pub_train = is_public_training_assignment(asg)
        my_status, my_ai, my_final, is_locked = stu_map.get(
            asg.id,
            (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
        )
        my_status, my_ai, my_final = project_public_training_view(
            my_status,
            my_ai,
            my_final,
            is_locked,
            is_public_training=is_pub_train,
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
                problem_code=problem_code_map.get(asg.id, ""),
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
                is_public_training=is_pub_train,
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


def _profile_submission_load_options() -> tuple[Any, ...]:
    """个人中心提交列表通用列延迟选项（跳过源码、题面、富文本标注与总结等大字段）。"""
    return (
        defer(Submission.source_code),
        selectinload(Submission.assignment).defer(Assignment.description_md),
        selectinload(Submission.assignment).defer(Assignment.starter_code),
        selectinload(Submission.assignment).defer(Assignment.reference_solution),
        selectinload(Submission.assignment).defer(Assignment.rubric_config),
        selectinload(Submission.review_report).defer(ReviewReport.annotations),
        selectinload(Submission.review_report).defer(ReviewReport.summary_markdown),
        selectinload(Submission.review_report).defer(ReviewReport.rubric_scores),
        selectinload(Submission.review_report).defer(ReviewReport.guardrail_audit),
        selectinload(Submission.teacher_review),
    )


async def _load_student_all_submissions(
    db: AsyncSession,
    student_id: UUID,
) -> list[Submission]:
    stmt = (
        select(Submission)
        .options(*_profile_submission_load_options())
        .where(Submission.student_id == student_id)
        .order_by(Submission.created_at.desc(), Submission.version_no.desc())
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_profile_overview(
    db: AsyncSession,
    current_user: User,
) -> ProfileOverviewResponse:
    """一次请求聚合个人中心总览：个人信息、学习统计、真实课程班级、得分走势与最近提交。"""
    # 1. 加载学生真实加入的班级及该班已发布套题内的快照题目
    enrolled_memberships = list(
        (
            await db.execute(
                select(ClassStudent)
                .options(
                    selectinload(ClassStudent.course_class).selectinload(CourseClass.teacher),
                    selectinload(ClassStudent.course_class)
                    .selectinload(CourseClass.set_links)
                    .selectinload(AssignmentSetClass.assignment_set)
                    .selectinload(AssignmentSet.items),
                )
                .where(ClassStudent.student_id == current_user.id)
                .order_by(ClassStudent.joined_at.desc())
            )
        )
        .scalars()
        .all()
    )
    enrolled_set_asg_ids: set[UUID] = set()
    enrolled_set_ids: set[UUID] = set()
    for mem in enrolled_memberships:
        for lk in mem.course_class.set_links:
            if lk.assignment_set.is_published:
                enrolled_set_ids.add(lk.assignment_set.id)
                for it in lk.assignment_set.items:
                    enrolled_set_asg_ids.add(it.assignment_id)

    asg_stmt = (
        select(Assignment)
        .options(
            selectinload(Assignment.teacher),
            defer(Assignment.description_md),
            defer(Assignment.starter_code),
            defer(Assignment.reference_solution),
            defer(Assignment.rubric_config),
            defer(Assignment.test_cases_config),
        )
        .where(
            Assignment.is_published.is_(True),
            Assignment.scope.in_((AssignmentScope.PUBLIC.value, AssignmentScope.STANDALONE.value)),
        )
        .order_by(Assignment.created_at.desc(), Assignment.id.asc())
    )
    published_asgs = list((await db.execute(asg_stmt)).scalars().all())
    asg_ids = [a.id for a in published_asgs]
    visible_asg_id_set = set(asg_ids) | enrolled_set_asg_ids

    stu_progress = await fetch_student_latest_progress(db, current_user.id, asg_ids)
    all_subs = await _load_student_all_submissions(db, current_user.id)
    visible_subs = [s for s in all_subs if s.assignment_id in visible_asg_id_set]

    submitted_asg_cnt = 0
    passed_asg_cnt = 0
    unpassed_asg_cnt = 0
    final_scores: list[float] = []

    for asg in published_asgs:
        st, _, f_score, is_locked_p = stu_progress.get(
            asg.id,
            (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
        )
        effective_st = StudentAssignmentViewStatus.CORRECT if is_locked_p else st
        if effective_st != StudentAssignmentViewStatus.UNSUBMITTED:
            submitted_asg_cnt += 1
            if effective_st == StudentAssignmentViewStatus.CORRECT:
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

    # 优先展示真实加入的教学班级；无真实入班记录时兼容回退至按授课教师聚合
    classes: list[StudentClassSummaryDTO] = []
    if enrolled_memberships:
        ss_rows = (
            list(
                (
                    await db.execute(
                        select(SetSubmission).where(
                            SetSubmission.student_id == current_user.id,
                            SetSubmission.set_id.in_(enrolled_set_ids),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if enrolled_set_ids
            else []
        )
        ss_by_set = {ss.set_id: ss for ss in ss_rows}
        sub_cnt_by_asg: dict[UUID, int] = {}
        for s in visible_subs:
            sub_cnt_by_asg[s.assignment_id] = sub_cnt_by_asg.get(s.assignment_id, 0) + 1

        for mem in enrolled_memberships:
            cls = mem.course_class
            pub_sets = [lk.assignment_set for lk in cls.set_links if lk.assignment_set.is_published]
            cls_asg_ids = {it.assignment_id for s in pub_sets for it in s.items}
            passed_sets = sum(
                1
                for s in pub_sets
                if s.id in ss_by_set
                and ss_by_set[s.id].status == SetSubmissionStatus.CORRECT.value
            )
            cls_sub_cnt = sum(sub_cnt_by_asg.get(aid, 0) for aid in cls_asg_ids)
            classes.append(
                StudentClassSummaryDTO(
                    class_no=cls.class_code,
                    class_type="课程教学班",
                    class_name=cls.name,
                    teacher_id=cls.teacher_id,
                    creator=cls.teacher.display_name if cls.teacher else "任课教师",
                    assignment_count=len(pub_sets),
                    passed_count=passed_sets,
                    submission_count=cls_sub_cnt,
                    updated_at=cls.updated_at,
                )
            )
    else:
        teacher_groups: dict[UUID, list[Assignment]] = {}
        for asg in published_asgs:
            teacher_groups.setdefault(asg.teacher_id, []).append(asg)

        for idx, (tid, t_asgs) in enumerate(teacher_groups.items(), start=1):
            teacher_name = t_asgs[0].teacher.display_name if t_asgs[0].teacher else "任课教师"
            langs_used = sorted({AssignmentLanguage(a.language).value.upper() for a in t_asgs})
            lang_tag = " / ".join(langs_used)
            t_passed = sum(
                1
                for a in t_asgs
                if stu_progress.get(
                    a.id, (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False)
                )[0]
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

    # 得分走势（最近 16 次含评分提交，排除不设分数的公开日常训练，按时间正序）
    scored_subs = [
        s
        for s in visible_subs
        if not is_public_training_assignment(s.assignment)
        and (
            (s.teacher_review is not None and s.teacher_review.final_score is not None)
            or (s.review_report is not None)
        )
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

    recent_slice = visible_subs[:10]
    recent_set_asg_ids = list(
        {
            s.assignment_id
            for s in recent_slice
            if s.assignment.scope == AssignmentScope.SET_ITEM.value
        }
    )
    recent_set_map = await _load_set_info_by_assignment_ids(db, recent_set_asg_ids)
    recent_dtos = [_build_profile_submission_dto(s, recent_set_map) for s in recent_slice]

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
    """查询个人中心「我的题目」（公开题 + 本人所属班级已发布套题内题目，严格隔离私有题库）。"""
    enrolled_set_asg_ids = set(
        (
            await db.execute(
                select(AssignmentSetItem.assignment_id)
                .join(AssignmentSet, AssignmentSetItem.set_id == AssignmentSet.id)
                .join(AssignmentSetClass, AssignmentSetClass.set_id == AssignmentSet.id)
                .join(ClassStudent, ClassStudent.class_id == AssignmentSetClass.class_id)
                .where(
                    AssignmentSet.is_published.is_(True),
                    ClassStudent.student_id == current_user.id,
                )
            )
        )
        .scalars()
        .all()
    )
    visibility_clause: Any = Assignment.scope.in_(
        (AssignmentScope.PUBLIC.value, AssignmentScope.STANDALONE.value)
    )
    if enrolled_set_asg_ids:
        visibility_clause = or_(visibility_clause, Assignment.id.in_(enrolled_set_asg_ids))

    stmt = (
        select(Assignment)
        .options(
            defer(Assignment.description_md),
            defer(Assignment.starter_code),
            defer(Assignment.reference_solution),
            defer(Assignment.rubric_config),
            defer(Assignment.test_cases_config),
        )
        .where(
            Assignment.is_published.is_(True),
            visibility_clause,
        )
        .order_by(Assignment.created_at.desc(), Assignment.id.asc())
    )
    published_asgs = list((await db.execute(stmt)).scalars().all())
    asg_ids = [a.id for a in published_asgs]

    agg_map = await fetch_assignment_aggregates(db, asg_ids)
    stu_progress = await fetch_student_latest_progress(db, current_user.id, asg_ids)
    set_info_map = await _load_set_info_by_assignment_ids(
        db,
        [a.id for a in published_asgs if a.scope == AssignmentScope.SET_ITEM.value],
    )

    sub_count_map: dict[UUID, int] = {}
    latest_time_map: dict[UUID, datetime] = {}
    if asg_ids:
        sub_agg_rows = (
            await db.execute(
                select(
                    Submission.assignment_id,
                    func.count(Submission.id),
                    func.max(Submission.created_at),
                )
                .where(
                    Submission.student_id == current_user.id,
                    Submission.assignment_id.in_(asg_ids),
                )
                .group_by(Submission.assignment_id)
            )
        ).all()
        for aid, cnt, max_dt in sub_agg_rows:
            sub_count_map[aid] = int(cnt or 0)
            if max_dt is not None:
                latest_time_map[aid] = max_dt

    submitted_cnt = 0
    passed_cnt = 0
    unpassed_cnt = 0
    all_dtos: list[ProfileProblemItemDTO] = []

    for asg in published_asgs:
        p_cnt, part_cnt, _ = agg_map.get(asg.id, (0, 0, 0))
        my_status, my_ai, my_final, is_locked_p = stu_progress.get(
            asg.id,
            (StudentAssignmentViewStatus.UNSUBMITTED, None, None, False),
        )
        effective_status = StudentAssignmentViewStatus.CORRECT if is_locked_p else my_status
        if effective_status != StudentAssignmentViewStatus.UNSUBMITTED:
            submitted_cnt += 1
            if effective_status == StudentAssignmentViewStatus.CORRECT:
                passed_cnt += 1
            else:
                unpassed_cnt += 1

        is_set_item = asg.scope == AssignmentScope.SET_ITEM.value
        is_pub_train = is_public_training_assignment(asg)
        my_status, my_ai, my_final = project_public_training_view(
            my_status,
            my_ai,
            my_final,
            is_locked_p,
            is_public_training=is_pub_train,
        )
        set_meta = set_info_map.get(asg.id)
        all_dtos.append(
            ProfileProblemItemDTO(
                id=asg.id,
                teacher_id=asg.teacher_id,
                title=asg.title,
                source_type="set" if is_set_item else "public",
                is_public_training=is_pub_train,
                set_id=set_meta[0] if set_meta else None,
                set_title=set_meta[1] if set_meta else None,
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
    """SQL 下推筛选与分页返回当前学生跨作业的全局提交记录（支持按关键词/状态/语言筛选）。"""
    filters: list[Any] = [
        Submission.student_id == current_user.id,
        Assignment.is_published.is_(True),
        Assignment.scope != AssignmentScope.BANK.value,
    ]
    if status_filter is not None:
        filters.append(Submission.status == status_filter.value)
    if language is not None:
        filters.append(Assignment.language == language.value)
    kw = (keyword or "").strip()
    if kw:
        pattern = build_ilike_pattern(kw)
        searchable = func.concat(
            Assignment.title,
            " v",
            cast(Submission.version_no, String),
            " ",
            cast(Submission.id, String),
        )
        filters.append(searchable.ilike(pattern, escape="\\"))

    total = int(
        (
            await db.execute(
                select(func.count(Submission.id))
                .join(Assignment, Submission.assignment_id == Assignment.id)
                .where(*filters)
            )
        ).scalar_one()
        or 0
    )

    if total == 0:
        return ProfileSubmissionListResponse(
            total=0,
            page=page,
            page_size=page_size,
            items=[],
        )

    paged = list(
        (
            await db.execute(
                select(Submission)
                .join(Assignment, Submission.assignment_id == Assignment.id)
                .options(*_profile_submission_load_options())
                .where(*filters)
                .order_by(Submission.created_at.desc(), Submission.version_no.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    paged_set_asg_ids = list(
        {s.assignment_id for s in paged if s.assignment.scope == AssignmentScope.SET_ITEM.value}
    )
    set_info_map = await _load_set_info_by_assignment_ids(db, paged_set_asg_ids)
    items = [_build_profile_submission_dto(s, set_info_map) for s in paged]

    return ProfileSubmissionListResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=items,
    )
