"""测试样例 .zip 压缩包安全解析服务（支持 1.in / 1.out 成对导入为隐藏样例）。"""

from __future__ import annotations

import io
import json
import re
import zipfile
import zlib
from pathlib import PurePosixPath
from typing import Any

from fastapi import HTTPException, status

from app.schemas.assignments import MAX_TEST_CASE_COUNT, ZipTestCaseParseResponse
from app.schemas.enums import AssignmentLanguage
from review_engine.schemas import SandboxTestCaseSpec

MAX_ZIP_BYTES = 5 * 1024 * 1024  # 5 MB 压缩包上传上限
MAX_SINGLE_FILE_BYTES = 1 * 1024 * 1024  # 1 MB 单文件真实解压上限
MAX_TOTAL_UNCOMPRESSED_BYTES = 10 * 1024 * 1024  # 10 MB 全包累计真实解压上限
MAX_CASE_COUNT = MAX_TEST_CASE_COUNT
MAX_ARCHIVE_ENTRIES = 500

_NATURAL_SPLIT_RE = re.compile(r"(\d+)")
_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")

__all__ = [
    "MAX_ARCHIVE_ENTRIES",
    "MAX_CASE_COUNT",
    "MAX_SINGLE_FILE_BYTES",
    "MAX_TOTAL_UNCOMPRESSED_BYTES",
    "MAX_ZIP_BYTES",
    "ZipTestCaseParseResponse",
    "build_testcases_template_zip",
    "parse_testcase_zip",
    "parse_testcases_zip",
]

# 默认测试样例模板（6 组 1.in / 1.out ~ 6.in / 6.out）
_TEMPLATE_CASE_PAIRS_CLIKE: tuple[tuple[str, str], ...] = (
    ("1 1\n", "2\n"),
    ("1 2\n", "3\n"),
    ("2 2\n", "4\n"),
    ("2 5\n", "7\n"),
    ("8 8\n", "16\n"),
    ("99 1\n", "100\n"),
)

_TEMPLATE_CASE_PAIRS_PYTHON: tuple[tuple[str, str], ...] = (
    ("[1, 1]\n", "2\n"),
    ("[1, 2]\n", "3\n"),
    ("[2, 2]\n", "4\n"),
    ("[2, 5]\n", "7\n"),
    ("[8, 8]\n", "16\n"),
    ("[99, 1]\n", "100\n"),
)


