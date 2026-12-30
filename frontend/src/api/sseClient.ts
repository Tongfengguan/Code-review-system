import type {
  PipelineStepName,
  SSEAnnotationEvent,
  SSEDoneEvent,
  SSEErrorEvent,
  SSEGuardrailEvent,
  SSEStageProgressEvent,
  SSESummaryChunkEvent,
  SSEToolResultEvent,
  StageEvent,
  StageEventType,
  SubmissionStreamRequest,
} from "@/types/api";
import {
  ApiHttpError,
  extractFastApiError,
  getActiveAccessToken,
  notifyUnauthorized,
} from "@/api/http";

export interface StreamReviewHandlers {
  onEvent?: (event: StageEvent) => void;
  onStageProgress?: (event: SSEStageProgressEvent) => void;
  onToolResult?: (event: SSEToolResultEvent) => void;
  onGuardrail?: (event: SSEGuardrailEvent) => void;
  onAnnotation?: (event: SSEAnnotationEvent) => void;
  onSummaryChunk?: (event: SSESummaryChunkEvent) => void;
  onDone?: (event: SSEDoneEvent) => void;
  onError?: (event: SSEErrorEvent) => void;
}

const VALID_STAGE_EVENT_TYPES: ReadonlySet<StageEventType> = new Set<StageEventType>([
  "stage_progress",
  "tool_result",
  "guardrail",
  "annotation",
  "summary_chunk",
  "done",
  "error",
]);

export function isAbortError(error: unknown): boolean {
  if (error instanceof DOMException && error.name === "AbortError") {
    return true;
  }
  if (error instanceof Error && error.name === "AbortError") {
    return true;
  }
  return false;
}

interface ParsedRawSseFrame {
  id?: string;
  event?: string;
  data: string;
}

/**
 * 解析单个标准 SSE 帧块（空行分隔前的内容）
 * - 正确忽略 `: keep-alive` 等所有以 `:` 开头的心跳注释行
 * - 支持多行 `data:` 拼接
 */
export function parseSseFrameBlock(block: string): ParsedRawSseFrame | null {
  const lines = block.split("\n");
  let id: string | undefined;
  let event: string | undefined;
  const dataLines: string[] = [];

  for (const line of lines) {
    if (!line || line.startsWith(":")) {
      continue;
    }
    const colonIdx = line.indexOf(":");
    let field: string;
    let rawVal: string;
    if (colonIdx === -1) {
      field = line;
      rawVal = "";
    } else {
      field = line.slice(0, colonIdx);
      rawVal = line.slice(colonIdx + 1);
      if (rawVal.startsWith(" ")) {
        rawVal = rawVal.slice(1);
      }
    }

    if (field === "id") {
      id = rawVal;
    } else if (field === "event") {
      event = rawVal.trim();
    } else if (field === "data") {
      dataLines.push(rawVal);
    }
  }

  if (dataLines.length === 0) {
    return null;
  }

  return {
    id,
    event,
    data: dataLines.join("\n"),
  };
}

function normalizeStageEvent(rawFrame: ParsedRawSseFrame): StageEvent | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawFrame.data);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object") {
    return null;
  }
  const obj = parsed as Record<string, unknown>;

  const rawEventType =
    typeof obj["event_type"] === "string"
      ? obj["event_type"]
      : typeof rawFrame.event === "string"
        ? rawFrame.event
        : "";

  if (!VALID_STAGE_EVENT_TYPES.has(rawEventType as StageEventType)) {
    return null;
  }

  const eventType = rawEventType as StageEventType;
  const stepName = (
    typeof obj["step_name"] === "string" ? obj["step_name"] : inferStepName(eventType)
  ) as PipelineStepName;

  const hasEnvelopePayload = Object.prototype.hasOwnProperty.call(obj, "payload");
  const payload = hasEnvelopePayload ? obj["payload"] : obj;

  const normalizedBase = {
    id: typeof obj["id"] === "string" ? obj["id"] : (rawFrame.id ?? null),
    event_type: eventType,
    step_name: stepName,
    payload,
    duration_ms: typeof obj["duration_ms"] === "number" ? obj["duration_ms"] : 0,
    timestamp:
      typeof obj["timestamp"] === "string" ? obj["timestamp"] : new Date().toISOString(),
  };

  return normalizedBase as StageEvent;
}

