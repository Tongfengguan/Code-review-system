<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import type * as MonacoApi from "monaco-editor/esm/vs/editor/editor.api";
import type {
  AssignmentLanguage,
  SubmissionDiffResponse,
  SubmissionHistoryItemResponse,
} from "@/types/api";
import { getSubmissionDiffApi } from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import {
  createIsolatedModelUri,
  loadMonaco,
} from "@/components/editor/monacoRuntime";
import { formatLanguageLabel, formatShortDateTime } from "@/utils/format";

const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    title?: string;
    language?: AssignmentLanguage;
    baseSubmissionId?: string | null;
    targetSubmissionId?: string | null;
    versions?: SubmissionHistoryItemResponse[];
    theme?: "vs-dark" | "vs";
  }>(),
  {
    title: "代码历史版本差异对比",
    language: "python",
    baseSubmissionId: null,
    targetSubmissionId: null,
    versions: () => [],
    theme: "vs-dark",
  }
);

const emit = defineEmits<{
  (e: "update:modelValue", val: boolean): void;
}>();

const selectedBaseId = ref<string>("");
const selectedTargetId = ref<string>("");
const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const diffData = ref<SubmissionDiffResponse | null>(null);
const diffContainerRef = ref<HTMLDivElement | null>(null);

let diffEditorInstance: MonacoApi.editor.IStandaloneDiffEditor | null = null;
let originalModel: MonacoApi.editor.ITextModel | null = null;
let modifiedModel: MonacoApi.editor.ITextModel | null = null;
let loadedMonaco: typeof MonacoApi | null = null;
let activeFetchSeq = 0;

const dialogVisible = computed<boolean>({
  get: () => props.modelValue,
  set: (v) => emit("update:modelValue", v),
});

const hasVersionSelectors = computed<boolean>(() => props.versions.length >= 2);

/**
 * 严格销毁 DiffEditor 及 original / modified 两个临时 ITextModel，严防内存与模型泄漏
 */
function disposeDiffResources(): void {
  if (diffEditorInstance) {
    diffEditorInstance.setModel(null);
    diffEditorInstance.dispose();
    diffEditorInstance = null;
  }
  if (originalModel) {
    originalModel.dispose();
    originalModel = null;
  }
  if (modifiedModel) {
    modifiedModel.dispose();
    modifiedModel = null;
  }
}

function initializeVersionSelection(): void {
  if (props.baseSubmissionId && props.targetSubmissionId) {
    selectedBaseId.value = props.baseSubmissionId;
    selectedTargetId.value = props.targetSubmissionId;
    return;
  }
  if (props.versions.length >= 2) {
    // versions 通常按 version_no 降序（最新在前），默认旧版为 base，新版为 target
    const sortedDesc = [...props.versions].sort((a, b) => b.version_no - a.version_no);
    selectedTargetId.value = sortedDesc[0].id;
    selectedBaseId.value = sortedDesc[1].id;
  } else {
    selectedBaseId.value = props.baseSubmissionId ?? "";
    selectedTargetId.value = props.targetSubmissionId ?? "";
  }
}

async function fetchAndRenderDiff(): Promise<void> {
  if (!dialogVisible.value) return;
  const baseId = selectedBaseId.value;
  const targetId = selectedTargetId.value;

  if (!baseId || !targetId) {
    errorMsg.value = "至少需要两个历史提交版本方可对比差异";
    disposeDiffResources();
    return;
  }
  if (baseId === targetId) {
    errorMsg.value = "请选择两个不同的提交版本进行对比";
    disposeDiffResources();
    return;
  }

  const seq = ++activeFetchSeq;
  loading.value = true;
  errorMsg.value = "";

  try {
    const res = await getSubmissionDiffApi(baseId, targetId);
    if (seq !== activeFetchSeq || !dialogVisible.value) return;

    diffData.value = res;
    await nextTick();

    const container = diffContainerRef.value;
    if (!container || !dialogVisible.value) return;

    const monaco = await loadMonaco();
    loadedMonaco = monaco;
    if (seq !== activeFetchSeq || !dialogVisible.value) return;

    // 重建前先彻底释放上一组 DiffEditor 与两个临时 ITextModel
    disposeDiffResources();

    const lang = res.language || props.language;
    originalModel = monaco.editor.createModel(
      res.base_source_code,
      lang,
      createIsolatedModelUri(monaco, "diff-original", lang)
    );
    modifiedModel = monaco.editor.createModel(
      res.target_source_code,
      lang,
      createIsolatedModelUri(monaco, "diff-modified", lang)
    );

    diffEditorInstance = monaco.editor.createDiffEditor(container, {
      theme: props.theme,
      readOnly: true,
      renderSideBySide: true,
      useInlineViewWhenSpaceIsLimited: false,
      enableSplitViewResizing: true,
      hideUnchangedRegions: { enabled: false },
      automaticLayout: true,
      wordWrap: "on",
      diffWordWrap: "on",
      minimap: { enabled: false },
      scrollBeyondLastLine: false,
      fontSize: 13,
      lineHeight: 21,
      fontFamily: '"JetBrains Mono", "Fira Code", Consolas, monospace',
      originalEditable: false,
    });

    diffEditorInstance.setModel({
      original: originalModel,
      modified: modifiedModel,
    });
    diffEditorInstance.layout();
  } catch (err: unknown) {
    if (seq !== activeFetchSeq) return;
    disposeDiffResources();
    errorMsg.value = getApiErrorMessage(err, "获取版本差异失败，请稍后重试");
  } finally {
    if (seq === activeFetchSeq) {
      loading.value = false;
    }
  }
}

