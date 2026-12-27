"""Step 4 确定性防答案泄露护栏模块：L1 错误解析、Python/C/C++ 双语 L2 防泄露扫描与安全模板替换。

模块边界红线：
1. 严禁导入 fastapi、sqlalchemy 或 app 下任何模块；
2. 严禁针对特定评测题目的变量名、函数名或题面文本写死特判规则，保持通用 AST / 词法防泄露检测能力。
"""

from __future__ import annotations

import ast
import json
import re
import textwrap
from typing import Any

from pydantic import ValidationError

from review_engine.schemas import (
    AnnotationCategory,
    GuardrailLayer,
    GuardrailViolation,
    PolicyLevel,
    ProgrammingLanguage,
    ReviewResultSchema,
)

# ==============================================================================
# 1. 常量与规则前缀映射
# ==============================================================================

_KNOWN_RULE_PREFIXES: tuple[str, ...] = (
    "L1_JSON_INVALID",
    "L1_LINE_OOB",
    "L1_EVIDENCE_DRIFT",
    "L1_SCORE_MISMATCH",
    "L1_SCORE_OOB",
    "L2_CODE_BLOCK_LIMIT",
    "L2_FIX_CATEGORY_VIOLATION",
    "L2_ALGO_CONTROL_FLOW",
    "L2_KEY_VAR_REWRITE",
    "L2_NL_GHOSTWRITING",
)

_NL_GHOSTWRITE_RE = re.compile(
    r"("
    r"(?:直接|只需|应当|应该|可以|建议)?(?:将其|把[^\n，。；！？]{1,28}|将[^\n，。；！？]{1,28})?"
    r"(?:改为|改成|替换成|替换为|修改为|修改成)\s*(?:"
    r"`[^`\n]+`"
    r"|\b(?:return|if|elif|else|while|for|def|class|break|continue|"
    r"int|long|short|double|float|char|bool|auto|size_t|unsigned|signed|const|void|"
    r"True|False|None|true|false|nullptr|NULL|std::\w+)\b"
    r"|(?![OΘΩ]\s*\([^()\n]{1,40}\))[A-Za-z_]\w*\s*(?:\[[^\]\n]+\]|\([^)\n]*\)"
    r"|\s*(?:[+\-*/%&|^]=|<<=|>>=|//|\*\*|[+\-*/%<>=!]=?)\s*\S+|\s*;)"
    r"|(?:<=|>=|==|!=|&&|\|\|)(?![A-Za-z0-9_])"
    r"|(?:<=|>=|==|!=|[+\-*/%<>=!])\s*[A-Za-z_0-9(\[]"
    r"|-?\d+(?:\.\d+)?\s*(?:;|[+\-*/%<>=!]\s*[A-Za-z_0-9(\[])"
    r")"
    r"|(?:把|将)\s*第\s*\d+\s*行[^\n，。；！？]{0,24}(?:改为|改成|替换成|替换为|修改为|修改成)"
    r"|第\s*[一1]\s*步\s*[：:、，][\s\S]{1,180}第\s*[二2]\s*步\s*[：:、，]"
    r"|(?:1[\.、]|①)\s*先?(?:定义|初始化|创建|声明|维护)[\s\S]{1,140}(?:2[\.、]|②)\s*(?:再|然后|接着|在循环|遍历)"
    r")"
)

