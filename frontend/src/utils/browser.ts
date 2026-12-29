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

export function downloadBlobFile(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export function downloadCsvFile(csvContentWithBom: string, filename: string): void {
  const blob = new Blob([csvContentWithBom], { type: "text/csv;charset=utf-8;" });
  downloadBlobFile(blob, filename);
}
