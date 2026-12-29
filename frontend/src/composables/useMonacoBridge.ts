import { nextTick, onBeforeUnmount, ref, watch, type Ref } from "vue";
import { MonacoAnnotationBridge } from "@/components/editor/MonacoAnnotationBridge";
import type { AssignmentLanguage, CodeAnnotation } from "@/types/api";

const PREF_THEME_KEY = "educode_monaco_editor_theme";
const PREF_FONT_SIZE_KEY = "educode_monaco_editor_font_size";

function readSavedTheme(fallback: "vs-dark" | "vs"): "vs-dark" | "vs" {
  if (typeof window === "undefined") return fallback;
  const saved = window.localStorage.getItem(PREF_THEME_KEY);
  return saved === "vs" || saved === "vs-dark" ? saved : fallback;
}

function readSavedFontSize(fallback: number, min: number, max: number): number {
  if (typeof window === "undefined") return fallback;
  const raw = Number(window.localStorage.getItem(PREF_FONT_SIZE_KEY));
  if (Number.isFinite(raw) && raw >= min && raw <= max) return raw;
  return fallback;
}

export interface UseMonacoBridgeOptions {
  readOnly?: boolean;
  initialTheme?: "vs-dark" | "vs";
  initialFontSize?: number;
  minFontSize?: number;
  maxFontSize?: number;
  persistPreferences?: boolean;
  onChange?: (value: string) => void;
  onCtrlEnter?: () => void;
}

export function useMonacoBridge(
  hostRef: Ref<HTMLElement | null>,
  options: UseMonacoBridgeOptions = {}
) {
  const minFont = options.minFontSize ?? 12;
  const maxFont = options.maxFontSize ?? 18;
  const persist = options.persistPreferences ?? true;

  const editorTheme = ref<"vs-dark" | "vs">(
    persist ? readSavedTheme(options.initialTheme ?? "vs-dark") : (options.initialTheme ?? "vs-dark")
  );
  const editorFontSize = ref<number>(
    persist
      ? readSavedFontSize(options.initialFontSize ?? 13.5, minFont, maxFont)
      : (options.initialFontSize ?? 13.5)
  );

  let bridge: MonacoAnnotationBridge | null = null;
  let mountedHost: HTMLElement | null = null;
  let mountSeq = 0;
  let unmounted = false;

  async function mountOrLoad(
    code: string,
    language: AssignmentLanguage,
    annotations?: CodeAnnotation[],
    readOnlyOverride?: boolean
  ): Promise<MonacoAnnotationBridge | null> {
    const seq = ++mountSeq;
    await nextTick();
    const host = hostRef.value;
    if (!host || !host.isConnected || unmounted || seq !== mountSeq) return null;

    // 宿主 DOM 被 v-if 销毁重建或已脱离文档树时，必须销毁旧实例并在新 DOM 上重建
    if (bridge && (mountedHost !== host || !mountedHost?.isConnected)) {
      bridge.dispose();
      bridge = null;
      mountedHost = null;
    }

    if (!bridge) {
      const created = await MonacoAnnotationBridge.create(host, {
        initialCode: code,
        language,
        readOnly: readOnlyOverride ?? options.readOnly ?? false,
        theme: editorTheme.value,
        fontSize: editorFontSize.value,
        onChange: options.onChange,
        onCtrlEnter: options.onCtrlEnter,
      });
      if (
        unmounted ||
        seq !== mountSeq ||
        bridge ||
        hostRef.value !== host ||
        !host.isConnected
      ) {
        created.dispose();
        if (
          unmounted ||
          seq !== mountSeq ||
          hostRef.value !== host ||
          !host.isConnected
        ) {
          return null;
        }
      } else {
        bridge = created;
        mountedHost = host;
      }
    }

    const activeBridge = bridge;
    if (!activeBridge) return null;

    if (readOnlyOverride !== undefined) {
      activeBridge.setReadOnly(readOnlyOverride);
    }
    activeBridge.loadSource(code, language);

    if (annotations) {
      activeBridge.syncAnnotations(annotations);
    }

    if (typeof window !== "undefined") {
      window.requestAnimationFrame(() => {
        if (bridge === activeBridge && mountedHost?.isConnected) {
          activeBridge.layout();
        }
      });
    }
    return activeBridge;
  }

  function toggleTheme(): "vs-dark" | "vs" {
    editorTheme.value = editorTheme.value === "vs-dark" ? "vs" : "vs-dark";
    bridge?.setTheme(editorTheme.value);
    if (persist && typeof window !== "undefined") {
      window.localStorage.setItem(PREF_THEME_KEY, editorTheme.value);
    }
    return editorTheme.value;
  }

  function adjustFontSize(delta: number): number {
    const next = Math.min(maxFont, Math.max(minFont, editorFontSize.value + delta));
    editorFontSize.value = next;
    bridge?.setFontSize(next);
    if (persist && typeof window !== "undefined") {
      window.localStorage.setItem(PREF_FONT_SIZE_KEY, String(next));
    }
    return next;
  }

  function setTheme(theme: "vs-dark" | "vs"): void {
    editorTheme.value = theme;
    bridge?.setTheme(theme);
    if (persist && typeof window !== "undefined") {
      window.localStorage.setItem(PREF_THEME_KEY, theme);
    }
  }

  function setFontSize(size: number): void {
    editorFontSize.value = size;
    bridge?.setFontSize(size);
    if (persist && typeof window !== "undefined") {
      window.localStorage.setItem(PREF_FONT_SIZE_KEY, String(size));
    }
  }

  function setValue(code: string, silent = true): void {
    bridge?.setValue(code, silent);
  }

  function getValue(): string | null {
    return bridge ? bridge.getValue() : null;
  }

  function loadSource(code: string, language: AssignmentLanguage): void {
    bridge?.loadSource(code, language);
  }

  function setReadOnly(readOnly: boolean): void {
    bridge?.setReadOnly(readOnly);
  }

  function syncAnnotations(annotations: CodeAnnotation[]): void {
    bridge?.syncAnnotations(annotations);
  }

  function clearAnnotations(): void {
    bridge?.clearAnnotations();
  }

  function revealLine(lineNo: number): void {
    bridge?.revealLine(lineNo);
  }

  function layout(): void {
    bridge?.layout();
  }

  function dispose(): void {
    mountSeq += 1;
    bridge?.dispose();
    bridge = null;
    mountedHost = null;
  }

  watch(hostRef, (nextHost) => {
    if (!nextHost) {
      dispose();
    }
  });

  onBeforeUnmount(() => {
    unmounted = true;
    dispose();
  });

  return {
    editorTheme,
    editorFontSize,
    getBridge: () => bridge,
    mountOrLoad,
    toggleTheme,
    adjustFontSize,
    setTheme,
    setFontSize,
    setValue,
    getValue,
    loadSource,
    setReadOnly,
    syncAnnotations,
    clearAnnotations,
    revealLine,
    layout,
    dispose,
  };
}