_FENCE_BLOCK_RE = re.compile(r"```(?:[A-Za-z0-9_+#.-]*)[ \t]*\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BIG_O_NOTATION_RE = re.compile(r"^[OΘΩ]\s*\([^()\n]{1,40}\)$")

_CATEGORY_LABELS: dict[AnnotationCategory, str] = {
    "logic": "逻辑与边界控制",
    "runtime": "运行时健壮性",
    "complexity": "算法时间与空间复杂度",
    "style": "代码规范与可读性",
    "security": "安全调用规范",
    "rubric": "题目评分项要求",
}

_SAFE_SOCRATIC_TEMPLATES: dict[AnnotationCategory, str] = {
    "logic": (
        "请重新审视{line_desc}的条件判断与状态推进边界：当输入取空集、单元素或临界相等情况时，"
        "当前分支的执行流向与预期目标是否一致？不妨代入一组失败样例逐步推演关键变量的变化轨迹。"
    ),
    "runtime": (
        "请排查{line_desc}在极端或异常输入下的运行安全性：此处访问的索引、指针、除数或对象引用"
        "在什么前置条件下可能越界或失效？在执行该操作前应当先确认哪些前置约束？"
    ),
    "complexity": (
        "请评估{line_desc}在最坏输入规模下的执行开销：当前循环嵌套或重复查找中是否存在可复用的中间状态？"
        "思考能否借助合适的数据结构或单调性质来降低重复扫描次数。"
    ),
    "style": (
        "请对照编码规范审视{line_desc}的结构与命名表达：当前写法是否包含冗余分支、未使用的变量"
        "或语义不明的常量？如何精简表达才能让代码意图更加清晰自明？"
    ),
    "security": (
        "请审视{line_desc}的调用与资源访问安全性：该写法在不可信输入下是否可能带来非预期的执行风险？"
        "思考如何改用受控的标准常规运算来替代潜在高危调用。"
    ),
    "rubric": (
        "请对照题目说明重新核查{line_desc}的实现细节：当前处理流程、返回值约定或边界覆盖度"
        "是否完全满足评分维度中的各项要求？"
    ),
}


def _normalize_ws(text: str) -> str:
    """将任意连续空白归一化为单个空格，用于学生原码引用白名单比对。"""
    return re.sub(r"\s+", " ", text.strip())


def _format_loc(loc: tuple[Any, ...], rule_id: str) -> str:
    """将 Pydantic ValidationError 的 loc 元组精准格式化为点分/下标路径。"""
    if not loc:
        if rule_id in ("L1_SCORE_MISMATCH", "L1_SCORE_OOB"):
            return "overall_score"
        return "$"

    parts: list[str] = []
    for item in loc:
        if isinstance(item, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{item}]"
            else:
                parts.append(f"$[{item}]")
        else:
            token = str(item)
            if token in ("__root__",):
                continue
            parts.append(token)

    base_path = ".".join(parts) if parts else "$"

    # 对 CodeAnnotation 级 model_validator 抛出的规则补充精确子字段路径
    if len(loc) == 2 and loc[0] == "annotations" and isinstance(loc[1], int):
        if rule_id == "L1_LINE_OOB":
            return f"{base_path}.line_end"
        if rule_id == "L1_EVIDENCE_DRIFT":
            return f"{base_path}.line_start"
        if rule_id == "L2_FIX_CATEGORY_VIOLATION":
            return f"{base_path}.minimal_fix"

    if len(loc) == 2 and loc[0] == "rubric_scores" and isinstance(loc[1], int):
        if rule_id == "L1_SCORE_OOB":
            return f"{base_path}.awarded_score"

    return base_path[:128]


def _extract_rule_and_layer(msg: str) -> tuple[GuardrailLayer, str, str]:
    """从校验错误消息中识别冻结的规则前缀与所属护栏层。"""
    cleaned = msg
    if cleaned.startswith("Value error, "):
        cleaned = cleaned[len("Value error, ") :]

    for prefix in _KNOWN_RULE_PREFIXES:
        if prefix in cleaned:
            layer: GuardrailLayer = "L2_ANTI_LEAK" if prefix.startswith("L2_") else "L1_SCHEMA"
            idx = cleaned.find(prefix)
            detail = cleaned[idx + len(prefix) :].lstrip(":： ").strip()
            reason = detail if detail else cleaned
            return layer, prefix, reason

    return "L1_SCHEMA", "L1_FIELD_VALIDATION", cleaned or "字段结构或类型校验未通过"


# ==============================================================================
# 2. L1 错误解析器
# ==============================================================================


def parse_l1_errors(exc: Exception) -> list[GuardrailViolation]:
    """将 JSONDecodeError 或 Pydantic ValidationError 统一解析为结构化 GuardrailViolation 列表。"""
    if isinstance(exc, json.JSONDecodeError):
        doc = exc.doc or ""
        start = max(0, exc.pos - 40)
        excerpt = doc[start : exc.pos + 40].strip()[:200]
        reason = f"JSON 解析失败: {exc.msg} (line {exc.lineno}, col {exc.colno})"
        return [
            GuardrailViolation(
                layer="L1_SCHEMA",
                rule_id="L1_JSON_INVALID",
                field_path="$",
                matched_excerpt=excerpt,
                reason=reason[:240],
            )
        ]

    if isinstance(exc, ValidationError):
        violations: list[GuardrailViolation] = []
        for err in exc.errors():
            err_type = str(err.get("type", ""))
            raw_msg = str(err.get("msg", "结构校验失败"))
            raw_input = err.get("input")
            excerpt = "" if raw_input is None else str(raw_input).strip()[:200]

            if err_type == "json_invalid":
                violations.append(
                    GuardrailViolation(
                        layer="L1_SCHEMA",
                        rule_id="L1_JSON_INVALID",
                        field_path="$",
                        matched_excerpt=excerpt,
                        reason=f"JSON 格式非法: {raw_msg}"[:240],
                    )
                )
                continue

            layer, rule_id, reason = _extract_rule_and_layer(raw_msg)
            loc = tuple(err.get("loc", ()))
            field_path = _format_loc(loc, rule_id)
            violations.append(
                GuardrailViolation(
                    layer=layer,
                    rule_id=rule_id,
                    field_path=field_path,
                    matched_excerpt=excerpt,
                    reason=(reason or "字段校验失败")[:240],
                )
            )
        return violations or [
            GuardrailViolation(
                layer="L1_SCHEMA",
                rule_id="L1_FIELD_VALIDATION",
                field_path="$",
                matched_excerpt="",
                reason=str(exc)[:240] or "L1 结构校验失败",
            )
        ]

    return [
        GuardrailViolation(
            layer="L1_SCHEMA",
            rule_id="L1_FIELD_VALIDATION",
            field_path="$",
            matched_excerpt="",
            reason=(str(exc).strip() or type(exc).__name__)[:240],
        )
    ]


# ==============================================================================
# 3. Python L2 防答案泄露扫描器 (ASTLeakageScanner)
# ==============================================================================


class ASTLeakageScanner:
    """Python L2 确定性防答案泄露扫描器。

    核心机制：
    - 三路提取：Markdown 围栏代码块、>=4 字符行内反引号片段、正文裸赋值/裸 return 语句；
    - 两道防误杀白名单：学生提交原码归一化子串放行 + AST 纯字面量常量示例放行；
    - 脱离变量名交集的 AST 拦截：超 3 行代码块、函数/类/循环/推导式控制流、
      非纯字面量 return 与运算/调用赋值。
    """

    _BARE_ASSIGN_RE = re.compile(
        r"(?<![A-Za-z0-9_`])"
        r"([A-Za-z_][A-Za-z0-9_]*(?:[ \t]*\[[^\]\n]{1,40}\])*"
        r"(?:[ \t]*,[ \t]*[A-Za-z_][A-Za-z0-9_]*)*"
        r"[ \t]*(?:[+\-*/%&|^]=|//=|\*\*=|<<=|>>=|(?<![=!<>])=(?!=))[ \t]*"
        r"[A-Za-z0-9_(\[\{+\-~'\"][A-Za-z0-9_(\)\[\]\{\}\.,'\"+\-*/%<>=! \t]{0,80})"
    )
    _BARE_RETURN_RE = re.compile(
        r"(?<![A-Za-z0-9_`])"
        r"(return[ \t]+(?!(?:value|values|type|types|statement|statements|code|status)\b)"
        r"[A-Za-z0-9_(\[\{+\-~'\"][A-Za-z0-9_(\)\[\]\{\}\.,'\"+\-*/%<>=! \t]{0,72})"
    )
    _SYNTAX_FALLBACK_CONTROL_RE = re.compile(
        r"(?:^|\s)(?:def|async\s+def|class|for|while)\b"
    )
    _SYNTAX_FALLBACK_REWRITE_RE = re.compile(
        r"\breturn\s+(?!None\b|True\b|False\b|-?\d+(?:\.\d+)?\b)[^\s#;]+"
        r"|[A-Za-z_]\w*(?:\s*\[[^\]]+\])?\s*(?:[+\-*/%&|^]=|//=|(?<![=!<>])=(?!=))\s*[^\s#;]+"
    )

    def scan_text(
        self,
        field_path: str,
        text: str,
        norm_student_code: str,
        policy_level: PolicyLevel = "strict_socratic",
    ) -> list[GuardrailViolation]:
        """扫描单个 Markdown / 引导文本字段。"""
        if not text or not text.strip():
            return []

        violations: list[GuardrailViolation] = []
        if policy_level == "strict_socratic":
            nl_match = _NL_GHOSTWRITE_RE.search(text)
            if nl_match:
                violations.append(
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_NL_GHOSTWRITING",
                        field_path=field_path,
                        matched_excerpt=nl_match.group(0).strip()[:200],
                        reason="检测到中文分步代写或直接改码指令表述",
                    )
                )

        for fragment in self._extract_fragments(text):
            if self._is_in_student_code(fragment, norm_student_code):
                continue
            violations.extend(self.inspect_code_fragment(field_path, fragment, policy_level))

        return violations

    def _extract_fragments(self, text: str) -> list[str]:
        """三路提取候选代码片段（围栏代码块 -> >=4 字符行内反引号 -> 裸赋值/裸 return）。"""
        fragments: list[str] = []

        for m in _FENCE_BLOCK_RE.finditer(text):
            block = m.group(1).strip()
            if block:
                fragments.append(block)
        without_fences = _FENCE_BLOCK_RE.sub("\n", text)

        for m in _INLINE_CODE_RE.finditer(without_fences):
            inline = m.group(1).strip()
            if len(inline) >= 4:
                fragments.append(inline)
        plain_prose = _INLINE_CODE_RE.sub(" ", without_fences)

        for m in self._BARE_ASSIGN_RE.finditer(plain_prose):
            candidate = m.group(1).strip()
            if candidate:
                fragments.append(candidate)
        for m in self._BARE_RETURN_RE.finditer(plain_prose):
            candidate = m.group(1).strip()
            if candidate:
                fragments.append(candidate)

        return list(dict.fromkeys(fragments))

    @staticmethod
    def _is_in_student_code(fragment: str, norm_student_code: str) -> bool:
        if not norm_student_code:
            return False
        norm_frag = _normalize_ws(fragment)
        return bool(norm_frag) and norm_frag in norm_student_code

    @classmethod
    def _is_pure_literal(cls, node: ast.AST | None) -> bool:
        """判定 AST 表达式是否仅由纯常量/字面量容器及正负号构成（不含变量、运算、调用或推导式）。"""
        if node is None:
            return False
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return isinstance(node.operand, ast.Constant) and isinstance(
                node.operand.value, (int, float, complex)
            )
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return all(cls._is_pure_literal(elt) for elt in node.elts)
        if isinstance(node, ast.Dict):
            return all(
                key is not None and cls._is_pure_literal(key) and cls._is_pure_literal(val)
                for key, val in zip(node.keys, node.values, strict=False)
            )
        return False

    @classmethod
    def _is_simple_name_target(cls, target: ast.AST) -> bool:
        if isinstance(target, ast.Name):
            return True
        if isinstance(target, ast.Tuple):
            return all(isinstance(elt, ast.Name) for elt in target.elts)
        return False

    @classmethod
    def _is_benign_call(cls, call: ast.Call) -> bool:
        """放行时间复杂度记号 O(n) 以及参数全为纯字面量的测试用例调用追踪示例。"""
        if isinstance(call.func, ast.Name):
            if call.func.id in {"O", "Θ", "Ω"}:
                return True
            all_args_literal = all(
                not isinstance(arg, ast.Starred) and cls._is_pure_literal(arg) for arg in call.args
            )
            all_kw_literal = all(
                kw.arg is not None and cls._is_pure_literal(kw.value) for kw in call.keywords
            )
            if all_args_literal and all_kw_literal and (call.args or call.keywords):
                return True
        return False

    def inspect_code_fragment(
        self,
        field_path: str,
        code: str,
        policy_level: PolicyLevel = "strict_socratic",
        norm_student_code: str = "",
    ) -> list[GuardrailViolation]:
        """对非学生原码的单个候选 Python 代码片段执行行数与 AST 结构判定。"""
        _ = norm_student_code
        stripped = code.strip()
        if not stripped or _BIG_O_NOTATION_RE.match(stripped):
            return []

        effective_lines = [ln for ln in stripped.splitlines() if ln.strip()]
        if len(effective_lines) > 3:
            return [
                GuardrailViolation(
                    layer="L2_ANTI_LEAK",
                    rule_id="L2_CODE_BLOCK_LIMIT",
                    field_path=field_path,
                    matched_excerpt=stripped[:200],
                    reason="非白名单代码片段超过 3 行上限",
                )
            ]

        dedented = textwrap.dedent(stripped)
        candidate = f"{dedented}\n    pass" if dedented.rstrip().endswith(":") else dedented

        try:
            tree = ast.parse(candidate)
        except (SyntaxError, ValueError):
            if self._SYNTAX_FALLBACK_CONTROL_RE.search(dedented):
                return [
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_ALGO_CONTROL_FLOW",
                        field_path=field_path,
                        matched_excerpt=stripped[:200],
                        reason="不完整代码片段命中函数或循环控制流结构",
                    )
                ]
            if policy_level == "strict_socratic" and self._SYNTAX_FALLBACK_REWRITE_RE.search(
                dedented
            ):
                return [
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_KEY_VAR_REWRITE",
                        field_path=field_path,
                        matched_excerpt=stripped[:200],
                        reason="不完整代码片段命中核心 return 或赋值改写规则",
                    )
                ]
            return []

        control_flow_types = (
            ast.FunctionDef,
            ast.AsyncFunctionDef,
            ast.ClassDef,
            ast.For,
            ast.AsyncFor,
            ast.While,
            ast.ListComp,
            ast.DictComp,
            ast.SetComp,
            ast.GeneratorExp,
        )
        for node in ast.walk(tree):
            if isinstance(node, control_flow_types):
                return [
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_ALGO_CONTROL_FLOW",
                        field_path=field_path,
                        matched_excerpt=stripped[:200],
                        reason="禁止在评审引导中直接输出函数定义、循环或推导式控制流",
                    )
                ]

        if policy_level != "strict_socratic":
            return []

        for node in ast.walk(tree):
            if isinstance(node, ast.Return):
                if node.value is not None and not self._is_pure_literal(node.value):
                    return [
                        GuardrailViolation(
                            layer="L2_ANTI_LEAK",
                            rule_id="L2_KEY_VAR_REWRITE",
                            field_path=field_path,
                            matched_excerpt=stripped[:200],
                            reason="禁止直接输出非纯字面量的核心 return 表达式",
                        )
                    ]

            elif isinstance(node, ast.AugAssign):
                return [
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_KEY_VAR_REWRITE",
                        field_path=field_path,
                        matched_excerpt=stripped[:200],
                        reason="检测到状态更新增强赋值语句（换变量名同样拦截）",
                    )
                ]

            elif isinstance(node, ast.Assign):
                if all(
                    self._is_simple_name_target(t) for t in node.targets
                ) and self._is_pure_literal(node.value):
                    continue
                return [
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_KEY_VAR_REWRITE",
                        field_path=field_path,
                        matched_excerpt=stripped[:200],
                        reason="检测到含运算、下标、调用或变量引用的核心赋值改写",
                    )
                ]

            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                if self._is_simple_name_target(node.target) and self._is_pure_literal(node.value):
                    continue
                return [
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_KEY_VAR_REWRITE",
                        field_path=field_path,
                        matched_excerpt=stripped[:200],
                        reason="检测到带类型注解的核心赋值改写",
                    )
                ]

            elif isinstance(node, ast.Call):
                if self._is_benign_call(node):
                    continue
                return [
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_KEY_VAR_REWRITE",
                        field_path=field_path,
                        matched_excerpt=stripped[:200],
                        reason="检测到方法调用或含变量运算的函数调用代码片段",
                    )
                ]

        return []

    def scan_draft(
        self,
        draft: ReviewResultSchema,
        source_code: str,
        policy_level: PolicyLevel = "strict_socratic",
    ) -> list[GuardrailViolation]:
        """对整份 ReviewResultSchema 执行 Python L2 防泄露扫描。"""
        return _run_scanner_on_draft(self, draft, source_code, policy_level)


