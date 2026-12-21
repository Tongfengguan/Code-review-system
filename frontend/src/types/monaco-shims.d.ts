declare module "monaco-editor/esm/vs/editor/edcore.main.js" {
  export {};
}

declare module "monaco-editor/esm/vs/basic-languages/python/python.contribution.js" {
  export {};
}

declare module "monaco-editor/esm/vs/basic-languages/cpp/cpp.contribution.js" {
  export {};
}

declare module "monaco-editor/esm/vs/editor/editor.worker?worker" {
  const WorkerConstructor: new () => Worker;
  export default WorkerConstructor;
}
