import type * as MonacoApi from "monaco-editor/esm/vs/editor/editor.api";
import type {
  AnnotationCategory,
  AnnotationSeverity,
  AssignmentLanguage,
  CodeAnnotation,
} from "@/types/api";
import {
  createIsolatedModelUri,
  loadMonaco,
  type MonacoNamespace,
} from "@/components/editor/monacoRuntime";

export interface MonacoBridgeCreateOptions {
  initialCode?: string;
  language?: AssignmentLanguage;
  readOnly?: boolean;
  theme?: "vs-dark" | "vs";
  fontSize?: number;
  onChange?: (value: string) => void;
  onCtrlEnter?: () => void;
}

const SEVERITY_LABELS: Record<AnnotationSeverity, string> = {
  error: "错误",
  warning: "警告",
  info: "提示",
  hint: "启发",
};

const CATEGORY_LABELS: Record<AnnotationCategory, string> = {
  logic: "逻辑与边界",
  runtime: "运行异常",
  style: "代码规范",
  complexity: "时空效率",
  security: "安全风险",
  rubric: "评分项扣分",
};

/**
 * Monaco 行级批注桥接器
 * - 支持 python / c / cpp 三语言切换高亮
 * - setModelMarkers 波浪线 + createDecorationsCollection 整行背景与左侧竖条
 * - 严格通过 model.uri.toString() === targetModel.uri.toString() 隔离当前实例 Hover
 * - IMarkdownString 强制 isTrusted: false, supportHtml: false 阻断命令链接与 HTML 注入
 * - dispose() 严格释放 Hover、Decorations、Markers、Editor 与 ITextModel
 */
export class MonacoAnnotationBridge {
  private readonly monaco: MonacoNamespace;
  private readonly editor: MonacoApi.editor.IStandaloneCodeEditor;
  private readonly targetModel: MonacoApi.editor.ITextModel;
  private readonly decorations: MonacoApi.editor.IEditorDecorationsCollection;
  private readonly flashDecorations: MonacoApi.editor.IEditorDecorationsCollection;
  private readonly disposables: MonacoApi.IDisposable[] = [];
  private hoverDisposable: MonacoApi.IDisposable | null = null;
  private flashTimer: ReturnType<typeof setTimeout> | null = null;
  private itemsByLine = new Map<number, CodeAnnotation[]>();
  private currentLanguage: AssignmentLanguage;
  private suppressChangeCallback = false;
  private isDisposed = false;

