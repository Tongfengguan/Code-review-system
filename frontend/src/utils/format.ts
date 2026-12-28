import type { AppIconName } from "@/components/AppIcon.vue";
import type {
  AssignmentLanguage,
  EntrySignatureSpec,
  JsonValue,
  SetSubmissionStatus,
  StudentAssignmentViewStatus,
  SubmissionStatus,
} from "@/types/api";
import { HIDDEN_CASE_REDACTED } from "@/types/api";

export interface StatusBadgeMeta {
  label: string;
  icon: AppIconName;
  badgeClass: "b-green" | "b-red" | "b-amber" | "b-blue" | "b-gray";
  actionText: string;
}

export function formatLanguageLabel(language: AssignmentLanguage): string {
  switch (language) {
    case "python":
      return "Python 3";
    case "c":
      return "C 11";
    case "cpp":
      return "C++ 17";
  }
}

export function defaultFilenameForLanguage(language: AssignmentLanguage): string {
  switch (language) {
    case "python":
      return "solution.py";
    case "c":
      return "main.c";
    case "cpp":
      return "main.cpp";
  }
}

export function isEntrySignatureSpec(
  sig: EntrySignatureSpec | Record<string, never> | null | undefined
): sig is EntrySignatureSpec {
  return Boolean(sig && typeof (sig as EntrySignatureSpec).name === "string" && (sig as EntrySignatureSpec).name.length > 0);
}

export function formatEntryModeHint(
  language: AssignmentLanguage,
  sig: EntrySignatureSpec | Record<string, never> | null | undefined
): string {
  if (language === "python") {
    if (isEntrySignatureSpec(sig)) {
      const argHint =
        sig.required_args === sig.total_args
          ? `${sig.total_args} 个参数`
          : `${sig.required_args}~${sig.total_args} 个参数`;
      return `函数模式 · def ${sig.name}(...) [${argHint}]`;
    }
    return "函数模式 · Python 3";
  }
  return language === "c"
    ? "int main(void) 标准输入输出 (stdin/stdout)"
    : "int main() 标准输入输出 (stdin/stdout)";
}

export function getStudentStatusBadge(
  status: StudentAssignmentViewStatus | SubmissionStatus
): StatusBadgeMeta {
  switch (status) {
    case "unsubmitted":
      return { label: "未提交", icon: "circle", badgeClass: "b-gray", actionText: "去作答" };
    case "ai_reviewing":
      return { label: "AI 评审中", icon: "ellipsis", badgeClass: "b-blue", actionText: "查看进度" };
    case "ai_rejected":
      return { label: "AI 需修改", icon: "alert-circle", badgeClass: "b-red", actionText: "继续修改" };
    case "ai_passed":
      return { label: "AI 已达标", icon: "check", badgeClass: "b-green", actionText: "优化刷分" };
    case "pending_teacher":
      return { label: "待教师终审", icon: "clock", badgeClass: "b-blue", actionText: "查看提交" };
    case "returned":
      return { label: "教师退回", icon: "undo", badgeClass: "b-amber", actionText: "修改重交" };
    case "correct":
      return { label: "已通过", icon: "check", badgeClass: "b-green", actionText: "查看记录" };
    case "superseded":
      return { label: "已被新版覆盖", icon: "diff", badgeClass: "b-gray", actionText: "查看快照" };
    case "failed":
      return { label: "评审异常", icon: "x", badgeClass: "b-red", actionText: "重新提交" };
  }
}

export function getSetStatusBadge(status: SetSubmissionStatus): StatusBadgeMeta {
  switch (status) {
    case "in_progress":
      return { label: "作答中", icon: "circle", badgeClass: "b-gray", actionText: "继续作答" };
    case "pending_teacher":
      return { label: "待教师终审", icon: "clock", badgeClass: "b-blue", actionText: "查看提交" };
    case "returned":
      return { label: "教师退回", icon: "undo", badgeClass: "b-amber", actionText: "修改重交" };
    case "correct":
      return { label: "已通过", icon: "check", badgeClass: "b-green", actionText: "查看成绩" };
  }
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd} ${hh}:${mi}`;
}

export function formatShortDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `${mm}-${dd} ${hh}:${mi}`;
}

export function isPastDeadline(deadlineIso: string | null | undefined): boolean {
  if (!deadlineIso) return false;
  const ts = new Date(deadlineIso).getTime();
  if (Number.isNaN(ts)) return false;
  return Date.now() > ts;
}

export function getDeadlineCountdown(deadlineIso: string | null | undefined): {
  text: string;
  urgent: boolean;
  expired: boolean;
} {
  if (!deadlineIso) {
    return { text: "长期有效", urgent: false, expired: false };
  }
  const ts = new Date(deadlineIso).getTime();
  if (Number.isNaN(ts)) {
    return { text: "", urgent: false, expired: false };
  }
  const diffMs = ts - Date.now();
  if (diffMs <= 0) {
    return { text: "已截止", urgent: true, expired: true };
  }
  const hours = Math.floor(diffMs / (1000 * 60 * 60));
  if (hours < 24) {
    return { text: `剩 ${Math.max(1, hours)} 小时`, urgent: true, expired: false };
  }
  const days = Math.ceil(hours / 24);
  return { text: `剩 ${days} 天`, urgent: days <= 3, expired: false };
}

export function formatJsonValue(val: JsonValue | undefined): string {
  if (val === undefined) return "—";
  if (val === HIDDEN_CASE_REDACTED) return "[HIDDEN_CASE_REDACTED]（隐藏用例已脱敏）";
  if (typeof val === "string") return val;
  if (val === null) return "null";
  try {
    return JSON.stringify(val);
  } catch {
    return String(val);
  }
}

/**
 * 教师录入测试用例输入/期望值解析器：
 * - C / C++ 模式默认按原始标准输入输出字符串保存（若教师显式填 JSON 对象/数组以外的文本不会被误转数字）；
 * - Python 函数模式优先解析合法 JSON（如 `[1, 2, 3]`、`{"a": 1}`、`42`、`true`、`null`），无法解析时回退为字符串。
 */
export function parseCaseInputForLanguage(raw: string, language: AssignmentLanguage): JsonValue {
  if (language === "c" || language === "cpp") {
    return raw.replace(/\r\n/g, "\n");
  }
  const trimmed = raw.trim();
  if (!trimmed) return "";
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (isJsonValue(parsed)) {
      return parsed;
    }
  } catch {
    // 非 JSON 字面量按普通字符串回退
  }
  return raw;
}

export function isJsonValue(value: unknown): value is JsonValue {
  if (
    value === null ||
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return true;
  }
  if (Array.isArray(value)) {
    return value.every(isJsonValue);
  }
  if (typeof value === "object") {
    return Object.values(value as Record<string, unknown>).every(isJsonValue);
  }
  return false;
}

export function formatPercent(rate: number | null | undefined, digits = 1): string {
  if (rate === null || rate === undefined || Number.isNaN(rate)) return "0%";
  const normalized = rate <= 1 && rate >= 0 ? rate * 100 : rate;
  return `${normalized.toFixed(digits)}%`;
}
