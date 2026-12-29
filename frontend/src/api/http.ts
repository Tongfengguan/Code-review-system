/**
 * 基于原生 fetch 的强类型 HTTP 请求封装
 * - 自动注入 Authorization: Bearer <token>
 * - 统一解析 FastAPI {"detail": ...} 结构化错误
 * - 遇到 401（非登录接口）自动清理会话并回跳 /login
 */

export const AUTH_TOKEN_STORAGE_KEY = "educode_access_token";
export const AUTH_USER_STORAGE_KEY = "educode_user_profile";

export class ApiHttpError extends Error {
  public readonly status: number;
  public readonly detail: string;
  public readonly code?: string;

  constructor(status: number, detail: string, code?: string) {
    super(detail);
    this.name = "ApiHttpError";
    this.status = status;
    this.detail = detail;
    this.code = code;
  }
}

type TokenGetter = () => string | null;
type UnauthorizedHandler = () => void;

let registeredTokenGetter: TokenGetter | null = null;
let registeredUnauthorizedHandler: UnauthorizedHandler | null = null;

export function registerHttpAuthHooks(hooks: {
  getToken: TokenGetter;
  onUnauthorized: UnauthorizedHandler;
}): void {
  registeredTokenGetter = hooks.getToken;
  registeredUnauthorizedHandler = hooks.onUnauthorized;
}

export function getActiveAccessToken(): string | null {
  if (registeredTokenGetter) {
    const token = registeredTokenGetter();
    if (token) return token;
  }
  if (typeof window !== "undefined") {
    return (
      window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY) ??
      window.sessionStorage.getItem(AUTH_TOKEN_STORAGE_KEY)
    );
  }
  return null;
}

export function notifyUnauthorized(): void {
  if (registeredUnauthorizedHandler) {
    registeredUnauthorizedHandler();
  }
}

export function extractFastApiError(rawText: string, status: number): { detail: string; code?: string } {
  const trimmed = rawText.trim();
  if (!trimmed) {
    return { detail: defaultStatusMessage(status) };
  }
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (parsed && typeof parsed === "object") {
      const record = parsed as Record<string, unknown>;
      const rawDetail = record["detail"];
      const topCode = typeof record["code"] === "string" ? record["code"] : undefined;

      if (typeof rawDetail === "string" && rawDetail.trim()) {
        return { detail: rawDetail, code: topCode };
      }
      if (Array.isArray(rawDetail)) {
        const parts = rawDetail
          .map((item) => {
            if (item && typeof item === "object") {
              const obj = item as Record<string, unknown>;
              const msg = typeof obj["msg"] === "string" ? obj["msg"] : "";
              const loc = Array.isArray(obj["loc"]) ? obj["loc"].join(".") : "";
              return loc ? `${loc}: ${msg}` : msg;
            }
            return String(item);
          })
          .filter(Boolean);
        if (parts.length > 0) {
          return { detail: parts.join("；"), code: topCode };
        }
      }
      if (rawDetail && typeof rawDetail === "object") {
        const detailObj = rawDetail as Record<string, unknown>;
        const msg =
          typeof detailObj["message"] === "string"
            ? detailObj["message"]
            : typeof detailObj["detail"] === "string"
              ? detailObj["detail"]
              : "";
        const code = typeof detailObj["code"] === "string" ? detailObj["code"] : topCode;
        if (msg) {
          return { detail: msg, code };
        }
      }
      if (typeof record["message"] === "string" && record["message"].trim()) {
        return { detail: record["message"], code: topCode };
      }
    }
  } catch {
    // 非 JSON 文本直接返回截断摘要
  }
  return {
    detail: trimmed.length > 240 ? `${trimmed.slice(0, 240)}...` : trimmed,
  };
}

