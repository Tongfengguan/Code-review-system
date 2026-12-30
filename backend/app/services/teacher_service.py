"""教师端单题学情统计（零新增表 5 表聚合）、待审队列分页与行锁人工终审服务。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.assignment import Assignment
from app.models.course_class import ClassStudent, CourseClass
from app.models.submission import Submission
from app.models.teacher_review import TeacherReview
from app.models.user import User
from app.schemas.enums import (
    AssignmentLanguage,
    AssignmentScope,
    StudentAssignmentViewStatus,
    SubmissionStatus,
    TeacherDecision,
    UserRole,
)
from app.schemas.sets import SetClassBriefDTO
from app.schemas.teacher import (
    StatusDistributionDTO,
    StudentAssignmentStatRowDTO,
    TeacherAssignmentStatsResponse,
    TeacherBatchApproveRequest,
    TeacherBatchApproveResponse,
    TeacherBatchApproveSkippedItem,
    TeacherQueueItemDTO,
    TeacherReviewDecisionRequest,
    TeacherReviewDecisionResponse,
    TeacherReviewQueueResponse,
    TopFailedCaseStatDTO,
)
from app.services._common import (
    get_teacher_owned_assignment,
    is_public_training_assignment,
    lock_submission_group,
)


async def get_teacher_assignment_stats(
    db: AsyncSession,
    assignment_id: UUID,
    teacher: User,
    class_id: UUID | None = None,
    status_filter: StudentAssignmentViewStatus | None = None,
    keyword: str | None = None,
) -> TeacherAssignmentStatsResponse:
    """基于现有表聚合单题学情统计、状态分布、失败用例 Top 3 与学生明细（支持按教学班级筛选）。"""
    asg = await get_teacher_owned_assignment(
        db,
        assignment_id,
        teacher,
        forbidden_detail="权限不足：无权查看其他教师作业的学情统计",
    )

    teacher_classes = list(
        (
            await db.execute(
                select(CourseClass)
                .where(CourseClass.teacher_id == teacher.id)
                .order_by(CourseClass.name.asc(), CourseClass.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    class_student_ids: list[UUID] | None = None
    if class_id is not None:
        owned_cls = next((c for c in teacher_classes if c.id == class_id), None)
        if owned_cls is None:
            exists_cls = await db.get(CourseClass, class_id)
            if exists_cls is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标班级不存在")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="权限不足：无权按其他教师的班级筛选学情",
            )
        class_student_ids = list(
            (
                await db.execute(
                    select(ClassStudent.student_id).where(ClassStudent.class_id == class_id)
                )
            )
            .scalars()
            .all()
        )

    stu_stmt = (
        select(User)
        .where(User.role == UserRole.STUDENT.value)
        .order_by(User.student_no.asc().nulls_last(), User.username.asc())
    )
    if class_student_ids is not None:
        if not class_student_ids:
            all_students = []
        else:
            stu_stmt = stu_stmt.where(User.id.in_(class_student_ids))
            all_students = (await db.execute(stu_stmt)).scalars().all()
    else:
        all_students = (await db.execute(stu_stmt)).scalars().all()

    sub_stmt = (
        select(Submission)
        .options(
            selectinload(Submission.review_report),
            selectinload(Submission.teacher_review),
        )
        .where(Submission.assignment_id == assignment_id)
        .order_by(Submission.version_no.asc())
    )
    if class_student_ids is not None:
        if not class_student_ids:
            all_subs = []
        else:
            sub_stmt = sub_stmt.where(Submission.student_id.in_(class_student_ids))
            all_subs = (await db.execute(sub_stmt)).scalars().all()
    else:
        all_subs = (await db.execute(sub_stmt)).scalars().all()

    subs_by_student: dict[UUID, list[Submission]] = {}
    for sub in all_subs:
        subs_by_student.setdefault(sub.student_id, []).append(sub)

    # 构建题目预设用例元数据字典以填充名称、公私属性与定义顺序
    case_meta: dict[str, dict[str, Any]] = {}
    for idx, c in enumerate(asg.test_cases_config or []):
        if isinstance(c, dict) and "case_id" in c:
            cid = str(c["case_id"])
            case_meta[cid] = {
                "name": c.get("name"),
                "is_public": bool(c.get("is_public", True)),
                "order": idx,
            }

    total_students = len(all_students)
    submitted_students = 0
    correct_students = 0
    ai_passed_students = 0
    total_attempts = 0
    correct_scores: list[float] = []

    dist_counts: dict[str, int] = {
        "unsubmitted": 0,
        "ai_reviewing": 0,
        "ai_rejected": 0,
        "pending_teacher": 0,
        "superseded": 0,
        "correct": 0,
        "returned": 0,
        "failed": 0,
    }
    case_fail_counts: dict[str, int] = {}
    case_eval_counts: dict[str, int] = {}
    case_dynamic_meta: dict[str, dict[str, Any]] = {}

    all_rows: list[StudentAssignmentStatRowDTO] = []

    for stu in all_students:
        stu_subs = subs_by_student.get(stu.id, [])
        if not stu_subs:
            dist_counts["unsubmitted"] += 1
            all_rows.append(
                StudentAssignmentStatRowDTO(
                    student_id=stu.id,
                    display_name=stu.display_name,
                    student_no=stu.student_no,
                    latest_status=StudentAssignmentViewStatus.UNSUBMITTED,
                    attempt_count=0,
                )
            )
            continue

        submitted_students += 1
        attempt_count = len(stu_subs)
        total_attempts += attempt_count
        latest_sub = stu_subs[-1]
        latest_status = StudentAssignmentViewStatus(latest_sub.status)
        dist_counts[latest_status.value] = dist_counts.get(latest_status.value, 0) + 1

        ever_passed_ai = any(
            (s.review_report is not None and s.review_report.passed_ai_gate)
            or s.status
            in (
                SubmissionStatus.PENDING_TEACHER.value,
                SubmissionStatus.SUPERSEDED.value,
                SubmissionStatus.CORRECT.value,
                SubmissionStatus.RETURNED.value,
            )
            for s in stu_subs
        )
        if ever_passed_ai:
            ai_passed_students += 1

        correct_sub = next(
            (s for s in stu_subs if s.status == SubmissionStatus.CORRECT.value),
            None,
        )
        if correct_sub is not None:
            correct_students += 1
            if (
                correct_sub.teacher_review is not None
                and correct_sub.teacher_review.final_score is not None
            ):
                correct_scores.append(float(correct_sub.teacher_review.final_score))

        rep = latest_sub.review_report
        tr = latest_sub.teacher_review
        test_passed_cnt: int | None = None
        test_total_cnt: int | None = None
        ai_score_val: float | None = None

        if rep is not None:
            ai_score_val = float(rep.ai_score)
            test_passed_cnt = int(rep.public_passed_count + rep.hidden_passed_count)
            test_total_cnt = int(rep.public_total_count + rep.hidden_total_count)

            # 按学生最新提交 tool_evidence.tests.case_results 聚合高频失败用例
            evidence = rep.tool_evidence if isinstance(rep.tool_evidence, dict) else {}
            tests_obj = evidence.get("tests") if isinstance(evidence, dict) else None
            case_results = tests_obj.get("case_results") if isinstance(tests_obj, dict) else None
            if isinstance(case_results, list):
                seen_in_submission: set[str] = set()
                for cr in case_results:
                    if not isinstance(cr, dict) or "case_id" not in cr:
                        continue
                    cid = str(cr["case_id"])
                    if cid in seen_in_submission:
                        continue
                    seen_in_submission.add(cid)
                    case_eval_counts[cid] = case_eval_counts.get(cid, 0) + 1
                    if not bool(cr.get("passed", False)):
                        case_fail_counts[cid] = case_fail_counts.get(cid, 0) + 1
                    if cid not in case_dynamic_meta:
                        case_dynamic_meta[cid] = {
                            "name": cr.get("name"),
                            "is_public": bool(cr.get("is_public", True)),
                            "order": 9999,
                        }

        final_score_val: float | None = None
        reviewed_at_val: datetime | None = None
        if tr is not None:
            final_score_val = float(tr.final_score) if tr.final_score is not None else None
            reviewed_at_val = tr.reviewed_at
        elif correct_sub is not None and correct_sub.teacher_review is not None:
            ctr = correct_sub.teacher_review
            final_score_val = float(ctr.final_score) if ctr.final_score is not None else None
            reviewed_at_val = ctr.reviewed_at

        all_rows.append(
            StudentAssignmentStatRowDTO(
                student_id=stu.id,
                display_name=stu.display_name,
                student_no=stu.student_no,
                latest_status=latest_status,
                attempt_count=attempt_count,
                latest_submission_id=latest_sub.id,
                latest_version_no=latest_sub.version_no,
                test_passed_count=test_passed_cnt,
                test_total_count=test_total_cnt,
                ai_score=ai_score_val,
                final_score=final_score_val,
                latest_submitted_at=latest_sub.created_at,
                reviewed_at=reviewed_at_val,
            )
        )

    submission_rate = round(submitted_students / total_students, 4) if total_students > 0 else 0.0
    correct_rate = (
        round(correct_students / submitted_students, 4) if submitted_students > 0 else 0.0
    )
    ai_pass_rate = (
        round(ai_passed_students / submitted_students, 4) if submitted_students > 0 else 0.0
    )
    avg_correct_score = (
        round(sum(correct_scores) / len(correct_scores), 2) if correct_scores else None
    )
    avg_attempts = (
        round(total_attempts / submitted_students, 2) if submitted_students > 0 else 0.0
    )

    # 高频失败用例 Top 3（仅纳入 fail_count > 0 的失败点）
    failed_stats: list[tuple[int, float, int, str, TopFailedCaseStatDTO]] = []
    for cid, fail_cnt in case_fail_counts.items():
        if fail_cnt <= 0:
            continue
        eval_cnt = max(fail_cnt, case_eval_counts.get(cid, fail_cnt))
        fail_rate = round(fail_cnt / eval_cnt, 4)
        meta = case_meta.get(cid) or case_dynamic_meta.get(cid) or {
            "name": None,
            "is_public": True,
            "order": 9999,
        }
        dto = TopFailedCaseStatDTO(
            case_id=cid,
            name=meta.get("name"),
            is_public=bool(meta.get("is_public", True)),
            fail_count=fail_cnt,
            evaluated_count=eval_cnt,
            fail_rate=fail_rate,
        )
        failed_stats.append((-fail_cnt, -fail_rate, int(meta.get("order", 9999)), cid, dto))

    failed_stats.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
    top_failed_cases = [item[4] for item in failed_stats[:3]]

    # 按可选 status 与 keyword 过滤学生明细行（不影响全班顶层 KPI 与状态分布）
    filtered_rows = all_rows
    if status_filter is not None:
        filtered_rows = [r for r in filtered_rows if r.latest_status == status_filter]
    if keyword and keyword.strip():
        kw = keyword.strip().lower()
        filtered_rows = [
            r
            for r in filtered_rows
            if kw in r.display_name.lower()
            or (r.student_no is not None and kw in r.student_no.lower())
        ]

    return TeacherAssignmentStatsResponse(
        assignment_id=asg.id,
        title=asg.title,
        language=AssignmentLanguage(asg.language),
        is_public_training=is_public_training_assignment(asg),
        ai_pass_threshold=float(asg.ai_pass_threshold),
        classes=[
            SetClassBriefDTO(id=c.id, name=c.name, class_code=c.class_code)
            for c in teacher_classes
        ],
        selected_class_id=class_id,
        total_students=total_students,
        submitted_students=submitted_students,
        submission_rate=submission_rate,
        correct_students=correct_students,
        correct_rate=correct_rate,
        ai_passed_students=ai_passed_students,
        ai_pass_rate=ai_pass_rate,
        avg_correct_score=avg_correct_score,
        avg_attempts_per_participant=avg_attempts,
        status_distribution=StatusDistributionDTO(**dist_counts),
        top_failed_cases=top_failed_cases,
        students=filtered_rows,
    )


async def get_teacher_review_queue(
    db: AsyncSession,
    teacher: User,
    assignment_id: UUID | None = None,
    class_id: UUID | None = None,
    status_param: str | None = SubmissionStatus.PENDING_TEACHER.value,
    page: int = 1,
    page_size: int = 20,
) -> TeacherReviewQueueResponse:
    """分页拉取当前教师归属作业的核验队列（支持按题目与班级筛选，默认排除 superseded）。"""
    if assignment_id is not None:
        asg = (
            await db.execute(select(Assignment).where(Assignment.id == assignment_id))
        ).scalar_one_or_none()
        if asg is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标作业不存在")
        if asg.teacher_id != teacher.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="权限不足：无权查看其他教师作业的待审队列",
            )

    class_student_filter = None
    if class_id is not None:
        cls = await db.get(CourseClass, class_id)
        if cls is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标班级不存在")
        if cls.teacher_id != teacher.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="权限不足：无权按其他教师的班级筛选核验队列",
            )
        class_student_filter = Submission.student_id.in_(
            select(ClassStudent.student_id).where(ClassStudent.class_id == class_id)
        )

    # 公开日常训练题（scope='public'/'standalone' 且无截止时间）仅判 AC/WA，不进入教师人工核验队列
    exclude_public_training = not_(
        and_(
            Assignment.scope.in_(
                [AssignmentScope.PUBLIC.value, AssignmentScope.STANDALONE.value]
            ),
            Assignment.deadline.is_(None),
        )
    )

    filters = [
        Assignment.teacher_id == teacher.id,
        Assignment.scope != AssignmentScope.SET_ITEM.value,
        exclude_public_training,
    ]
    if assignment_id is not None:
        filters.append(Submission.assignment_id == assignment_id)
    if class_student_filter is not None:
        filters.append(class_student_filter)

    clean_status = (status_param or "").strip()
    if not clean_status or clean_status == "all":
        filters.append(Submission.status != SubmissionStatus.SUPERSEDED.value)
    elif clean_status == "reviewed":
        filters.append(
            Submission.status.in_(
                [SubmissionStatus.CORRECT.value, SubmissionStatus.RETURNED.value]
            )
        )
    else:
        try:
            enum_status = SubmissionStatus(clean_status)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"非法的队列状态筛选值: {clean_status}",
            ) from exc
        filters.append(Submission.status == enum_status.value)

    total_stmt = (
        select(func.count(Submission.id))
        .join(Assignment, Submission.assignment_id == Assignment.id)
        .where(*filters)
    )
    total = int((await db.execute(total_stmt)).scalar_one() or 0)

    pending_filters = [
        Assignment.teacher_id == teacher.id,
        exclude_public_training,
        Submission.status == SubmissionStatus.PENDING_TEACHER.value,
    ]
    if assignment_id is not None:
        pending_filters.append(Submission.assignment_id == assignment_id)
    if class_student_filter is not None:
        pending_filters.append(class_student_filter)
    pending_total_stmt = (
        select(func.count(Submission.id))
        .join(Assignment, Submission.assignment_id == Assignment.id)
        .where(*pending_filters)
    )
    pending_total_count = int((await db.execute(pending_total_stmt)).scalar_one() or 0)

    items_stmt = (
        select(Submission)
        .join(Assignment, Submission.assignment_id == Assignment.id)
        .options(
            selectinload(Submission.assignment),
            selectinload(Submission.student),
            selectinload(Submission.review_report),
            selectinload(Submission.teacher_review),
        )
        .where(*filters)
        .order_by(Submission.created_at.asc(), Submission.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    page_subs = (await db.execute(items_stmt)).scalars().all()

    # 批量解析同一生同题上一版本 prev_submission_id（支持教师一键查看 Diff）
    prev_map: dict[UUID, UUID] = {}
    candidates_for_prev = [s for s in page_subs if s.version_no > 1]
    if candidates_for_prev:
        pair_clauses = [
            and_(
                Submission.assignment_id == s.assignment_id,
                Submission.student_id == s.student_id,
                Submission.version_no < s.version_no,
            )
            for s in candidates_for_prev
        ]
        prev_stmt = (
            select(
                Submission.id,
                Submission.assignment_id,
                Submission.student_id,
                Submission.version_no,
            )
            .where(or_(*pair_clauses))
            .order_by(Submission.version_no.desc())
        )
        prev_rows = (await db.execute(prev_stmt)).all()
        for s in candidates_for_prev:
            for pr in prev_rows:
                if (
                    pr.assignment_id == s.assignment_id
                    and pr.student_id == s.student_id
                    and pr.version_no < s.version_no
                ):
                    prev_map[s.id] = pr.id
                    break

    queue_items: list[TeacherQueueItemDTO] = []
    for sub in page_subs:
        asg = sub.assignment
        stu = sub.student
        rep = sub.review_report
        tr = sub.teacher_review
        ga = (
            rep.guardrail_audit
            if (rep is not None and isinstance(rep.guardrail_audit, dict))
            else {}
        )
        guardrail_triggered = bool(
            ga.get("l1_l2_triggered", False) or ga.get("fallback_applied", False)
        )

        queue_items.append(
            TeacherQueueItemDTO(
                submission_id=sub.id,
                assignment_id=sub.assignment_id,
                assignment_title=asg.title,
                language=AssignmentLanguage(asg.language),
                ai_pass_threshold=float(asg.ai_pass_threshold),
                student_id=sub.student_id,
                student_display_name=stu.display_name,
                student_no=stu.student_no,
                version_no=sub.version_no,
                prev_submission_id=prev_map.get(sub.id),
                status=SubmissionStatus(sub.status),
                ai_score=float(rep.ai_score) if rep is not None else 0.0,
                test_pass_rate=float(rep.test_pass_rate) if rep is not None else 0.0,
                public_passed_count=rep.public_passed_count if rep is not None else 0,
                public_total_count=rep.public_total_count if rep is not None else 0,
                hidden_passed_count=rep.hidden_passed_count if rep is not None else 0,
                hidden_total_count=rep.hidden_total_count if rep is not None else 0,
                is_degraded=rep.is_degraded if rep is not None else False,
                guardrail_triggered=guardrail_triggered,
                final_score=(
                    float(tr.final_score)
                    if (tr is not None and tr.final_score is not None)
                    else None
                ),
                teacher_comment=tr.teacher_comment if tr is not None else None,
                submitted_at=sub.created_at,
                reviewed_at=tr.reviewed_at if tr is not None else None,
            )
        )

    return TeacherReviewQueueResponse(
        total=total,
        page=page,
        page_size=page_size,
        pending_total_count=pending_total_count,
        items=queue_items,
    )


async def submit_teacher_review_decision(
    db: AsyncSession,
    submission_id: UUID,
    teacher: User,
    req: TeacherReviewDecisionRequest,
) -> TeacherReviewDecisionResponse:
    """统一组级行锁核验作业归属与 pending_teacher 状态，写入终审记录并流转提交状态。"""
    # Step 1: 仅无锁读取归属键 (assignment_id, student_id)，避免单行先锁与 tx1/tx2 组锁产生锁序死锁
    meta_row = (
        await db.execute(
            select(Submission.assignment_id, Submission.student_id).where(
                Submission.id == submission_id
            )
        )
    ).first()
    if meta_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标提交记录不存在")

    group_subs = await lock_submission_group(
        db,
        meta_row.assignment_id,
        meta_row.student_id,
        populate_existing=True,
    )
    sub = next((s for s in group_subs if s.id == submission_id), None)
    if sub is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标提交记录不存在")

    asg = await db.get(Assignment, sub.assignment_id)
    if asg is None or asg.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="权限不足：无权终审其他教师作业的提交记录",
        )

    if sub.status != SubmissionStatus.PENDING_TEACHER.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"当前提交状态为 '{sub.status}'（非 'pending_teacher'），"
                "可能已被新版本覆盖 (superseded) 或已完成终审"
            ),
        )

    if req.decision == TeacherDecision.CORRECT:
        if req.final_score is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="审核通过时必须填写终审得分",
            )
        if float(req.final_score) < 0 or float(req.final_score) > float(asg.max_score):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"终审得分 {req.final_score} 超出本题允许范围 [0, {float(asg.max_score)}]",
            )
        if any(s.status == SubmissionStatus.CORRECT.value and s.id != sub.id for s in group_subs):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="终审冲突：该生本题已存在通过 (correct) 记录",
            )

    now = datetime.now(UTC)
    new_review = TeacherReview(
        submission_id=sub.id,
        teacher_id=teacher.id,
        decision=req.decision.value,
        final_score=req.final_score if req.decision == TeacherDecision.CORRECT else None,
        teacher_comment=req.teacher_comment,
        reviewed_at=now,
    )
    db.add(new_review)
    sub.status = req.decision.value
    sub.updated_at = now

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="终审冲突：该提交已存在终审记录或该生本题已存在通过 (correct) 记录",
        ) from exc

    await db.refresh(new_review)
    return TeacherReviewDecisionResponse(
        review_id=new_review.id,
        submission_id=sub.id,
        assignment_id=sub.assignment_id,
        student_id=sub.student_id,
        status=SubmissionStatus(sub.status),
        decision=TeacherDecision(new_review.decision),
        final_score=(
            float(new_review.final_score) if new_review.final_score is not None else None
        ),
        teacher_comment=new_review.teacher_comment,
        reviewed_at=new_review.reviewed_at,
    )


async def batch_approve_teacher_reviews(
    db: AsyncSession,
    teacher: User,
    req: TeacherBatchApproveRequest,
) -> TeacherBatchApproveResponse:
    """教师批量采纳 AI 建议分并将所选待终审提交核定为通过 (correct)。"""
    seen_ids: list[UUID] = []
    seen_set: set[UUID] = set()
    for sid in req.submission_ids:
        if sid not in seen_set:
            seen_set.add(sid)
            seen_ids.append(sid)

    approved_ids: list[UUID] = []
    skipped_items: list[TeacherBatchApproveSkippedItem] = []
    clean_comment = req.teacher_comment.strip() or "AI 初审通过且代码规范良好，教师批量复核通过。"

    for sub_id in seen_ids:
        meta_row = (
            await db.execute(
                select(Submission.assignment_id, Submission.student_id).where(
                    Submission.id == sub_id
                )
            )
        ).first()
        if meta_row is None:
            skipped_items.append(
                TeacherBatchApproveSkippedItem(submission_id=sub_id, reason="提交记录不存在")
            )
            continue

        group_subs = await lock_submission_group(
            db,
            meta_row.assignment_id,
            meta_row.student_id,
            populate_existing=True,
        )
        sub = next((s for s in group_subs if s.id == sub_id), None)
        if sub is None:
            skipped_items.append(
                TeacherBatchApproveSkippedItem(submission_id=sub_id, reason="提交记录不存在")
            )
            continue

        asg = await db.get(Assignment, sub.assignment_id)
        if asg is None or asg.teacher_id != teacher.id:
            await db.rollback()
            skipped_items.append(
                TeacherBatchApproveSkippedItem(
                    submission_id=sub_id,
                    reason="无权终审其他教师作业的提交记录",
                )
            )
            continue

        if sub.status != SubmissionStatus.PENDING_TEACHER.value:
            await db.rollback()
            skipped_items.append(
                TeacherBatchApproveSkippedItem(
                    submission_id=sub_id,
                    reason=f"当前状态为 {sub.status}，已非待终审状态",
                )
            )
            continue

        if any(s.status == SubmissionStatus.CORRECT.value and s.id != sub.id for s in group_subs):
            await db.rollback()
            skipped_items.append(
                TeacherBatchApproveSkippedItem(
                    submission_id=sub_id,
                    reason="该生本题已存在通过归档记录",
                )
            )
            continue

        rep = (
            await db.execute(
                select(Submission)
                .options(selectinload(Submission.review_report))
                .where(Submission.id == sub.id)
            )
        ).scalar_one_or_none()
        ai_score_raw = (
            float(rep.review_report.ai_score)
            if (rep is not None and rep.review_report is not None)
            else float(asg.ai_pass_threshold)
        )
        final_score = round(min(float(asg.max_score), max(0.0, ai_score_raw)), 2)

        now = datetime.now(UTC)
        db.add(
            TeacherReview(
                submission_id=sub.id,
                teacher_id=teacher.id,
                decision=TeacherDecision.CORRECT.value,
                final_score=final_score,
                teacher_comment=clean_comment,
                reviewed_at=now,
            )
        )
        sub.status = SubmissionStatus.CORRECT.value
        sub.updated_at = now
        try:
            await db.commit()
            approved_ids.append(sub.id)
        except IntegrityError:
            await db.rollback()
            skipped_items.append(
                TeacherBatchApproveSkippedItem(
                    submission_id=sub_id,
                    reason="并发终审冲突，请刷新队列后重试",
                )
            )

    return TeacherBatchApproveResponse(
        approved_count=len(approved_ids),
        skipped_count=len(skipped_items),
        approved_ids=approved_ids,
        skipped_items=skipped_items,
    )
