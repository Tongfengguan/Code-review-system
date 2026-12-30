"""教师端套题分班学情统计、跨题高频失败用例与 Rubric 薄弱项聚合服务。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from app.models.assignment_set import AssignmentSetItem, SetSubmission
from app.models.course_class import ClassStudent, CourseClass
from app.models.review_report import ReviewReport
from app.models.submission import Submission
from app.models.user import User
from app.schemas.enums import (
    AssignmentLanguage,
    SetSubmissionStatus,
    StudentAssignmentViewStatus,
)
from app.schemas.sets import (
    SetClassBriefDTO,
    TeacherSetItemPassRateDTO,
    TeacherSetRubricWeaknessDTO,
    TeacherSetStatsItemHeaderDTO,
    TeacherSetStatsResponse,
    TeacherSetStudentItemScoreDTO,
    TeacherSetStudentRowDTO,
    TeacherSetTopFailedCaseDTO,
)
from app.services.analytics_helpers import accumulate_case_failures, build_case_meta_map
from app.services.sets.domain import (
    compute_weighted_part,
    get_teacher_owned_set,
    parse_item_snapshots,
    parse_uuid_or_none,
    pick_best_ai_passed_submission,
    pick_pass_rate_extremes,
)


async def _load_target_students_for_set(
    db: AsyncSession,
    target_class_ids: list[UUID],
    class_name_map: dict[UUID, str],
) -> tuple[list[User], dict[UUID, list[str]]]:
    student_map: dict[UUID, User] = {}
    student_class_names: dict[UUID, list[str]] = {}
    if not target_class_ids:
        return [], student_class_names

    mem_rows = list(
        (
            await db.execute(
                select(ClassStudent)
                .options(selectinload(ClassStudent.student))
                .where(ClassStudent.class_id.in_(target_class_ids))
            )
        )
        .scalars()
        .all()
    )
    for m in mem_rows:
        student_map[m.student_id] = m.student
        cname = class_name_map.get(m.class_id, "")
        if cname:
            lst = student_class_names.setdefault(m.student_id, [])
            if cname not in lst:
                lst.append(cname)

    students_sorted = sorted(
        student_map.values(),
        key=lambda u: ((u.student_no or u.username or ""), u.display_name),
    )
    return students_sorted, student_class_names


def _build_set_case_and_rubric_meta(
    sorted_items: list[AssignmentSetItem],
) -> tuple[dict[UUID, dict[str, dict[str, Any]]], dict[tuple[UUID, str], dict[str, Any]]]:
    case_meta_by_asg: dict[UUID, dict[str, dict[str, Any]]] = {}
    rubric_meta_by_asg: dict[tuple[UUID, str], dict[str, Any]] = {}
    for it in sorted_items:
        asg = it.assignment
        case_meta_by_asg[asg.id] = build_case_meta_map(asg.test_cases_config)
        for r in asg.rubric_config or []:
            if isinstance(r, dict) and "item_id" in r:
                rid = str(r["item_id"])
                rubric_meta_by_asg[(asg.id, rid)] = {
                    "assignment_title": asg.title,
                    "title": str(r.get("title") or rid),
                    "max_score": float(r.get("max_score") or 0.0),
                }
    return case_meta_by_asg, rubric_meta_by_asg


def _accumulate_rubric_scores(
    asg_id: UUID,
    asg_title: str,
    rep: ReviewReport,
    rubric_meta_by_asg: dict[tuple[UUID, str], dict[str, Any]],
    rubric_sum: dict[tuple[UUID, str], float],
    rubric_cnt: dict[tuple[UUID, str], int],
    rubric_dyn: dict[tuple[UUID, str], dict[str, Any]],
) -> None:
    if not isinstance(rep.rubric_scores, list) or rep.short_circuited or rep.is_degraded:
        return
    for rs in rep.rubric_scores:
        if not isinstance(rs, dict) or "item_id" not in rs:
            continue
        rid = str(rs["item_id"])
        rkey = (asg_id, rid)
        raw_sc = rs.get("awarded_score")
        if raw_sc is None:
            raw_sc = rs.get("score")
        sc_val = float(raw_sc or 0.0)
        max_val = float(rs.get("max_score") or 0.0)
        if max_val <= 0:
            max_val = float(rubric_meta_by_asg.get(rkey, {}).get("max_score", 0.0))
        if max_val > 0:
            rubric_sum[rkey] = rubric_sum.get(rkey, 0.0) + sc_val
            rubric_cnt[rkey] = rubric_cnt.get(rkey, 0) + 1
            if rkey not in rubric_dyn:
                rubric_dyn[rkey] = {
                    "assignment_title": asg_title,
                    "title": str(rs.get("title") or rid),
                    "max_score": max_val,
                }


def _rank_set_top_failed_cases(
    sorted_items: list[AssignmentSetItem],
    case_meta_by_asg: dict[UUID, dict[str, dict[str, Any]]],
    case_eval_by_asg: dict[UUID, dict[str, int]],
    case_fail_by_asg: dict[UUID, dict[str, int]],
    case_dyn_by_asg: dict[UUID, dict[str, dict[str, Any]]],
) -> list[TeacherSetTopFailedCaseDTO]:
    asg_title_map = {it.assignment_id: it.assignment.title for it in sorted_items}
    failed_rank: list[tuple[int, float, int, str, TeacherSetTopFailedCaseDTO]] = []
    for aid, fail_map in case_fail_by_asg.items():
        eval_map = case_eval_by_asg.get(aid, {})
        cfg_meta = case_meta_by_asg.get(aid, {})
        dyn_meta = case_dyn_by_asg.get(aid, {})
        for cid, fail_cnt in fail_map.items():
            if fail_cnt <= 0:
                continue
            eval_cnt = max(fail_cnt, eval_map.get(cid, fail_cnt))
            fail_rate = round(fail_cnt / eval_cnt, 4)
            meta = cfg_meta.get(cid) or dyn_meta.get(cid) or {}
            dto = TeacherSetTopFailedCaseDTO(
                assignment_id=aid,
                assignment_title=asg_title_map.get(aid, ""),
                case_id=cid,
                name=meta.get("name"),
                is_public=bool(meta.get("is_public", True)),
                fail_count=fail_cnt,
                evaluated_count=eval_cnt,
                fail_rate=fail_rate,
            )
            failed_rank.append((-fail_cnt, -fail_rate, int(meta.get("order", 9999)), cid, dto))
    failed_rank.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
    return [item[4] for item in failed_rank[:5]]


def _rank_set_rubric_weaknesses(
    rubric_meta_by_asg: dict[tuple[UUID, str], dict[str, Any]],
    rubric_sum: dict[tuple[UUID, str], float],
    rubric_cnt: dict[tuple[UUID, str], int],
    rubric_dyn: dict[tuple[UUID, str], dict[str, Any]],
) -> list[TeacherSetRubricWeaknessDTO]:
    rubric_rank: list[tuple[float, int, str, TeacherSetRubricWeaknessDTO]] = []
    for (aid, rid), total_sc in rubric_sum.items():
        cnt = rubric_cnt.get((aid, rid), 0)
        if cnt <= 0:
            continue
        meta = rubric_meta_by_asg.get((aid, rid)) or rubric_dyn.get((aid, rid)) or {}
        max_sc = float(meta.get("max_score") or 0.0)
        if max_sc <= 0:
            continue
        avg_sc = round(total_sc / cnt, 2)
        avg_rate = round(min(1.0, max(0.0, avg_sc / max_sc)), 4)
        dto = TeacherSetRubricWeaknessDTO(
            assignment_id=aid,
            assignment_title=str(meta.get("assignment_title") or ""),
            item_id=rid,
            title=str(meta.get("title") or rid),
            avg_score=avg_sc,
            max_score=max_sc,
            avg_rate=avg_rate,
            sample_count=cnt,
        )
        rubric_rank.append((avg_rate, -cnt, rid, dto))
    rubric_rank.sort(key=lambda x: (x[0], x[1], x[2]))
    return [item[3] for item in rubric_rank[:6]]


def _build_item_pass_rate_headers(
    sorted_items: list[AssignmentSetItem],
    all_rows: list[TeacherSetStudentRowDTO],
    total_stu_cnt: int,
) -> tuple[
    list[TeacherSetStatsItemHeaderDTO],
    TeacherSetItemPassRateDTO | None,
    TeacherSetItemPassRateDTO | None,
]:
    passed_cnt_by_asg: dict[UUID, int] = {it.assignment_id: 0 for it in sorted_items}
    attempted_cnt_by_asg: dict[UUID, int] = {it.assignment_id: 0 for it in sorted_items}
    for row in all_rows:
        for sc in row.item_scores:
            if sc.is_ai_passed:
                passed_cnt_by_asg[sc.assignment_id] = (
                    passed_cnt_by_asg.get(sc.assignment_id, 0) + 1
                )
            if sc.latest_status != StudentAssignmentViewStatus.UNSUBMITTED:
                attempted_cnt_by_asg[sc.assignment_id] = (
                    attempted_cnt_by_asg.get(sc.assignment_id, 0) + 1
                )

    stats_item_rates: list[TeacherSetItemPassRateDTO] = []
    item_headers_dto: list[TeacherSetStatsItemHeaderDTO] = []
    for it in sorted_items:
        p_cnt = passed_cnt_by_asg.get(it.assignment_id, 0)
        a_cnt = attempted_cnt_by_asg.get(it.assignment_id, 0)
        p_rate = round(p_cnt / total_stu_cnt, 4) if total_stu_cnt > 0 else 0.0
        stats_item_rates.append(
            TeacherSetItemPassRateDTO(
                assignment_id=it.assignment_id,
                title=it.assignment.title,
                sort_order=it.sort_order,
                weight_percent=float(it.weight_percent),
                passed_count=p_cnt,
                attempted_count=a_cnt,
                total_students=total_stu_cnt,
                pass_rate=p_rate,
            )
        )
        item_headers_dto.append(
            TeacherSetStatsItemHeaderDTO(
                set_item_id=it.id,
                assignment_id=it.assignment_id,
                title=it.assignment.title,
                language=AssignmentLanguage(it.assignment.language),
                weight_percent=float(it.weight_percent),
                ai_pass_threshold=float(it.assignment.ai_pass_threshold),
                max_score=float(it.assignment.max_score),
                passed_count=p_cnt,
                attempted_count=a_cnt,
                pass_rate=p_rate,
            )
        )
    highest, lowest = pick_pass_rate_extremes(stats_item_rates)
    return item_headers_dto, highest, lowest


async def get_teacher_set_stats(
    db: AsyncSession,
    set_id: UUID,
    teacher: User,
    *,
    class_id: UUID | None = None,
    status_filter: SetSubmissionStatus | None = None,
    keyword: str | None = None,
) -> TeacherSetStatsResponse:
    """查看套题各班学生作答进度、单题 AI 达标与加权总分学情统计。"""
    aset = await get_teacher_owned_set(db, set_id, teacher)
    assigned_classes: list[CourseClass] = [
        lk.course_class for lk in sorted(aset.class_links, key=lambda x: x.course_class.name)
    ]
    assigned_class_ids = {c.id for c in assigned_classes}

    if class_id is not None and class_id not in assigned_class_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="所选班级未分配此作业套题",
        )

    target_class_ids = [class_id] if class_id is not None else list(assigned_class_ids)
    class_name_map = {c.id: c.name for c in assigned_classes}
    students_sorted, student_class_names = await _load_target_students_for_set(
        db, target_class_ids, class_name_map
    )
    student_ids = [u.id for u in students_sorted]
    sorted_items = sorted(aset.items, key=lambda x: x.sort_order)
    asg_ids = [it.assignment_id for it in sorted_items]

    set_sub_map: dict[UUID, SetSubmission] = {}
    if student_ids:
        ss_rows = list(
            (
                await db.execute(
                    select(SetSubmission).where(
                        SetSubmission.set_id == aset.id,
                        SetSubmission.student_id.in_(student_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        set_sub_map = {ss.student_id: ss for ss in ss_rows}

    subs_by_stu_asg: dict[tuple[UUID, UUID], list[Submission]] = {}
    if student_ids and asg_ids:
        sub_rows = list(
            (
                await db.execute(
                    select(Submission)
                    .options(
                        defer(Submission.source_code),
                        selectinload(Submission.review_report).defer(ReviewReport.annotations),
                        selectinload(Submission.review_report).defer(ReviewReport.summary_markdown),
                    )
                    .where(
                        Submission.student_id.in_(student_ids),
                        Submission.assignment_id.in_(asg_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        for sub in sub_rows:
            subs_by_stu_asg.setdefault((sub.student_id, sub.assignment_id), []).append(sub)

    case_meta_by_asg, rubric_meta_by_asg = _build_set_case_and_rubric_meta(sorted_items)
    case_eval_by_asg: dict[UUID, dict[str, int]] = {}
    case_fail_by_asg: dict[UUID, dict[str, int]] = {}
    case_dyn_by_asg: dict[UUID, dict[str, dict[str, Any]]] = {}
    rubric_sum: dict[tuple[UUID, str], float] = {}
    rubric_cnt: dict[tuple[UUID, str], int] = {}
    rubric_dyn: dict[tuple[UUID, str], dict[str, Any]] = {}

    all_rows: list[TeacherSetStudentRowDTO] = []
    submitted_cnt = pending_cnt = correct_cnt = returned_cnt = in_progress_cnt = 0
    ai_scores_for_avg: list[float] = []
    final_scores_for_avg: list[float] = []

    for stu in students_sorted:
        ss = set_sub_map.get(stu.id)
        st = SetSubmissionStatus(ss.status) if ss is not None else SetSubmissionStatus.IN_PROGRESS
        if st == SetSubmissionStatus.PENDING_TEACHER:
            pending_cnt += 1
            submitted_cnt += 1
        elif st == SetSubmissionStatus.CORRECT:
            correct_cnt += 1
            submitted_cnt += 1
        elif st == SetSubmissionStatus.RETURNED:
            returned_cnt += 1
            submitted_cnt += 1
        else:
            in_progress_cnt += 1

        snap_by_asg = parse_item_snapshots(ss.item_snapshots if ss is not None else None)
        item_scores_dto: list[TeacherSetStudentItemScoreDTO] = []
        stu_ai_passed = 0
        raw_ai_sum = 0.0

        for it in sorted_items:
            asg = it.assignment
            grp = subs_by_stu_asg.get((stu.id, asg.id), [])
            latest = max(grp, key=lambda s: s.version_no) if grp else None
            best = pick_best_ai_passed_submission(grp)
            snap = snap_by_asg.get(str(asg.id))

            if latest is not None and latest.review_report is not None:
                rep = latest.review_report
                accumulate_case_failures(
                    rep.tool_evidence,
                    case_eval_by_asg.setdefault(asg.id, {}),
                    case_fail_by_asg.setdefault(asg.id, {}),
                    case_dyn_by_asg.setdefault(asg.id, {}),
                )
                _accumulate_rubric_scores(
                    asg.id,
                    asg.title,
                    rep,
                    rubric_meta_by_asg,
                    rubric_sum,
                    rubric_cnt,
                    rubric_dyn,
                )

            snap_sub_id = parse_uuid_or_none(snap.submission_id if snap is not None else None)
            if st in (SetSubmissionStatus.PENDING_TEACHER, SetSubmissionStatus.CORRECT) and snap:
                b_ai: float | None = float(snap.ai_score)
                f_sc = snap.final_score
                passed = True
                resolved_best_sub_id = snap_sub_id or (best.id if best is not None else None)
            else:
                b_ai = (
                    float(best.review_report.ai_score)
                    if (best is not None and best.review_report is not None)
                    else None
                )
                f_sc = None
                passed = b_ai is not None
                resolved_best_sub_id = best.id if best is not None else None

            if passed and b_ai is not None:
                stu_ai_passed += 1
                raw_ai_sum += compute_weighted_part(
                    b_ai, float(asg.max_score), float(it.weight_percent)
                )
                w_sc = round(
                    compute_weighted_part(
                        f_sc if f_sc is not None else b_ai,
                        float(asg.max_score),
                        float(it.weight_percent),
                    ),
                    2,
                )
            else:
                w_sc = 0.0

            item_scores_dto.append(
                TeacherSetStudentItemScoreDTO(
                    assignment_id=asg.id,
                    is_ai_passed=passed,
                    best_ai_score=b_ai,
                    final_score=f_sc,
                    weighted_score=w_sc,
                    latest_status=(
                        StudentAssignmentViewStatus(latest.status)
                        if latest is not None
                        else StudentAssignmentViewStatus.UNSUBMITTED
                    ),
                    latest_submission_id=latest.id if latest is not None else None,
                    best_submission_id=resolved_best_sub_id,
                )
            )

        ai_w = (
            float(ss.ai_weighted_score)
            if (
                ss is not None
                and ss.ai_weighted_score is not None
                and st in (SetSubmissionStatus.PENDING_TEACHER, SetSubmissionStatus.CORRECT)
            )
            else round(min(100.0, max(0.0, raw_ai_sum)), 2)
        )
        final_w = (
            float(ss.final_weighted_score)
            if (ss is not None and ss.final_weighted_score is not None)
            else None
        )
        if st in (SetSubmissionStatus.PENDING_TEACHER, SetSubmissionStatus.CORRECT):
            ai_scores_for_avg.append(ai_w)
        if final_w is not None:
            final_scores_for_avg.append(final_w)

        all_rows.append(
            TeacherSetStudentRowDTO(
                student_id=stu.id,
                display_name=stu.display_name,
                student_no=stu.student_no,
                class_names=sorted(student_class_names.get(stu.id, [])),
                set_submission_id=ss.id if ss is not None else None,
                status=st,
                ai_passed_count=stu_ai_passed,
                item_count=len(sorted_items),
                ai_weighted_score=ai_w,
                final_weighted_score=final_w,
                submitted_at=ss.submitted_at if ss is not None else None,
                reviewed_at=ss.reviewed_at if ss is not None else None,
                item_scores=item_scores_dto,
            )
        )

    filtered_rows = all_rows
    if status_filter is not None:
        filtered_rows = [r for r in filtered_rows if r.status == status_filter]
    if keyword and keyword.strip():
        kw = keyword.strip().lower()
        filtered_rows = [
            r
            for r in filtered_rows
            if kw in r.display_name.lower()
            or (r.student_no is not None and kw in r.student_no.lower())
        ]

    top_failed_cases = _rank_set_top_failed_cases(
        sorted_items, case_meta_by_asg, case_eval_by_asg, case_fail_by_asg, case_dyn_by_asg
    )
    rubric_weaknesses = _rank_set_rubric_weaknesses(
        rubric_meta_by_asg, rubric_sum, rubric_cnt, rubric_dyn
    )
    total_stu_cnt = len(students_sorted)
    item_headers_dto, highest_pass_item, lowest_pass_item = _build_item_pass_rate_headers(
        sorted_items, all_rows, total_stu_cnt
    )

    return TeacherSetStatsResponse(
        set_id=aset.id,
        title=aset.title,
        deadline=aset.deadline,
        is_published=aset.is_published,
        classes=[
            SetClassBriefDTO(id=c.id, name=c.name, class_code=c.class_code)
            for c in assigned_classes
        ],
        selected_class_id=class_id,
        items=item_headers_dto,
        total_students=total_stu_cnt,
        submitted_count=submitted_cnt,
        pending_teacher_count=pending_cnt,
        correct_count=correct_cnt,
        returned_count=returned_cnt,
        in_progress_count=in_progress_cnt,
        avg_ai_weighted_score=(
            round(sum(ai_scores_for_avg) / len(ai_scores_for_avg), 2)
            if ai_scores_for_avg
            else None
        ),
        avg_final_weighted_score=(
            round(sum(final_scores_for_avg) / len(final_scores_for_avg), 2)
            if final_scores_for_avg
            else None
        ),
        highest_pass_rate_item=highest_pass_item,
        lowest_pass_rate_item=lowest_pass_item,
        top_failed_cases=top_failed_cases,
        rubric_weaknesses=rubric_weaknesses,
        students=filtered_rows,
    )