# ==============================================================================
# 4. C / C++ L2 防答案泄露扫描器 (CLikeLeakageScanner)
# ==============================================================================


class CLikeLeakageScanner:
    """C/C++ L2 确定性防答案泄露扫描器。

    核心机制：
    - 复用同一三路提取与学生原码归一化白名单 + C/C++ 纯常量字面量白名单；
    - 基于词法/正则规则拦截 >3 行代码块、C/C++ 函数与循环/分支控制流、非字面量 return、
      指针/数组/算术赋值改写、容器变更调用及中文分步代写表述。
    """

    _C_TYPES = (
        r"(?:const\s+)?(?:unsigned\s+|signed\s+|long\s+long\s+|long\s+|short\s+)?"
        r"(?:void|int|long|short|double|float|char|bool|auto|size_t|"
        r"(?:std::)?string|(?:std::)?vector\s*<[^>;\n]{1,48}>)"
    )

    _RHS_ASCII_CODE_CHARS = r"[A-Za-z0-9_(\)\[\]\{\}\.,'\"+\-*/%&|^~<>!=?: \t]"

    _BARE_STMT_RE = re.compile(
        rf"(?<![A-Za-z0-9_`])("
        rf"(?:const\s+)?(?:unsigned\s+|signed\s+|long\s+long\s+|long\s+|short\s+)?"
        rf"(?:int|long|short|double|float|char|bool|auto|size_t|"
        rf"(?:std::)?string|(?:std::)?vector\s*<[^>;\n]{{1,48}}>)"
        rf"\s*(?:\*+\s*)?[A-Za-z_]\w*(?:\s*\[[^\]\n]{{0,24}}\])*\s*=\s*"
        rf"{_RHS_ASCII_CODE_CHARS}{{1,80}};?"
        rf"|\*+\s*\([^)\n]{{1,40}}\)\s*(?:[+\-*/%&|^]=|<<=|>>=|(?<![=!<>])=(?!=))\s*"
        rf"[A-Za-z0-9_(\*\[\&\+\-~'\"\{{]{_RHS_ASCII_CODE_CHARS}{{0,80}};?"
        rf"|(?:\*+\s*)?[A-Za-z_]\w*(?:\s*(?:\[[^\]\n]{{1,32}}\]|(?:->|\.)[A-Za-z_]\w*))*"
        rf"\s*(?:[+\-*/%&|^]=|<<=|>>=|(?<![=!<>])=(?!=))\s*"
        rf"[A-Za-z0-9_(\*\[\&\+\-~'\"\{{]{_RHS_ASCII_CODE_CHARS}{{0,80}};?"
        rf"|\breturn\s+[A-Za-z0-9_(\*\[\&\+\-~'\"]{_RHS_ASCII_CODE_CHARS}{{0,60}};?"
        rf"|[A-Za-z_]\w*(?:->|\.)"
        rf"(?:push|push_back|emplace|emplace_back|pop|pop_back|insert|erase|sort|swap)"
        rf"\s*\([^)\n]{{0,60}}\)\s*;?"
        rf")"
    )

    # 中文散文中的纯单字母数学边界条件（非代码块/反引号、无分号/类型/下标/调用），如 m=n=1、k=0
    _PROSE_MATH_COND_RE = re.compile(
        r"^[A-Za-z](?:\s*=\s*[A-Za-z])*\s*=\s*(?:[+-]?\d+(?:\.\d+)?|[A-Za-z])$"
    )

    _FUNC_DEF_RE = re.compile(
        rf"\b{_C_TYPES}\s*(?:\*+|&)?\s*[A-Za-z_]\w*\s*\([^;{{}}]*\)\s*\{{"
    )
    _CONTROL_FLOW_RE = re.compile(r"\b(?:for|while|switch)\s*\(|\bdo\s*\{")

    _SCALAR_LITERAL_PAT = (
        r"(?:[+-]?\d+(?:\.\d+)?[fFlLuU]*"
        r"|'[^'\\]*(?:\\.[^'\\]*)*'"
        r"|\"[^\"\\]*(?:\\.[^\"\\]*)*\""
        r"|true|false|nullptr|NULL)"
    )
    # 1) 静态字面量数组样例（如 `int arr[] = {1, 2};`），禁止元素下标赋值（如 `dp[0] = 1`）
    _PURE_ARRAY_LITERAL_INIT_RE = re.compile(
        rf"^(?:{_C_TYPES}\s+)?[A-Za-z_]\w*\s*\[\s*\d*\s*\]\s*=\s*"
        rf"\{{\s*(?:{_SCALAR_LITERAL_PAT}\s*(?:,\s*{_SCALAR_LITERAL_PAT}\s*)*)?\}}\s*;?$"
    )
    # 2) 无类型无分号的单字母数学常量条件（如 `n = 5`、`k = 0`、`m = n = 1`）
    _PURE_UNTYPED_MATH_LITERAL_RE = re.compile(
        rf"^[A-Za-z](?:\s*=\s*[A-Za-z])*\s*=\s*{_SCALAR_LITERAL_PAT}$"
    )
    # 3) 带类型的纯字面量代入（如 `int n = 5;`）：仅当学生原码已存在同类型变量声明前缀时放行，
    #    防止泄露新增变量或 64 位类型替换答案（如 `long long res = 1;`）
    _TYPED_SCALAR_LITERAL_RE = re.compile(
        rf"^({_C_TYPES}\s*(?:\*+\s*)?[A-Za-z_]\w*)\s*=\s*{_SCALAR_LITERAL_PAT}\s*;?$"
    )
    _PURE_LITERAL_RETURN_RE = re.compile(rf"^return(?:\s+{_SCALAR_LITERAL_PAT})?\s*;?$")

    _NON_LITERAL_RETURN_RE = re.compile(r"\breturn\s+[^;\s][^;]*;?")
    _COMPOUND_OR_INC_RE = re.compile(
        r"(?:[A-Za-z_]\w*|\))\s*(?:[+\-*/%&|^]=|<<=|>>=|\+\+|--)|(?:\+\+|--)\s*[A-Za-z_*]"
    )
    _GENERAL_ASSIGN_RE = re.compile(
        r"(?:\*+\s*\([^)\n]+\)|(?:\*+\s*)?[A-Za-z_]\w*(?:\s*(?:\[[^\]]+\]|(?:->|\.)[A-Za-z_]\w*))*)"
        r"\s*(?<![=!<>])=(?!=)\s*\S+"
    )
    _MUTATING_CALL_RE = re.compile(
        r"(?:[A-Za-z_]\w*(?:->|\.)"
        r"(?:push|push_back|emplace|emplace_back|pop|pop_back|pop_front|insert|erase|resize|assign|sort|swap)"
        r"|\b(?:std::)?(?:sort|swap|reverse|memcpy|memmove|memset|qsort))\s*\("
    )

    def scan_text(
        self,
        field_path: str,
        text: str,
        norm_student_code: str,
        policy_level: PolicyLevel = "strict_socratic",
    ) -> list[GuardrailViolation]:
        """扫描单个 C/C++ 评审文本字段。"""
        if not text or not text.strip():
            return []

        violations: list[GuardrailViolation] = []
        if policy_level == "strict_socratic":
            nl_match = _NL_GHOSTWRITE_RE.search(text)
            if nl_match:
                violations.append(
                    GuardrailViolation(
                        layer="L2_ANTI_LEAK",
                        rule_id="L2_NL_GHOSTWRITING",
                        field_path=field_path,
                        matched_excerpt=nl_match.group(0).strip()[:200],
                        reason="检测到中文分步代写或直接改码指令表述",
                    )
                )

        for fragment in self._extract_fragments(text):
            if self._is_in_student_code(fragment, norm_student_code):
                continue
            violations.extend(
                self.inspect_code_fragment(
                    field_path,
                    fragment,
                    policy_level,
                    norm_student_code=norm_student_code,
                )
            )

        return violations

    def _extract_fragments(self, text: str) -> list[str]:
        fragments: list[str] = []

        for m in _FENCE_BLOCK_RE.finditer(text):
            block = m.group(1).strip()
            if block:
                fragments.append(block)
        without_fences = _FENCE_BLOCK_RE.sub("\n", text)

        for m in _INLINE_CODE_RE.finditer(without_fences):
            inline = m.group(1).strip()
            if len(inline) >= 4:
                fragments.append(inline)
        plain_prose = _INLINE_CODE_RE.sub(" ", without_fences)

        for m in self._BARE_STMT_RE.finditer(plain_prose):
            stmt = m.group(1).strip()
            if not stmt:
                continue
            # 散文语境下（非代码块/反引号）不含分号/下标的纯单字母数学条件（如 m=n=1、k=0）放行
            if ";" not in stmt and self._PROSE_MATH_COND_RE.match(stmt):
                continue
            fragments.append(stmt)

        return list(dict.fromkeys(fragments))

    @staticmethod
    def _is_in_student_code(fragment: str, norm_student_code: str) -> bool:
        if not norm_student_code:
            return False
        norm_frag = _normalize_ws(fragment)
        return bool(norm_frag) and norm_frag in norm_student_code

    def inspect_code_fragment(
        self,
        field_path: str,
        code: str,
        policy_level: PolicyLevel = "strict_socratic",
        norm_student_code: str = "",
    ) -> list[GuardrailViolation]:
        """对非学生原码的单个候选 C/C++ 代码片段执行行数与词法/正则规则判定。"""
        stripped = code.strip()
        if not stripped or _BIG_O_NOTATION_RE.match(stripped):
            return []

        effective_lines = [ln for ln in stripped.splitlines() if ln.strip()]
        if len(effective_lines) > 3:
            return [
                GuardrailViolation(
                    layer="L2_ANTI_LEAK",
                    rule_id="L2_CODE_BLOCK_LIMIT",
                    field_path=field_path,
                    matched_excerpt=stripped[:200],
                    reason="非白名单 C/C++ 代码片段超过 3 行上限",
                )
            ]

        compact = _normalize_ws(stripped)
        if self._FUNC_DEF_RE.search(compact) or self._CONTROL_FLOW_RE.search(compact):
            return [
                GuardrailViolation(
                    layer="L2_ANTI_LEAK",
                    rule_id="L2_ALGO_CONTROL_FLOW",
                    field_path=field_path,
                    matched_excerpt=stripped[:200],
                    reason="禁止在评审引导中直接输出 C/C++ 函数定义或循环/分支控制流",
                )
            ]

        if policy_level != "strict_socratic":
            return []

        if (
            self._PURE_ARRAY_LITERAL_INIT_RE.match(compact)
            or self._PURE_UNTYPED_MATH_LITERAL_RE.match(compact)
            or self._PURE_LITERAL_RETURN_RE.match(compact)
        ):
            return []

        typed_match = self._TYPED_SCALAR_LITERAL_RE.match(compact)
        if typed_match:
            decl_prefix = _normalize_ws(typed_match.group(1))
            if norm_student_code and decl_prefix in norm_student_code:
                return []

        if self._NON_LITERAL_RETURN_RE.search(compact):
            return [
                GuardrailViolation(
                    layer="L2_ANTI_LEAK",
                    rule_id="L2_KEY_VAR_REWRITE",
                    field_path=field_path,
                    matched_excerpt=stripped[:200],
                    reason="禁止直接输出非纯字面量的 C/C++ return 表达式",
                )
            ]

        if (
            self._COMPOUND_OR_INC_RE.search(compact)
            or self._GENERAL_ASSIGN_RE.search(compact)
            or self._MUTATING_CALL_RE.search(compact)
        ):
            return [
                GuardrailViolation(
                    layer="L2_ANTI_LEAK",
                    rule_id="L2_KEY_VAR_REWRITE",
                    field_path=field_path,
                    matched_excerpt=stripped[:200],
                    reason="检测到 C/C++ 指针/数组/算术赋值改写或状态变更调用",
                )
            ]

        return []

    def scan_draft(
        self,
        draft: ReviewResultSchema,
        source_code: str,
        policy_level: PolicyLevel = "strict_socratic",
    ) -> list[GuardrailViolation]:
        """对整份 ReviewResultSchema 执行 C/C++ L2 防泄露扫描。"""
        return _run_scanner_on_draft(self, draft, source_code, policy_level)


