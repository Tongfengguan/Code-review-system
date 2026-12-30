<script setup lang="ts">
import { ref, shallowRef, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  AssignmentLanguage,
  JsonValue,
  PublicTestCaseDTO,
  StudentCustomRunResponse,
} from "@/types/api";
import { customRunAssignmentApi } from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { serializeCaseValueForLanguage } from "@/utils/evidence";
import { formatJsonValue, parseCaseInputForLanguage } from "@/utils/format";
import AppIcon from "@/components/AppIcon.vue";

const props = defineProps<{
  assignmentId: string | null;
  language: AssignmentLanguage;
  filename: string;
  publicTestCases: PublicTestCaseDTO[];
  disabled?: boolean;
  getSourceCode: () => string;
}>();

const emit = defineEmits<{
  (e: "jump-line", lineNo: number): void;
}>();

const expanded = ref<boolean>(false);
const activeTab = ref<"input" | "result">("input");
const customInputText = ref<string>("");
const expectedOutputText = ref<string>("");
const loadedSampleLabel = ref<string | null>(null);
const loadedSampleExpected = shallowRef<JsonValue | null>(null);
const isRunning = ref<boolean>(false);
const runResult = shallowRef<StudentCustomRunResponse | null>(null);
const runError = ref<string>("");

function loadPublicSample(tc: PublicTestCaseDTO, idx: number): void {
  customInputText.value = serializeCaseValueForLanguage(tc.input, props.language);
  expectedOutputText.value = serializeCaseValueForLanguage(tc.expected, props.language);
  loadedSampleLabel.value = tc.name || `公开示例 ${idx + 1}`;
  loadedSampleExpected.value = tc.expected;
  activeTab.value = "input";
  expanded.value = true;
}

function handleInputEdited(): void {
  if (loadedSampleLabel.value !== null) {
    loadedSampleLabel.value = null;
    loadedSampleExpected.value = null;
  }
}

watch(
  () => props.assignmentId,
  () => {
    runResult.value = null;
    runError.value = "";
    activeTab.value = "input";
    const firstPub = props.publicTestCases[0];
    if (firstPub) {
      customInputText.value = serializeCaseValueForLanguage(firstPub.input, props.language);
      expectedOutputText.value = serializeCaseValueForLanguage(firstPub.expected, props.language);
      loadedSampleLabel.value = firstPub.name || "公开示例 1";
      loadedSampleExpected.value = firstPub.expected;
    } else {
      customInputText.value = "";
      expectedOutputText.value = "";
      loadedSampleLabel.value = null;
      loadedSampleExpected.value = null;
    }
  },
  { immediate: true }
);

let customRunSeq = 0;

async function handleRunCustom(): Promise<void> {
  if (!props.assignmentId || props.disabled || isRunning.value) return;
  const source = props.getSourceCode();
  if (!source.trim()) {
    ElMessage.warning("请先在编辑器中编写代码后再运行自测");
    return;
  }

  let parsedInput: JsonValue;
  let parsedExpected: JsonValue | null = null;
  try {
    parsedInput = parseCaseInputForLanguage(customInputText.value, props.language);
    if (expectedOutputText.value.trim()) {
      parsedExpected =
        loadedSampleExpected.value !== null
          ? loadedSampleExpected.value
          : parseCaseInputForLanguage(expectedOutputText.value, props.language);
    }
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : "自定义输入格式解析失败";
    runError.value = msg;
    activeTab.value = "result";
    expanded.value = true;
    ElMessage.warning(msg);
    return;
  }

  const targetAsgId = props.assignmentId;
  const seq = ++customRunSeq;
  isRunning.value = true;
  runError.value = "";
  expanded.value = true;

  try {
    const resp = await customRunAssignmentApi(targetAsgId, {
      filename: props.filename,
      source_code: source,
      custom_input: parsedInput,
      expected_output: parsedExpected,
    });
    if (seq !== customRunSeq || props.assignmentId !== targetAsgId) return;
    runResult.value = resp;
    activeTab.value = "result";
  } catch (err: unknown) {
    if (seq !== customRunSeq || props.assignmentId !== targetAsgId) return;
    const msg = getApiErrorMessage(err, "自定义输入运行失败，请检查沙箱服务与输入格式");
    runError.value = msg;
    activeTab.value = "result";
    ElMessage.error(msg);
  } finally {
    if (seq === customRunSeq) {
      isRunning.value = false;
    }
  }
}

function openCustomRunner(): void {
  expanded.value = true;
  activeTab.value = "input";
}

defineExpose({ openCustomRunner });

function getStatusMeta(res: StudentCustomRunResponse): { label: string; cls: string } {
  if (res.short_circuited) return { label: "语法/编译错误", cls: "b-red" };
  if (res.signature_gated) return { label: "入口签名不匹配", cls: "b-red" };
  if (res.status === "compile_error") return { label: "编译错误", cls: "b-red" };
  if (res.status === "timeout") return { label: "运行超时 (TLE)", cls: "b-red" };
  if (res.status === "oom") return { label: "内存超限 (MLE)", cls: "b-red" };
  if (res.status === "runtime_error") return { label: "运行时异常", cls: "b-red" };
  if (res.status === "infra_error") return { label: "沙箱异常", cls: "b-amber" };
  if (res.matched_expected === true) return { label: "输出匹配期望", cls: "b-green" };
  if (res.matched_expected === false) return { label: "与期望输出不一致", cls: "b-amber" };
  return { label: "运行完成", cls: "b-blue" };
}
</script>

