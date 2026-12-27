"""幂等数据库种子初始化脚本（创建原型演示师生账号与课程种子作业）。"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import DEV_ENV_NAME, REPO_ROOT, settings
from app.core.database import AsyncSessionLocal
from app.core.security import hash_password, verify_password
from app.models.assignment import Assignment
from app.models.user import User
from app.schemas.assignments import AssignmentCreateRequest
from app.schemas.enums import UserRole

DEFAULT_FUTURE_DEADLINE = datetime(2027, 6, 30, 23, 59, 59, tzinfo=UTC)
PUBLIC_PROBLEMS_JSON_PATH = REPO_ROOT / "datasets" / "public_problems.json"


def ensure_demo_seed_allowed(
    app_env: str | None = None,
    allow_demo_accounts: bool | None = None,
) -> None:
    """演示账号与默认密码仅允许在明确的 APP_ENV=development 且未显式禁用演示账号时创建。"""
    effective_env = (settings.APP_ENV if app_env is None else app_env).strip().lower()
    if effective_env != DEV_ENV_NAME:
        raise RuntimeError(
            "安全限制：演示账号与默认密码仅允许在 APP_ENV=development 开发模式下创建"
        )
    effective_allow = (
        settings.ALLOW_DEMO_ACCOUNTS
        if (app_env is None and allow_demo_accounts is None)
        else allow_demo_accounts
    )
    if effective_allow is False:
        raise RuntimeError(
            "安全限制：当前配置已通过 ALLOW_DEMO_ACCOUNTS=false 禁用默认演示账号种子创建"
        )

DEMO_USERS: tuple[dict[str, str | None], ...] = (
    {
        "username": "T2018042",
        "display_name": "戴伟敏",
        "student_no": None,
        "password": "123456",
        "role": UserRole.TEACHER.value,
    },
    {
        "username": "2023300057",
        "display_name": "郑俊杰",
        "student_no": "2023300057",
        "password": "123456",
        "role": UserRole.STUDENT.value,
    },
    {
        "username": "2023300058",
        "display_name": "林晓宇",
        "student_no": "2023300058",
        "password": "123456",
        "role": UserRole.STUDENT.value,
    },
    {
        "username": "2023300059",
        "display_name": "陈佳豪",
        "student_no": "2023300059",
        "password": "123456",
        "role": UserRole.STUDENT.value,
    },
)


class SeedAssignmentSpec(AssignmentCreateRequest):
    """种子作业规范模型（显式保留并校验 reference_solution 参考解等完整种子字段）。"""


def _normalize_future_deadline(raw_deadline: Any) -> datetime:
    """解析截止时间并确保严格处于当前系统时间之后。"""
    now = datetime.now(UTC)
    if isinstance(raw_deadline, datetime):
        dt = raw_deadline if raw_deadline.tzinfo else raw_deadline.replace(tzinfo=UTC)
        return dt if dt > now else DEFAULT_FUTURE_DEADLINE
    if isinstance(raw_deadline, str) and raw_deadline.strip():
        try:
            text_val = raw_deadline.strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(text_val)
            dt = dt if dt.tzinfo else dt.replace(tzinfo=UTC)
            return dt if dt > now else DEFAULT_FUTURE_DEADLINE
        except ValueError:
            return DEFAULT_FUTURE_DEADLINE
    return DEFAULT_FUTURE_DEADLINE


def _normalize_optional_deadline(raw: dict[str, Any]) -> datetime | None:
    """种子显式声明 deadline=null（公开训练题）时保留 None，否则归一为未来时间。"""
    if "deadline" in raw and raw["deadline"] is None:
        return None
    return _normalize_future_deadline(raw.get("deadline"))


def _normalize_raw_assignment(raw: dict[str, Any]) -> SeedAssignmentSpec | None:
    """兼容外部评测题库 JSON（保留 reference_solution 字段，忽略 slug 等元字段）并校验。"""
    try:
        raw_rubrics = raw.get("rubric_config") or raw.get("rubric") or []
        norm_rubrics: list[dict[str, Any]] = []
        for idx, r in enumerate(raw_rubrics, start=1):
            if not isinstance(r, dict):
                continue
            norm_rubrics.append(
                {
                    "item_id": r.get("item_id") or r.get("id") or f"item_{idx}",
                    "title": r.get("title") or r.get("name") or f"评分项 {idx}",
                    "max_score": float(
                        r.get("max_score")
                        if r.get("max_score") is not None
                        else (r.get("weight") or r.get("score") or 0)
                    ),
                    "criteria": str(r.get("criteria") or r.get("description") or ""),
                }
            )

        raw_cases = raw.get("test_cases_config") or raw.get("test_cases") or []
        norm_cases: list[dict[str, Any]] = []
        for idx, c in enumerate(raw_cases, start=1):
            if not isinstance(c, dict):
                continue
            norm_cases.append(
                {
                    "case_id": str(c.get("case_id") or f"TC{idx}"),
                    "name": c.get("name"),
                    "is_public": bool(c.get("is_public", True)),
                    "input": c.get("input"),
                    "expected": c.get("expected"),
                    "description": c.get("description"),
                }
            )

        raw_ref = raw.get("reference_solution")
        reference_solution = (
            str(raw_ref).replace("\r\n", "\n")
            if isinstance(raw_ref, str) and raw_ref.strip()
            else None
        )

        language = str(raw.get("language", "python")).strip().lower()
        payload = {
            "title": str(raw.get("title", "")).strip(),
            "description_md": str(
                raw.get("description_md") or raw.get("description") or ""
            ).strip(),
            "language": language,
            "starter_code": str(raw.get("starter_code") or ""),
            "reference_solution": reference_solution,
            "entry_signature": raw.get("entry_signature") if language == "python" else {},
            "rubric_config": norm_rubrics,
            "test_cases_config": norm_cases,
            "ai_pass_threshold": float(raw.get("ai_pass_threshold", 60.0)),
            "max_score": float(raw.get("max_score", 100.0)),
            "policy_level": str(raw.get("policy_level", "strict_socratic")),
            "deadline": _normalize_optional_deadline(raw),
            "is_published": bool(raw.get("is_published", True)),
        }
        return SeedAssignmentSpec.model_validate(payload)
    except Exception:
        return None


def _load_specs_from_json_file(path: Path) -> list[SeedAssignmentSpec]:
    """从单个 JSON 文件读取并校验种子题目列表。"""
    loaded: list[SeedAssignmentSpec] = []
    if not path.is_file():
        return loaded
    try:
        raw_data = json.loads(path.read_text(encoding="utf-8"))
        raw_items: list[Any] = []
        if isinstance(raw_data, list):
            raw_items = raw_data
        elif isinstance(raw_data, dict):
            candidate = raw_data.get("assignments") or raw_data.get("items")
            if isinstance(candidate, list):
                raw_items = candidate

        for item in raw_items:
            if isinstance(item, dict):
                validated = _normalize_raw_assignment(item)
                if validated is not None:
                    loaded.append(validated)
    except Exception:
        return []
    return loaded


def _load_seed_assignment_specs(
    assignments_json_path: Path | None = None,
    *,
    include_public_problems: bool = True,
) -> tuple[list[SeedAssignmentSpec], str]:
    """优先从指定 JSON 或 datasets/seed_assignments.json + datasets/public_problems.json 加载。"""
    target_path = (
        assignments_json_path
        if assignments_json_path is not None
        else (REPO_ROOT / "datasets" / "seed_assignments.json")
    )

    loaded_specs = _load_specs_from_json_file(target_path)
    sources: list[str] = [str(target_path)] if loaded_specs else []

    if (
        assignments_json_path is None
        and include_public_problems
        and PUBLIC_PROBLEMS_JSON_PATH.is_file()
    ):
        existing_titles = {s.title for s in loaded_specs}
        public_specs = _load_specs_from_json_file(PUBLIC_PROBLEMS_JSON_PATH)
        added_public = [s for s in public_specs if s.title not in existing_titles]
        if added_public:
            loaded_specs.extend(added_public)
            sources.append(str(PUBLIC_PROBLEMS_JSON_PATH))

    return loaded_specs, " + ".join(sources)


async def seed_database(
    session: AsyncSession,
    assignments_json_path: Path | None = None,
    *,
    app_env: str | None = None,
    overwrite_existing: bool = False,
    include_public_problems: bool = True,
) -> dict[str, Any]:
    """幂等初始化演示师生账号与课程种子作业（仅允许在 development 模式下执行）。

    - overwrite_existing=False（默认）：同名题目已存在时不覆盖教师已调整的 deadline 等配置，
      仅在 existing_asg.reference_solution 为空时自动补齐标准参考解；
    - overwrite_existing=True：强制用种子题库覆盖同名题目的全部配置与未来截止时间。
    """
    ensure_demo_seed_allowed(app_env=app_env)
    now = datetime.now(UTC)
    teacher_user: User | None = None
    users_created = 0
    users_updated = 0

    for u_spec in DEMO_USERS:
        username = str(u_spec["username"])
        plain_pwd = str(u_spec["password"])
        res = await session.execute(select(User).where(User.username == username))
        existing_user = res.scalar_one_or_none()

        if existing_user is None:
            existing_user = User(
                username=username,
                display_name=str(u_spec["display_name"]),
                student_no=u_spec["student_no"],
                password_hash=hash_password(plain_pwd),
                role=str(u_spec["role"]),
                created_at=now,
                updated_at=now,
            )
            session.add(existing_user)
            users_created += 1
        else:
            existing_user.display_name = str(u_spec["display_name"])
            existing_user.student_no = u_spec["student_no"]
            existing_user.role = str(u_spec["role"])
            if not verify_password(plain_pwd, existing_user.password_hash):
                existing_user.password_hash = hash_password(plain_pwd)
            existing_user.updated_at = now
            users_updated += 1

        if existing_user.role == UserRole.TEACHER.value and teacher_user is None:
            teacher_user = existing_user

    await session.flush()
    if teacher_user is None:
        raise RuntimeError("未找到演示教师账号，种子初始化异常")

    assignment_specs, source_label = _load_seed_assignment_specs(
        assignments_json_path,
        include_public_problems=include_public_problems,
    )
    assignments_created = 0
    assignments_updated = 0

    for spec in assignment_specs:
        entry_sig_json = (
            spec.entry_signature.model_dump(mode="json")
            if hasattr(spec.entry_signature, "model_dump")
            else dict(spec.entry_signature or {})
        )
        rubric_json = [r.model_dump(mode="json") for r in spec.rubric_config]
        cases_json = [c.model_dump(mode="json") for c in spec.test_cases_config]
        deadline_utc = (
            _normalize_future_deadline(spec.deadline) if spec.deadline is not None else None
        )

        res = await session.execute(
            select(Assignment).where(Assignment.title == spec.title).limit(1)
        )
        existing_asg = res.scalar_one_or_none()

        fields: dict[str, Any] = {
            "teacher_id": teacher_user.id,
            "description_md": spec.description_md,
            "language": spec.language.value,
            "starter_code": spec.starter_code,
            "reference_solution": spec.reference_solution,
            "entry_signature": entry_sig_json,
            "rubric_config": rubric_json,
            "test_cases_config": cases_json,
            "ai_pass_threshold": spec.ai_pass_threshold,
            "max_score": spec.max_score,
            "policy_level": spec.policy_level.value,
            "deadline": deadline_utc,
            "is_published": spec.is_published,
            "updated_at": now,
        }

        if existing_asg is None:
            session.add(Assignment(title=spec.title, created_at=now, **fields))
            assignments_created += 1
        elif overwrite_existing:
            for key, value in fields.items():
                setattr(existing_asg, key, value)
            assignments_updated += 1
        else:
            if (
                not existing_asg.reference_solution
                or not existing_asg.reference_solution.strip()
            ) and spec.reference_solution:
                existing_asg.reference_solution = spec.reference_solution
                existing_asg.updated_at = now
                assignments_updated += 1

    await session.commit()
    return {
        "users_created": users_created,
        "users_updated": users_updated,
        "assignments_created": assignments_created,
        "assignments_updated": assignments_updated,
        "assignments_source": source_label,
    }


async def run_seed(
    assignments_json_path: Path | None = None,
    *,
    app_env: str | None = None,
    overwrite_existing: bool = False,
) -> dict[str, Any]:
    """使用全局异步会话工厂执行种子初始化（非 development 环境提前拒绝）。"""
    ensure_demo_seed_allowed(app_env=app_env)
    async with AsyncSessionLocal() as session:
        return await seed_database(
            session,
            assignments_json_path=assignments_json_path,
            app_env=app_env,
            overwrite_existing=overwrite_existing,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化 EduCode 演示账号与课程种子题库")
    parser.add_argument(
        "--assignments-json",
        type=Path,
        default=None,
        help="可选的外部种子题库 JSON 文件路径",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="强制覆盖已存在同名题目的全部配置与截止时间（默认保留已有 deadline）",
    )
    args = parser.parse_args()
    try:
        summary = asyncio.run(
            run_seed(
                assignments_json_path=args.assignments_json,
                overwrite_existing=bool(args.overwrite),
            )
        )
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    print(f"Seed completed: {json.dumps(summary, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
