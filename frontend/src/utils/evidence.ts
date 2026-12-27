import type {
  AnnotationCategory,
  AnnotationSeverity,
  AssignmentLanguage,
  CaseExecutionResult,
  JsonValue,
  SandboxRunResult,
  StaticAnalysisResult,
  StudentSandboxSummary,
  ToolEvidenceBundle,
} from "@/types/api";
import { HIDDEN_CASE_REDACTED } from "@/types/api";
import { formatJsonValue } from "@/utils/format";

export const ANNOTATION_SEVERITY_LABELS: Record<AnnotationSeverity, string> = {
  error: "错误",
  warning: "警告",
  info: "提示",
  hint: "启发",
};

export const ANNOTATION_CATEGORY_LABELS: Record<AnnotationCategory, string> = {
  logic: "逻辑与边界",
  runtime: "运行异常",
  style: "代码规范",
  complexity: "时空效率",
  security: "安全风险",
  rubric: "评分项扣分",
};

export function getAnnotationSeverityBadge(
  severity: AnnotationSeverity,
  hintBadgeClass: "b-blue" | "b-gray" = "b-blue"
): { label: string; cls: "b-red" | "b-amber" | "b-blue" | "b-gray" } {
  switch (severity) {
    case "error":
      return { label: "错误", cls: "b-red" };
    case "warning":
      return { label: "警告", cls: "b-amber" };
    case "info":
      return { label: "提示", cls: "b-blue" };
    case "hint":
      return { label: "启发", cls: hintBadgeClass };
  }
}

export function isStaticAnalysisResult(val: unknown): val is StaticAnalysisResult {
  if (!val || typeof val !== "object") return false;
  const obj = val as Record<string, unknown>;
  return typeof obj.syntax_valid === "boolean" && Array.isArray(obj.issues);
}

export function isStudentSandboxSummary(val: unknown): val is StudentSandboxSummary {
  if (!val || typeof val !== "object") return false;
  const obj = val as Record<string, unknown>;
  return typeof obj.hidden_test_status === "string" && Array.isArray(obj.public_case_results);
}

export function extractSandboxRunResult(
  toolEvidence: ToolEvidenceBundle | Record<string, unknown> | null | undefined
): SandboxRunResult | null {
  if (!toolEvidence || typeof toolEvidence !== "object") return null;
  const tests = (toolEvidence as Record<string, unknown>).tests;
  if (!tests || typeof tests !== "object") return null;
  const candidate = tests as Record<string, unknown>;
  if (Array.isArray(candidate.case_results)) {
    return candidate as unknown as SandboxRunResult;
  }
  return null;
}

export function formatTeacherCaseActual(
  c: CaseExecutionResult,
  fallbackToError = false
): string {
  if (!c.is_public) {
    return c.passed ? "通过（隐藏实际输出已脱敏）" : "[HIDDEN_CASE_REDACTED]";
  }
  if (c.actual === HIDDEN_CASE_REDACTED) return "[HIDDEN_CASE_REDACTED]";
  if (c.actual === null || c.actual === undefined) {
    if (fallbackToError && c.error) return c.error;
    return "（无输出 / 运行异常）";
  }
  return formatJsonValue(c.actual);
}

export function serializeCaseValueForLanguage(
  val: JsonValue,
  language: AssignmentLanguage
): string {
  if (language === "c" || language === "cpp") {
    return typeof val === "string" ? val : JSON.stringify(val);
  }
  return JSON.stringify(val);
}