<template>
  <div class="stu-runner-dock" :class="{ collapsed: !expanded }">
    <div class="runner-bar">
      <div class="runner-bar-l">
        <button
          type="button"
          class="runner-toggle-btn"
          :title="expanded ? '收起自定义自测面板' : '展开自定义输入自测面板'"
          @click="expanded = !expanded"
        >
          <AppIcon :name="expanded ? 'chevron-down' : 'chevron-up'" :size="13" />
          <span>自定义输入自测 (0 AI)</span>
        </button>

        <template v-if="expanded">
          <button
            type="button"
            class="runner-tab"
            :class="{ active: activeTab === 'input' }"
            @click="activeTab = 'input'"
          >
            调试输入
          </button>
          <button
            type="button"
            class="runner-tab"
            :class="{ active: activeTab === 'result' }"
            @click="activeTab = 'result'"
          >
            运行输出
            <span
              v-if="runResult"
              class="runner-dot"
              :class="
                !runResult.short_circuited &&
                !runResult.signature_gated &&
                runResult.status === 'ok' &&
                runResult.matched_expected !== false
                  ? 'dot-ok'
                  : 'dot-warn'
              "
            ></span>
          </button>
        </template>

        <div v-if="expanded && activeTab === 'input'" class="inline-samples">
          <button
            v-for="(tc, idx) in publicTestCases.slice(0, 3)"
            :key="tc.case_id"
            type="button"
            class="sample-chip"
            :class="{ active: loadedSampleLabel === (tc.name || `公开示例 ${idx + 1}`) }"
            @click="loadPublicSample(tc, idx)"
          >
            {{ tc.name || `示例 ${idx + 1}` }}
          </button>
          <button
            type="button"
            class="sample-chip sample-clear"
            @click="
              customInputText = '';
              expectedOutputText = '';
              loadedSampleLabel = null;
              loadedSampleExpected = null;
            "
          >
            清空
          </button>
        </div>
      </div>

      <div class="runner-bar-r">
        <button
          type="button"
          class="ec-btn ec-btn-sm runner-exec-btn"
          :disabled="!assignmentId || disabled || isRunning"
          @click="handleRunCustom"
        >
          <AppIcon v-if="!isRunning" name="play" :size="11" />
          {{ isRunning ? "运行中..." : "运行样例" }}
        </button>
      </div>
    </div>

    <div v-show="expanded" class="runner-body">
      <div v-if="activeTab === 'input'" class="runner-input-pane">
        <div class="runner-io-inputs">
          <div class="io-col">
            <div
              class="io-col-lbl"
              :title="
                language === 'python'
                  ? '输入参数（JSON 位置参数列表，如 [[1, 3, 5], 3]）'
                  : '标准输入（stdin 多行文本）'
              "
            >
              {{ language === "python" ? "输入参数 (JSON 列表)" : "标准输入 (stdin)" }}
            </div>
            <textarea
              v-model="customInputText"
              class="runner-textarea ec-mono"
              rows="3"
              :placeholder="
                language === 'python'
                  ? '例如 [[], 0] 或 [[1, 2, 3], 2]'
                  : '输入自定义 stdin 测试数据...'
              "
              @input="handleInputEdited"
            ></textarea>
          </div>

          <div class="io-col">
            <div class="io-col-lbl" title="期望输出（可选，留空仅查看实际输出）">
              期望输出（选填）
            </div>
            <textarea
              v-model="expectedOutputText"
              class="runner-textarea ec-mono"
              rows="3"
              placeholder="可选：填写预期返回值或 stdout..."
              @input="handleInputEdited"
            ></textarea>
          </div>
        </div>
      </div>

      <div v-else class="runner-result-pane">
        <div v-if="runError" class="runner-err-box">{{ runError }}</div>
        <div v-else-if="!runResult" class="runner-empty-hint">
          输入边界测试数据后点击「运行自定义样例」，在隔离沙箱中 0 AI 调试你的代码。
        </div>
        <div v-else class="runner-res-content">
          <div class="runner-res-head">
            <span class="ec-badge" :class="getStatusMeta(runResult).cls">
              {{ getStatusMeta(runResult).label }}
            </span>
            <span class="ec-mono runner-time">耗时 {{ runResult.duration_ms }} ms</span>
            <button
              v-if="runResult.error_line"
              type="button"
              class="ec-btn ec-btn-ghost ec-btn-sm"
              @click="emit('jump-line', runResult.error_line)"
            >
              定位第 {{ runResult.error_line }} 行 →
            </button>
          </div>

          <div
            v-if="runResult.signature_gated && runResult.static_check.signature_error"
            class="runner-stderr-box"
          >
            <div class="io-lbl">入口函数签名错误</div>
            <pre class="io-pre ec-mono">{{ runResult.static_check.signature_error }}</pre>
          </div>

          <div
            v-else-if="runResult.short_circuited && runResult.static_check.issues.length > 0"
            class="runner-stderr-box"
          >
            <div class="io-lbl">静态语法/编译诊断</div>
            <pre class="io-pre ec-mono">{{
              runResult.static_check.issues
                .map((i) => `第 ${i.line} 行 [${i.code}]: ${i.message}`)
                .join("\n")
            }}</pre>
          </div>

          <div v-else class="runner-io-grid">
            <div class="runner-io-box">
              <div class="io-lbl">实际输出</div>
              <pre class="io-pre ec-mono">{{
                runResult.actual !== null && runResult.actual !== undefined
                  ? formatJsonValue(runResult.actual)
                  : runResult.stdout || "（无输出）"
              }}</pre>
            </div>

            <div v-if="expectedOutputText.trim()" class="runner-io-box">
              <div class="io-lbl">你的期望输出</div>
              <pre class="io-pre ec-mono">{{ expectedOutputText }}</pre>
            </div>
          </div>

          <div v-if="runResult.error || runResult.stderr" class="runner-stderr-box">
            <div class="io-lbl">错误 / 标准错误输出 (stderr)</div>
            <pre class="io-pre ec-mono">{{ runResult.error || runResult.stderr }}</pre>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.stu-runner-dock {
  flex-shrink: 0;
  border-top: 1px solid var(--ed-border);
  background: var(--surface);
  color: var(--text);
  display: flex;
  flex-direction: column;
}