function inferStepName(eventType: StageEventType): PipelineStepName {
  switch (eventType) {
    case "tool_result":
      return "sandbox_test";
    case "guardrail":
      return "guardrail";
    case "annotation":
    case "summary_chunk":
      return "ai_review";
    case "done":
      return "done";
    case "stage_progress":
    case "error":
      return "pre_check";
  }
}

function dispatchStageEvent(event: StageEvent, handlers: StreamReviewHandlers): void {
  handlers.onEvent?.(event);
  switch (event.event_type) {
    case "stage_progress":
      handlers.onStageProgress?.(event);
      break;
    case "tool_result":
      handlers.onToolResult?.(event);
      break;
    case "guardrail":
      handlers.onGuardrail?.(event);
      break;
    case "annotation":
      handlers.onAnnotation?.(event);
      break;
    case "summary_chunk":
      handlers.onSummaryChunk?.(event);
      break;
    case "done":
      handlers.onDone?.(event);
      break;
    case "error":
      handlers.onError?.(event);
      break;
  }
}

/**
 * 接口 10: POST /api/v1/assignments/{id}/submissions/stream
 * 原生 fetch + ReadableStream + TextDecoder("utf-8", { stream: true }) + AbortController
 */
export async function streamSubmissionReview(
  assignmentId: string,
  payload: SubmissionStreamRequest,
  handlers: StreamReviewHandlers,
  signal?: AbortSignal
): Promise<void> {
  const url = `/api/v1/assignments/${encodeURIComponent(assignmentId)}/submissions/stream`;
  const headers = new Headers({
    "Content-Type": "application/json",
    Accept: "text/event-stream",
    "Cache-Control": "no-cache",
  });

  const token = getActiveAccessToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
    signal,
  });

  if (!response.ok) {
    const rawText = await response.text();
    const { detail, code } = extractFastApiError(rawText, response.status);
    if (response.status === 401) {
      notifyUnauthorized();
    }
    throw new ApiHttpError(response.status, detail, code);
  }

  if (!response.body) {
    throw new ApiHttpError(500, "浏览器未返回可读的 SSE 响应流");
  }
  const contentType = (response.headers.get("content-type") ?? "").toLowerCase();
  if (!contentType.includes("text/event-stream")) {
    throw new ApiHttpError(
      502,
      `流式评审响应格式异常（预期 text/event-stream，实际 ${contentType || "unknown"}）`
    );
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");

  let frameBuffer = "";
  let carryTrailingCR = false;

  const appendText = (chunkText: string, isFinal: boolean): void => {
    let text = chunkText;
    if (carryTrailingCR) {
      text = `\r${text}`;
      carryTrailingCR = false;
    }
    if (!isFinal && text.endsWith("\r")) {
      carryTrailingCR = true;
      text = text.slice(0, -1);
    }
    frameBuffer += text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  };

  const drainFrames = (flushRemainder: boolean): void => {
    let boundaryIdx = frameBuffer.indexOf("\n\n");
    while (boundaryIdx !== -1) {
      const rawBlock = frameBuffer.slice(0, boundaryIdx);
      frameBuffer = frameBuffer.slice(boundaryIdx + 2);

      const parsedFrame = parseSseFrameBlock(rawBlock);
      if (parsedFrame) {
        const stageEvent = normalizeStageEvent(parsedFrame);
        if (stageEvent) {
          dispatchStageEvent(stageEvent, handlers);
        }
      }
      boundaryIdx = frameBuffer.indexOf("\n\n");
    }

    if (flushRemainder && frameBuffer.trim().length > 0) {
      const parsedFrame = parseSseFrameBlock(frameBuffer);
      frameBuffer = "";
      if (parsedFrame) {
        const stageEvent = normalizeStageEvent(parsedFrame);
        if (stageEvent) {
          dispatchStageEvent(stageEvent, handlers);
        }
      }
    }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        const tail = decoder.decode(new Uint8Array(), { stream: false });
        appendText(tail, true);
        drainFrames(true);
        break;
      }
      if (value) {
        const decodedChunk = decoder.decode(value, { stream: true });
        appendText(decodedChunk, false);
        drainFrames(false);
      }
    }
  } catch (err: unknown) {
    if (signal?.aborted || isAbortError(err)) {
      try {
        await reader.cancel();
      } catch {
        // 忽略取消时的底层流关闭异常
      }
    }
    throw err;
  } finally {
    reader.releaseLock();
  }
}