function defaultStatusMessage(status: number): string {
  switch (status) {
    case 400:
      return "请求参数不合法或已超过截止时间（HTTP 400）";
    case 401:
      return "登录状态已失效，请重新登录（HTTP 401）";
    case 403:
      return "当前账号无权执行该操作（HTTP 403）";
    case 404:
      return "请求的资源不存在（HTTP 404）";
    case 409:
      return "资源状态冲突，请刷新后重试（HTTP 409）";
    case 422:
      return "提交的数据未通过格式校验（HTTP 422）";
    case 429:
      return "当前评审并发排队已满，请稍后再试（HTTP 429）";
    default:
      return `服务器响应异常（HTTP ${status}）`;
  }
}

export type QueryParams = Record<string, string | number | boolean | null | undefined>;

function buildUrl(path: string, query?: QueryParams): string {
  if (!query) return path;
  const searchParams = new URLSearchParams();
  for (const [key, val] of Object.entries(query)) {
    if (val !== undefined && val !== null && val !== "") {
      searchParams.set(key, String(val));
    }
  }
  const qs = searchParams.toString();
  if (!qs) return path;
  return path.includes("?") ? `${path}&${qs}` : `${path}?${qs}`;
}

interface RequestOptions {
  method: "GET" | "POST" | "PUT" | "DELETE";
  path: string;
  query?: QueryParams;
  body?: unknown;
  formData?: FormData;
  signal?: AbortSignal;
}

async function requestJson<TResponse>(options: RequestOptions): Promise<TResponse> {
  const url = buildUrl(options.path, options.query);
  const headers = new Headers({ Accept: "application/json" });

  const token = getActiveAccessToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  let bodyInit: BodyInit | undefined;
  if (options.formData !== undefined) {
    bodyInit = options.formData;
  } else if (options.body !== undefined) {
    headers.set("Content-Type", "application/json");
    bodyInit = JSON.stringify(options.body);
  }

  const response = await fetch(url, {
    method: options.method,
    headers,
    body: bodyInit,
    signal: options.signal,
  });

  if (!response.ok) {
    const rawText = await response.text();
    const { detail, code } = extractFastApiError(rawText, response.status);
    if (response.status === 401 && !options.path.endsWith("/auth/login")) {
      notifyUnauthorized();
    }
    throw new ApiHttpError(response.status, detail, code);
  }

  if (response.status === 204) {
    // 消费空响应体以确保底层连接正常收尾，避免浏览器在快速切页时记录 ERR_ABORTED
    await response.text().catch(() => undefined);
    return undefined as TResponse;
  }

  return (await response.json()) as TResponse;
}

export function httpGet<TResponse>(
  path: string,
  query?: QueryParams,
  signal?: AbortSignal
): Promise<TResponse> {
  return requestJson<TResponse>({ method: "GET", path, query, signal });
}

export function httpPost<TResponse, TBody = unknown>(
  path: string,
  body?: TBody,
  signal?: AbortSignal
): Promise<TResponse> {
  return requestJson<TResponse>({ method: "POST", path, body, signal });
}

export function httpPut<TResponse, TBody = unknown>(
  path: string,
  body?: TBody,
  signal?: AbortSignal
): Promise<TResponse> {
  return requestJson<TResponse>({ method: "PUT", path, body, signal });
}

export function httpDelete<TResponse = void>(
  path: string,
  signal?: AbortSignal
): Promise<TResponse> {
  return requestJson<TResponse>({ method: "DELETE", path, signal });
}

export function httpPostFormData<TResponse>(
  path: string,
  formData: FormData,
  signal?: AbortSignal
): Promise<TResponse> {
  return requestJson<TResponse>({ method: "POST", path, formData, signal });
}

export async function httpGetBlob(
  path: string,
  query?: QueryParams,
  signal?: AbortSignal
): Promise<Blob> {
  const url = buildUrl(path, query);
  const headers = new Headers();
  const token = getActiveAccessToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(url, {
    method: "GET",
    headers,
    signal,
  });

  if (!response.ok) {
    const rawText = await response.text();
    const { detail, code } = extractFastApiError(rawText, response.status);
    if (response.status === 401 && !path.endsWith("/auth/login")) {
      notifyUnauthorized();
    }
    throw new ApiHttpError(response.status, detail, code);
  }

  return response.blob();
}