.runner-bar {
  min-height: 36px;
  padding: 4px 12px;
  background: var(--subtle-2);
  border-bottom: 1px solid var(--border-subtle);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: nowrap;
}

.inline-samples {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 4px;
  overflow-x: auto;
  scrollbar-width: none;
}

.inline-samples::-webkit-scrollbar {
  display: none;
}

.stu-runner-dock.collapsed .runner-bar {
  border-bottom: none;
}

.runner-bar-l,
.runner-bar-r {
  display: flex;
  align-items: center;
  gap: 6px;
}

.runner-toggle-btn {
  border: none;
  background: transparent;
  color: var(--text);
  font-size: 12.3px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  padding: 3px 6px;
  border-radius: 6px;
}

.runner-toggle-btn:hover {
  background: var(--subtle);
}

.runner-tab {
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-2);
  border-radius: 6px;
  padding: 3px 9px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.runner-tab.active {
  background: var(--surface);
  color: var(--primary);
  border-color: var(--primary-border);
}

.runner-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
}

.runner-dot.dot-ok {
  background: var(--green);
}

.runner-dot.dot-warn {
  background: var(--amber);
}

.sample-pill {
  font-size: 11.4px;
  color: var(--primary-hover);
  background: var(--primary-soft);
  border: 1px solid var(--primary-border);
  border-radius: 999px;
  padding: 2px 8px;
  max-width: 170px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.runner-exec-btn {
  height: 26px;
  padding: 0 9px;
  font-size: 11.8px;
}

.runner-body {
  padding: 10px 12px;
  max-height: 220px;
  overflow-y: auto;
  background: var(--surface);
}

.runner-io-inputs {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.io-col {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.io-col-lbl {
  font-size: 11.4px;
  color: var(--muted);
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.runner-textarea {
  width: 100%;
  resize: vertical;
  min-height: 58px;
  padding: 6px 8px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: var(--subtle-2);
  color: var(--text);
  font-size: 12px;
  line-height: 1.45;
}

.runner-textarea:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
}

.runner-sample-strip {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.strip-lbl {
  font-size: 11.5px;
  color: var(--muted);
}

.sample-chip {
  border: 1px solid var(--border);
  background: var(--subtle-2);
  color: var(--text-2);
  border-radius: 6px;
  padding: 2px 8px;
  font-size: 11.5px;
  cursor: pointer;
}

.sample-chip:hover,
.sample-chip.active {
  border-color: var(--primary-border);
  background: var(--primary-soft);
  color: var(--primary-hover);
}

.sample-clear {
  color: var(--muted);
}

.runner-err-box {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.2px;
}

.runner-empty-hint {
  font-size: 12.3px;
  color: var(--muted);
  padding: 10px 4px;
}

.runner-res-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  flex-wrap: wrap;
}

.runner-time {
  font-size: 11.8px;
  color: var(--muted);
}

.runner-io-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 8px;
}

.runner-io-box,
.runner-stderr-box {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 7px 9px;
  background: var(--subtle-2);
}

.runner-stderr-box {
  margin-top: 8px;
  background: var(--red-soft);
  border-color: var(--red-border);
}

.io-lbl {
  font-size: 11.2px;
  font-weight: 600;
  color: var(--muted);
  margin-bottom: 4px;
}

.runner-stderr-box .io-lbl {
  color: var(--red-text);
}

.io-pre {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 110px;
  overflow-y: auto;
}
</style>