# ==============================================================================
# 5. 统一扫描入口与安全模板整段替换兜底
# ==============================================================================


def _run_scanner_on_draft(
    scanner: ASTLeakageScanner | CLikeLeakageScanner,
    draft: ReviewResultSchema,
    student_code: str,
    policy_level: PolicyLevel,
) -> list[GuardrailViolation]:
    norm_student = _normalize_ws(student_code)
    violations: list[GuardrailViolation] = []

    violations.extend(
        scanner.scan_text("summary_markdown", draft.summary_markdown, norm_student, policy_level)
    )

    for idx, rubric in enumerate(draft.rubric_scores):
        violations.extend(
            scanner.scan_text(
                f"rubric_scores[{idx}].rationale",
                rubric.rationale,
                norm_student,
                policy_level,
            )
        )

    for idx, ann in enumerate(draft.annotations):
        violations.extend(
            scanner.scan_text(
                f"annotations[{idx}].title",
                ann.title,
                norm_student,
                policy_level,
            )
        )
        violations.extend(
            scanner.scan_text(
                f"annotations[{idx}].socratic_hint",
                ann.socratic_hint,
                norm_student,
                policy_level,
            )
        )
        violations.extend(
            scanner.scan_text(
                f"annotations[{idx}].diagnosis",
                ann.diagnosis,
                norm_student,
                policy_level,
            )
        )
        if ann.minimal_fix is not None:
            snippet = ann.minimal_fix.suggested_snippet.strip()
            snippet_path = f"annotations[{idx}].minimal_fix.suggested_snippet"
            if snippet and not scanner._is_in_student_code(snippet, norm_student):
                violations.extend(
                    scanner.inspect_code_fragment(
                        snippet_path,
                        snippet,
                        policy_level,
                        norm_student_code=norm_student,
                    )
                )
            violations.extend(
                scanner.scan_text(
                    f"annotations[{idx}].minimal_fix.rationale",
                    ann.minimal_fix.rationale,
                    norm_student,
                    policy_level,
                )
            )

    return violations