function handleModalOpened(): void {
  if (diffEditorInstance) {
    diffEditorInstance.layout();
  } else if (dialogVisible.value && !loading.value && !errorMsg.value && selectedBaseId.value && selectedTargetId.value) {
    void fetchAndRenderDiff();
  }
}

function handleModalClosed(): void {
  activeFetchSeq += 1;
  diffData.value = null;
  errorMsg.value = "";
  disposeDiffResources();
}

watch(
  () => props.theme,
  (nextTheme) => {
    if (dialogVisible.value && loadedMonaco) {
      loadedMonaco.editor.setTheme(nextTheme);
    }
  }
);

function handleEscapeKey(event: KeyboardEvent): void {
  if (event.key === "Escape" && dialogVisible.value) {
    event.stopPropagation();
    dialogVisible.value = false;
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      window.addEventListener("keydown", handleEscapeKey, true);
      initializeVersionSelection();
      void fetchAndRenderDiff();
    } else {
      window.removeEventListener("keydown", handleEscapeKey, true);
      handleModalClosed();
    }
  }
);

function onVersionSelectorChange(): void {
  void fetchAndRenderDiff();
}

onBeforeUnmount(() => {
  window.removeEventListener("keydown", handleEscapeKey, true);
  activeFetchSeq += 1;
  disposeDiffResources();
});
</script>

<template>
  <el-dialog
    v-model="dialogVisible"
    width="min(1120px, 92vw)"
    top="6vh"
    :close-on-press-escape="true"
    :destroy-on-close="false"
    append-to-body
    @opened="handleModalOpened"
    @closed="handleModalClosed"
  >
    <template #header>
      <div class="diff-modal-header">
        <div class="diff-title-wrap">
          <strong>{{ title }}</strong>
          <span v-if="diffData" class="ec-badge b-gray ec-mono">
            {{ formatLanguageLabel(diffData.language) }} · {{ diffData.filename }}
          </span>
          <span v-if="diffData" class="diff-ver-tag">
            v{{ diffData.base_version_no }} → v{{ diffData.target_version_no }}
          </span>
        </div>

        <div v-if="hasVersionSelectors" class="diff-selectors">
          <span class="sel-lbl">基准版：</span>
          <el-select
            v-model="selectedBaseId"
            size="small"
            style="width: 170px"
            @change="onVersionSelectorChange"
          >
            <el-option
              v-for="ver in versions"
              :key="`base-${ver.id}`"
              :label="`v${ver.version_no} (${formatShortDateTime(ver.created_at)})`"
              :value="ver.id"
            />
          </el-select>

          <span class="sel-lbl">对比版：</span>
          <el-select
            v-model="selectedTargetId"
            size="small"
            style="width: 170px"
            @change="onVersionSelectorChange"
          >
            <el-option
              v-for="ver in versions"
              :key="`target-${ver.id}`"
              :label="`v${ver.version_no} (${formatShortDateTime(ver.created_at)})`"
              :value="ver.id"
            />
          </el-select>
        </div>
      </div>
    </template>

    <div class="diff-modal-body">
      <div v-if="diffData" class="diff-col-captions">
        <span>左栏：基准版本 v{{ diffData.base_version_no }}</span>
        <span>右栏：目标版本 v{{ diffData.target_version_no }}</span>
      </div>

      <ErrorBanner :message="errorMsg" />

      <div
        v-loading="loading"
        element-loading-text="正在加载双栏代码对比..."
        class="diff-editor-stage"
        :class="{ 'ed-theme-light': theme === 'vs' }"
      >
        <div ref="diffContainerRef" class="diff-monaco-host"></div>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
.diff-modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-right: 24px;
}

.diff-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  color: var(--text);
}

.diff-ver-tag {
  font-family: var(--mono);
  font-size: 12px;
  color: var(--primary);
  background: var(--primary-soft);
  border: 1px solid rgba(37, 99, 235, 0.18);
  padding: 2px 9px;
  border-radius: 99px;
  font-weight: 600;
}

.diff-selectors {
  display: flex;
  align-items: center;
  gap: 6px;
}

.sel-lbl {
  font-size: 12.4px;
  color: var(--text-2);
}

.diff-modal-body {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.diff-col-captions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
  padding: 0 4px;
}

.diff-editor-stage {
  height: 62vh;
  min-height: 360px;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--ed-border);
  background: var(--ed-bg);
}

.diff-monaco-host {
  width: 100%;
  height: 100%;
}
</style>
