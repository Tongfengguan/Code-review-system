import type * as MonacoApi from "monaco-editor/esm/vs/editor/editor.api";

export type MonacoNamespace = typeof MonacoApi;

interface MonacoEnvironmentConfig {
  getWorker: (workerId: string, label: string) => Worker;
}

type GlobalWithMonacoEnv = typeof globalThis & {
  MonacoEnvironment?: MonacoEnvironmentConfig;
};

let monacoLoadPromise: Promise<MonacoNamespace> | null = null;
let uriSeq = 0;

/**
 * 按需异步加载精简版 Monaco Editor 核心及 Python / C / C++ 语言高亮，
 * 并初始化基础 Editor Worker，避免首屏打包与浏览器控制台 Worker 报错。
 */
export function loadMonaco(): Promise<MonacoNamespace> {
  if (monacoLoadPromise) {
    return monacoLoadPromise;
  }

  monacoLoadPromise = (async () => {
    // edcore.main.js 已 re-export editor.api，消除双份并发导入减少近 1 MB 冗余打包（M-18）
    const [monaco, , , workerMod] = await Promise.all([
      import("monaco-editor/esm/vs/editor/edcore.main.js"),
      import("monaco-editor/esm/vs/basic-languages/python/python.contribution.js"),
      import("monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution.js"),
      import("monaco-editor/esm/vs/editor/editor.worker?worker"),
    ]);

    const g = globalThis as GlobalWithMonacoEnv;
    if (!g.MonacoEnvironment) {
      const EditorWorkerCtor = workerMod.default;
      g.MonacoEnvironment = {
        getWorker: () => new EditorWorkerCtor(),
      };
    }

    return monaco as unknown as MonacoNamespace;
  })().catch((err: unknown) => {
    monacoLoadPromise = null;
    throw err;
  });

  return monacoLoadPromise;
}

export function createIsolatedModelUri(
  monaco: MonacoNamespace,
  scope: string,
  language: "python" | "c" | "cpp"
): MonacoApi.Uri {
  uriSeq += 1;
  const ext = language === "python" ? "py" : language === "c" ? "c" : "cpp";
  return monaco.Uri.parse(`inmemory://educode/${scope}/${Date.now()}_${uriSeq}.${ext}`);
}
