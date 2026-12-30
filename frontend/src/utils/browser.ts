import { ElMessage } from "element-plus";
import { ApiHttpError } from "@/api/http";

export function getApiErrorMessage(err: unknown, fallback: string): string {
  return err instanceof ApiHttpError ? err.detail : fallback;
}

export async function copyTextToClipboard(
  text: string,
  successMessage = "已复制到剪贴板"
): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success(successMessage);
    return true;
  } catch {
    ElMessage.warning("复制失败，请手动全选复制");
    return false;
  }
}

export function escapeCsvCell(val: string | number | null | undefined): string {
  const raw = val === null || val === undefined ? "" : String(val);
  // 防御 Excel CSV 公式注入（含前导空白+公式符，同时保留纯数值负数如 -5）
  const isPureNegativeNumber = /^-\d+(?:\.\d+)?$/.test(raw.trim());
  const safe =
    !isPureNegativeNumber && /^[\t\r\n ]*[=+\-@]/.test(raw) ? `'${raw}` : raw;
  if (
    safe.includes(",") ||
    safe.includes('"') ||
    safe.includes("\n") ||
    safe.includes("\r")
  ) {
    return `"${safe.replace(/"/g, '""')}"`;
  }
  return safe;
}

export function sanitizeDownloadFilename(filename: string): string {
  const cleaned = filename
    .replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "_")
    .replace(/_+/g, "_")
    .replace(/^[._ ]+|[._ ]+$/g, "");
  return cleaned || "educode_export.csv";
}

export function downloadBlobFile(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = sanitizeDownloadFilename(filename);
  link.click();
  window.setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 1000);
}

export function downloadCsvFile(csvContentWithBom: string, filename: string): void {
  const blob = new Blob([csvContentWithBom], { type: "text/csv;charset=utf-8;" });
  downloadBlobFile(blob, filename);
}