def build_testcases_template_zip(language: AssignmentLanguage) -> bytes:
    """生成可直接通过一键导入解析的标准测试样例 .zip 模板（1.in/1.out ~ 6.in/6.out）。"""
    pairs = (
        _TEMPLATE_CASE_PAIRS_PYTHON
        if language == AssignmentLanguage.PYTHON
        else _TEMPLATE_CASE_PAIRS_CLIKE
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (in_text, out_text) in enumerate(pairs, start=1):
            zf.writestr(f"{idx}.in", in_text.encode("utf-8"))
            zf.writestr(f"{idx}.out", out_text.encode("utf-8"))
    return buf.getvalue()


def _natural_sort_key(text: str) -> list[int | str]:
    parts = _NATURAL_SPLIT_RE.split(text.lower())
    return [int(p) if p.isdigit() else p for p in parts]


def _normalize_lf(raw_bytes: bytes) -> str:
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _sanitize_case_id(stem: str, used_ids: set[str]) -> str:
    clean = _SAFE_ID_RE.sub("_", stem.strip()).strip("_")
    base = f"hidden_{clean}" if clean else "hidden_case"
    base = base[:56]
    candidate = base
    idx = 2
    while candidate in used_ids:
        candidate = f"{base}_{idx}"[:64]
        idx += 1
    used_ids.add(candidate)
    return candidate


def _reject_non_standard_json_constant(token: str) -> Any:
    raise ValueError(f"不支持非标准 JSON 常量: {token}")


def _decode_python_value(raw_text: str, filename: str, warnings: list[str]) -> Any:
    stripped = raw_text.strip()
    if not stripped:
        return ""
    try:
        return json.loads(stripped, parse_constant=_reject_non_standard_json_constant)
    except (json.JSONDecodeError, ValueError, RecursionError):
        warnings.append(
            f"Python 模式下 {filename} 非标准 JSON，已按纯字符串导入（如需函数参数字典请检查）"
        )
        return raw_text


def parse_testcases_zip(
    zip_bytes: bytes,
    language: AssignmentLanguage,
    existing_case_ids: set[str] | None = None,
) -> ZipTestCaseParseResponse:
    """解析 .zip 中的成对 .in / .out(.ans) 样例，全部作为隐藏用例（is_public=False）返回。"""
    if not zip_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="上传的压缩包为空",
        )
    if len(zip_bytes) > MAX_ZIP_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"压缩包体积超过限制（最大 {MAX_ZIP_BYTES // (1024 * 1024)} MB）",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="无法解析文件，请确认上传的是有效的 .zip 压缩包",
        ) from exc

    inputs: dict[str, tuple[str, bytes]] = {}
    outputs: dict[str, tuple[str, bytes]] = {}
    warnings: list[str] = []
    skipped_files: list[str] = []
    total_uncompressed = 0

    with zf:
        entries = zf.infolist()
        if len(entries) > MAX_ARCHIVE_ENTRIES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"压缩包内文件条目数量超过安全上限（最多 {MAX_ARCHIVE_ENTRIES} 项）",
            )

        for info in entries:
            if info.is_dir():
                continue

            raw_name = info.filename.replace("\\", "/")
            path_obj = PurePosixPath(raw_name)

            # 严防路径穿越与绝对路径（必须在隐藏文件过滤之前校验）
            if path_obj.is_absolute() or ".." in path_obj.parts:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"压缩包内存在非法路径条目: {info.filename}",
                )

            # 过滤系统元信息目录与隐藏文件
            if any(part == "__MACOSX" or part.startswith(".") for part in path_obj.parts):
                continue

            # 不盲信可伪造的 info.file_size Header：按流式有界读取校验所有非隐藏条目的真实解压字节数
            try:
                with zf.open(info, "r") as fp:
                    data = fp.read(MAX_SINGLE_FILE_BYTES + 1)
            except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError, OSError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"解压文件 {path_obj.name} 失败，压缩包可能损坏或加密",
                ) from exc

            if len(data) > MAX_SINGLE_FILE_BYTES or info.file_size > MAX_SINGLE_FILE_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"文件 {path_obj.name} 解压大小超过限制"
                        f"（单文件最大 {MAX_SINGLE_FILE_BYTES // 1024} KB）"
                    ),
                )

            total_uncompressed += len(data)
            if total_uncompressed > MAX_TOTAL_UNCOMPRESSED_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "压缩包累计真实解压总大小超过限制"
                        f"（最大 {MAX_TOTAL_UNCOMPRESSED_BYTES // (1024 * 1024)} MB）"
                    ),
                )

            suffix = path_obj.suffix.lower()
            if suffix not in {".in", ".out", ".ans"}:
                skipped_files.append(raw_name)
                continue

            pair_key = str(path_obj.with_suffix(""))
            if suffix == ".in":
                if pair_key in inputs:
                    warnings.append(f"存在重复输入文件 {raw_name}，已覆盖前项")
                inputs[pair_key] = (raw_name, data)
            else:
                if pair_key in outputs and outputs[pair_key][0].lower().endswith(".out"):
                    warnings.append(f"已存在 {outputs[pair_key][0]}，跳过 {raw_name}")
                else:
                    outputs[pair_key] = (raw_name, data)

    matched_keys = sorted(set(inputs.keys()) & set(outputs.keys()), key=_natural_sort_key)
    unmatched_in = sorted(set(inputs.keys()) - set(outputs.keys()), key=_natural_sort_key)
    unmatched_out = sorted(set(outputs.keys()) - set(inputs.keys()), key=_natural_sort_key)

    for k in unmatched_in:
        warnings.append(f"缺少对应的输出文件（.out/.ans），已忽略: {inputs[k][0]}")
    for k in unmatched_out:
        warnings.append(f"缺少对应的输入文件（.in），已忽略: {outputs[k][0]}")

    if not matched_keys:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="压缩包中未找到成对的 .in 与 .out（或 .ans）测试样例文件",
        )

    if len(matched_keys) > MAX_CASE_COUNT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"单次导入测试样例组数超过上限（最多 {MAX_CASE_COUNT} 组）",
        )

    used_ids = set(existing_case_ids or set())
    parsed_cases: list[SandboxTestCaseSpec] = []

    for key in matched_keys:
        in_name, in_bytes = inputs[key]
        out_name, out_bytes = outputs[key]
        in_text = _normalize_lf(in_bytes)
        out_text = _normalize_lf(out_bytes)

        stem = PurePosixPath(key).name
        case_id = _sanitize_case_id(stem, used_ids)

        if language == AssignmentLanguage.PYTHON:
            parsed_in: Any = _decode_python_value(in_text, in_name, warnings)
            parsed_out: Any = _decode_python_value(out_text, out_name, warnings)
        else:
            parsed_in = in_text
            parsed_out = out_text

        in_base = PurePosixPath(in_name).name
        out_base = PurePosixPath(out_name).name
        parsed_cases.append(
            SandboxTestCaseSpec(
                case_id=case_id,
                name=f"隐藏样例 {stem}",
                is_public=False,
                input=parsed_in,
                expected=parsed_out,
                description=f"由压缩包导入 ({in_base} / {out_base})",
            )
        )

    return ZipTestCaseParseResponse(
        parsed_cases=parsed_cases,
        warnings=warnings,
        skipped_files=skipped_files,
    )


# 兼容单数命名引用
parse_testcase_zip = parse_testcases_zip