  private constructor(
    monaco: MonacoNamespace,
    container: HTMLElement,
    options: MonacoBridgeCreateOptions
  ) {
    this.monaco = monaco;
    this.currentLanguage = options.language ?? "python";

    const modelUri = createIsolatedModelUri(monaco, "workbench", this.currentLanguage);
    this.targetModel = monaco.editor.createModel(
      options.initialCode ?? "",
      this.currentLanguage,
      modelUri
    );

    this.editor = monaco.editor.create(container, {
      model: this.targetModel,
      theme: options.theme ?? "vs-dark",
      readOnly: options.readOnly ?? false,
      automaticLayout: true,
      minimap: { enabled: false },
      fontSize: options.fontSize ?? 13.5,
      lineHeight: 22,
      fontFamily: '"JetBrains Mono", "Fira Code", Consolas, "Courier New", monospace',
      scrollBeyondLastLine: false,
      tabSize: 4,
      insertSpaces: true,
      renderLineHighlight: "line",
      glyphMargin: false,
      folding: true,
      hover: {
        enabled: true,
        delay: 180,
        sticky: true,
      },
      padding: {
        top: 12,
        bottom: 12,
      },
    });

    this.decorations = this.editor.createDecorationsCollection();
    this.flashDecorations = this.editor.createDecorationsCollection();
    this.registerMultiLangHoverProvider();

    if (options.onChange) {
      const cb = options.onChange;
      this.disposables.push(
        this.targetModel.onDidChangeContent(() => {
          if (!this.suppressChangeCallback && !this.isDisposed) {
            cb(this.targetModel.getValue());
          }
        })
      );
    }

    if (options.onCtrlEnter) {
      const runCb = options.onCtrlEnter;
      this.editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.Enter, () => {
        if (!this.isDisposed) {
          runCb();
        }
      });
    }
  }

  public static async create(
    container: HTMLElement,
    options: MonacoBridgeCreateOptions = {}
  ): Promise<MonacoAnnotationBridge> {
    const monaco = await loadMonaco();
    return new MonacoAnnotationBridge(monaco, container, options);
  }

  public loadSource(code: string, language: AssignmentLanguage = "python"): void {
    if (this.isDisposed) return;
    this.currentLanguage = language;
    this.monaco.editor.setModelLanguage(this.targetModel, language);
    this.suppressChangeCallback = true;
    try {
      this.targetModel.setValue(code);
    } finally {
      this.suppressChangeCallback = false;
    }
    this.clearAnnotations();
  }

  /** 兼容设计文档命名的别名方法 */
  public loadStarterTemplate(starterCode: string, language: AssignmentLanguage = "python"): void {
    this.loadSource(starterCode, language);
  }

  public getValue(): string {
    if (this.isDisposed) return "";
    return this.targetModel.getValue();
  }

  public setValue(code: string, silent = true): void {
    if (this.isDisposed) return;
    if (this.targetModel.getValue() === code) return;
    if (silent) {
      this.suppressChangeCallback = true;
    }
    try {
      this.targetModel.setValue(code);
    } finally {
      this.suppressChangeCallback = false;
    }
  }

  public setReadOnly(readOnly: boolean): void {
    if (this.isDisposed) return;
    this.editor.updateOptions({ readOnly });
  }

  public setTheme(theme: "vs-dark" | "vs"): void {
    if (this.isDisposed) return;
    this.monaco.editor.setTheme(theme);
  }

  public setFontSize(fontSize: number): void {
    if (this.isDisposed) return;
    const lineHeight = Math.round(fontSize * 1.65);
    this.editor.updateOptions({ fontSize, lineHeight });
  }

  public layout(): void {
    if (this.isDisposed) return;
    this.editor.layout();
  }

  public clearAnnotations(): void {
    if (this.isDisposed) return;
    this.monaco.editor.setModelMarkers(this.targetModel, "educode-review", []);
    this.decorations.clear();
    this.flashDecorations.clear();
    this.itemsByLine.clear();
  }

  public syncAnnotations(items: CodeAnnotation[]): void {
    if (this.isDisposed) return;
    this.itemsByLine.clear();

    const lineCount = Math.max(1, this.targetModel.getLineCount());
    const markers: MonacoApi.editor.IMarkerData[] = [];
    const decos: MonacoApi.editor.IModelDeltaDecoration[] = [];

    for (const item of items) {
      const startLine = Math.min(lineCount, Math.max(1, item.line_start || 1));
      const endLine = Math.min(lineCount, Math.max(startLine, item.line_end || startLine));

      for (let ln = startLine; ln <= endLine; ln += 1) {
        const bucket = this.itemsByLine.get(ln) ?? [];
        bucket.push(item);
        this.itemsByLine.set(ln, bucket);
      }

      const maxStartCol = this.targetModel.getLineMaxColumn(startLine);
      const maxEndCol = this.targetModel.getLineMaxColumn(endLine);
      const startCol = Math.min(maxStartCol, Math.max(1, item.col_start || 1));
      const endCol =
        item.col_end && item.col_end > startCol
          ? Math.min(maxEndCol, item.col_end)
          : maxEndCol;

      markers.push({
        severity: this.mapMarkerSeverity(item.severity),
        startLineNumber: startLine,
        startColumn: startCol,
        endLineNumber: endLine,
        endColumn: Math.max(startCol, endCol),
        source: item.evidence_source || "EduCode AI",
        message: `${item.title}：${item.diagnosis}`,
      });

      decos.push({
        range: new this.monaco.Range(startLine, 1, endLine, 1),
        options: {
          isWholeLine: true,
          className: this.mapLineBgClass(item.severity),
          linesDecorationsClassName: this.mapLinesBarClass(item.severity),
        },
      });
    }

    this.monaco.editor.setModelMarkers(this.targetModel, "educode-review", markers);
    this.decorations.set(decos);
  }

  public revealLine(lineStart: number): void {
    if (this.isDisposed) return;
    const lineCount = Math.max(1, this.targetModel.getLineCount());
    const targetLine = Math.min(lineCount, Math.max(1, lineStart || 1));

    this.editor.revealLineInCenter(targetLine, this.monaco.editor.ScrollType.Smooth);
    this.editor.setPosition({ lineNumber: targetLine, column: 1 });

    if (this.flashTimer) {
      clearTimeout(this.flashTimer);
    }
    this.flashDecorations.set([
      {
        range: new this.monaco.Range(targetLine, 1, targetLine, 1),
        options: {
          isWholeLine: true,
          className: "educode-line-flash",
        },
      },
    ]);
    this.flashTimer = setTimeout(() => {
      if (!this.isDisposed) {
        this.flashDecorations.clear();
      }
      this.flashTimer = null;
    }, 900);
  }

  private mapMarkerSeverity(severity: AnnotationSeverity): MonacoApi.MarkerSeverity {
    switch (severity) {
      case "error":
        return this.monaco.MarkerSeverity.Error;
      case "warning":
        return this.monaco.MarkerSeverity.Warning;
      case "info":
        return this.monaco.MarkerSeverity.Info;
      case "hint":
        return this.monaco.MarkerSeverity.Hint;
    }
  }

  private mapLineBgClass(severity: AnnotationSeverity): string {
    switch (severity) {
      case "error":
        return "educode-line-error";
      case "warning":
        return "educode-line-warning";
      case "info":
        return "educode-line-info";
      case "hint":
        return "educode-line-hint";
    }
  }

  private mapLinesBarClass(severity: AnnotationSeverity): string {
    switch (severity) {
      case "error":
        return "educode-lines-bar-error";
      case "warning":
        return "educode-lines-bar-warning";
      case "info":
        return "educode-lines-bar-info";
      case "hint":
        return "educode-lines-bar-hint";
    }
  }

  private registerMultiLangHoverProvider(): void {
    this.hoverDisposable = this.monaco.languages.registerHoverProvider(
      ["python", "c", "cpp"],
      {
        provideHover: (model, position) => {
          if (this.isDisposed) return null;
          // 严格校验 model.uri，防止与 DiffEditor 或其他编辑器实例串扰
          if (model.uri.toString() !== this.targetModel.uri.toString()) {
            return null;
          }

          const hits = this.itemsByLine.get(position.lineNumber);
          if (!hits || hits.length === 0) {
            return null;
          }

          const contents: MonacoApi.IMarkdownString[] = hits.map((h) => {
            const sevText = SEVERITY_LABELS[h.severity] ?? h.severity;
            const catText = CATEGORY_LABELS[h.category] ?? h.category;
            const rubricTag = h.rubric_item_id ? ` · 评分项 \`${h.rubric_item_id}\`` : "";
            const sourceTag = h.evidence_source ? ` · 来源 \`${h.evidence_source}\`` : "";

            const lines: string[] = [
              `**[${sevText}] ${h.title}**`,
              `*分类：${catText}${rubricTag}${sourceTag}*`,
              "",
              `- **客观诊断**：${h.diagnosis}`,
              `- **启发思考**：${h.socratic_hint}`,
            ];

            if (h.minimal_fix && h.minimal_fix.suggested_snippet) {
              const trimmedFix = h.minimal_fix.suggested_snippet
                .split("\n")
                .slice(0, 3)
                .join("\n");
              lines.push("");
              lines.push(`**微修参考（≤3 行）**：${h.minimal_fix.rationale}`);
              lines.push(`\`\`\`${this.currentLanguage}\n${trimmedFix}\n\`\`\``);
            }

            return {
              isTrusted: false,
              supportHtml: false,
              value: lines.join("\n"),
            };
          });

          return {
            range: new this.monaco.Range(
              position.lineNumber,
              1,
              position.lineNumber,
              this.targetModel.getLineMaxColumn(position.lineNumber)
            ),
            contents,
          };
        },
      }
    );
  }

  public dispose(): void {
    if (this.isDisposed) return;
    this.isDisposed = true;

    if (this.flashTimer) {
      clearTimeout(this.flashTimer);
      this.flashTimer = null;
    }

    this.monaco.editor.setModelMarkers(this.targetModel, "educode-review", []);
    this.decorations.clear();
    this.flashDecorations.clear();
    this.itemsByLine.clear();

    this.hoverDisposable?.dispose();
    this.hoverDisposable = null;

    for (const d of this.disposables) {
      d.dispose();
    }
    this.disposables.length = 0;

    this.editor.dispose();
    this.targetModel.dispose();
  }
}