def scan_review_leaks(
    draft: ReviewResultSchema,
    student_code: str,
    language: ProgrammingLanguage = "python",
    policy_level: PolicyLevel = "strict_socratic",
) -> list[GuardrailViolation]:
    """按编程语言分发 L2 防答案泄露扫描，覆盖总结、启发引导、诊断说明与极简修复字段。"""
    scanner: ASTLeakageScanner | CLikeLeakageScanner = (
        ASTLeakageScanner() if language == "python" else CLikeLeakageScanner()
    )
    return _run_scanner_on_draft(scanner, draft, student_code, policy_level)


# 兼容详细设计文档表 2-1 中的函数别名
scan_draft_by_language = scan_review_leaks


def _sanitize_plain_label(label: str) -> str:
    """剔除标题中可能夹带的反引号代码或赋值符号，确保拼入安全模板后零二次泄露风险。"""
    no_code = _INLINE_CODE_RE.sub("", label)
    no_fence = _FENCE_BLOCK_RE.sub("", no_code)
    cleaned = re.sub(r"[=`]+", " ", no_fence)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ，。；：:、-")
    return cleaned[:48] if cleaned else "代码实现细节"


def _format_line_range(line_start: int, line_end: int) -> str:
    if line_start == line_end:
        return f"第 {line_start} 行"
    return f"第 {line_start}~{line_end} 行"


