"""Step 3 上下文防溢出支撑模块：固定长度首尾截断器与带行号源码格式化。

模块边界红线：严禁导入 fastapi、sqlalchemy 或 app 下任何模块。
"""

from __future__ import annotations

from review_engine.redaction import normalize_newlines


def truncate_head_tail(text: str, head: int = 600, tail: int = 450) -> str:
    """对超长报错堆栈或标准输出执行确定性固定长度首尾截断。

    规则：
    1. 先统一将 Windows ``\\r\\n`` 归一化为 ``\\n``；
    2. ``head < 0`` 或 ``tail < 0`` 时抛出 ``ValueError``；
    3. 归一化后长度 ``<= head + tail`` 时原样返回；
    4. 超过 ``head + tail`` 时保留头部 ``head`` 字符与尾部 ``tail`` 字符，
       中间拼接 ``\\n... [已截断 {dropped} 字符，仅保留首尾关键信息] ...\\n``。
    """
    if head < 0 or tail < 0:
        raise ValueError(f"head ({head}) 与 tail ({tail}) 长度均不得小于 0")

    if not text:
        return ""

    normalized = normalize_newlines(text)
    limit = head + tail
    total_len = len(normalized)
    if total_len <= limit:
        return normalized

    dropped = total_len - limit
    head_part = normalized[:head] if head > 0 else ""
    tail_part = normalized[total_len - tail :] if tail > 0 else ""
    marker = f"\n... [已截断 {dropped} 字符，仅保留首尾关键信息] ...\n"
    return f"{head_part}{marker}{tail_part}"


def format_numbered_source(source_code: str) -> str:
    """按 ``L001: ...`` 格式为学生源码添加 1-based 行号，统一使用 ``\\n`` 换行。"""
    normalized = normalize_newlines(source_code)
    lines = normalized.split("\n")
    width = max(3, len(str(len(lines))))
    return "\n".join(f"L{idx:0{width}d}: {line}" for idx, line in enumerate(lines, start=1))