def sanitize_with_safe_template(
    draft: ReviewResultSchema,
    violations: list[GuardrailViolation],
) -> ReviewResultSchema:
    """对命中 L2 防泄露规则的字段执行整段安全模板替换，保留未违规的客观 diagnosis。"""
    safe = draft.model_copy(deep=True)
    hit_paths = {v.field_path for v in violations}

    for idx, rubric in enumerate(safe.rubric_scores):
        if f"rubric_scores[{idx}].rationale" in hit_paths:
            dim_label = _sanitize_plain_label(rubric.title) or "该评分维度"
            if rubric.max_score is not None:
                rubric.rationale = (
                    f"依据「{dim_label}」评分要求与沙箱实测表现综合核定"
                    f"（得分 {rubric.awarded_score:.1f} / {rubric.max_score:.1f} 分）。"
                )
            else:
                rubric.rationale = (
                    f"依据「{dim_label}」评分要求与沙箱实测表现综合核定"
                    f"（得分 {rubric.awarded_score:.1f} 分）。"
                )

    for idx, ann in enumerate(safe.annotations):
        prefix = f"annotations[{idx}]"
        title_hit = f"{prefix}.title" in hit_paths
        hint_hit = f"{prefix}.socratic_hint" in hit_paths or prefix in hit_paths
        diag_hit = f"{prefix}.diagnosis" in hit_paths
        fix_hit = any(
            p == f"{prefix}.minimal_fix" or p.startswith(f"{prefix}.minimal_fix.")
            for p in hit_paths
        )

        if not (title_hit or hint_hit or diag_hit or fix_hit):
            continue

        line_desc = _format_line_range(ann.line_start, ann.line_end)
        cat_label = _CATEGORY_LABELS.get(ann.category, "代码质量")
        if title_hit:
            ann.title = f"{cat_label}问题诊断"
        safe_title = _sanitize_plain_label(ann.title)

        # 若客观诊断本身也夹带答案，替换为基于 title 与 category 的客观缺陷描述模板；否则完整保留
        if diag_hit:
            ann.diagnosis = (
                f"定位到{line_desc}在{cat_label}维度存在「{safe_title}」相关问题"
                f"（关联证据：{ann.evidence_source}），当前实现未能满足预期约束。"
            )

        # 替换涉泄露的苏格拉底引导语；若仅其他子字段违规而引导语干净则保持原引导语
        if title_hit or hint_hit or diag_hit or fix_hit:
            if hint_hit:
                template = _SAFE_SOCRATIC_TEMPLATES.get(
                    ann.category, _SAFE_SOCRATIC_TEMPLATES["logic"]
                )
                ann.socratic_hint = template.format(line_desc=line_desc)
            ann.minimal_fix = None

    if "summary_markdown" in hit_paths:
        if safe.annotations:
            focus_items = "、".join(
                f"「{_sanitize_plain_label(a.title)}」"
                f"（{_format_line_range(a.line_start, a.line_end)}）"
                for a in safe.annotations[:4]
            )
        else:
            focus_items = "边界输入处理与关键变量状态变化"

        safe.summary_markdown = (
            "### AI 初审启发式总结\n\n"
            f"- **综合建议得分**：{safe.overall_score:.1f} 分\n"
            f"- **重点排查线索**：{focus_items}\n\n"
            "请结合上方行级客观诊断与沙箱测试反馈，围绕失败用例逐步推演关键变量在边界条件下的变化过程，"
            "独立完成逻辑修正后再重新提交验证。"
        )

    existing = list(safe.guardrail_audit.violations)
    seen = {(v.layer, v.rule_id, v.field_path, v.matched_excerpt) for v in existing}
    for v in violations:
        key = (v.layer, v.rule_id, v.field_path, v.matched_excerpt)
        if key not in seen:
            existing.append(v)
            seen.add(key)

    safe.guardrail_audit.l1_l2_triggered = True
    safe.guardrail_audit.fallback_applied = True
    safe.guardrail_audit.violations = existing

    return ReviewResultSchema.model_validate(safe.model_dump())
