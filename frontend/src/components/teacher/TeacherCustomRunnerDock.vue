<script setup lang="ts">
import { ref, shallowRef, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  AssignmentLanguage,
  JsonValue,
  SandboxTestCaseSpec,
  TeacherCustomRunResponse,
} from "@/types/api";
import { runTeacherCustomSubmissionApi } from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { serializeCaseValueForLanguage } from "@/utils/evidence";
import { formatJsonValue, parseCaseInputForLanguage } from "@/utils/format";
import AppIcon from "@/components/AppIcon.vue";

const props = defineProps<{
  submissionId: string | null;
  assignmentId?: string | null;
  language: AssignmentLanguage;
  testCases: SandboxTestCaseSpec[];
}>();

const emit = defineEmits<{
  (e: "jump-line", lineNo: number): void;
}>();

const runnerExpanded = ref<boolean>(false);
const runnerTab = ref<"input" | "result">("input");
const customInputText = ref<string>("");
const loadedSampleLabel = ref<string | null>(null);
const loadedSampleExpected = shallowRef<JsonValue | null>(null);
const isRunningStudentCode = ref<boolean>(false);
const customRunResult = shallowRef<TeacherCustomRunResponse | null>(null);
const customRunError = ref<string>("");

function loadPresetCaseIntoRunner(
  tc: SandboxTestCaseSpec,
  displayLabel: string,
  shouldExpand = true
): void {
  customInputText.value = serializeCaseValueForLanguage(tc.input, props.language);
  loadedSampleLabel.value = displayLabel;
  loadedSampleExpected.value = tc.expected;
  runnerTab.value = "input";
  if (shouldExpand) {
    runnerExpanded.value = true;
  }
}

function handleCustomInputEdited(): void {
  if (loadedSampleLabel.value !== null) {
    loadedSampleLabel.value = null;
    loadedSampleExpected.value = null;
  }
}

let runSeq = 0;

watch(
  () => [props.submissionId, props.assignmentId, props.testCases] as const,
  ([subId, , cases], prev) => {
    const subChanged = !prev || prev[0] !== subId;
    if (subChanged) {
      runSeq += 1;
      isRunningStudentCode.value = false;
      customRunResult.value = null;
      customRunError.value = "";
      runnerTab.value = "input";
    }
    if (!subId) {
      customInputText.value = "";
      loadedSampleLabel.value = null;
      loadedSampleExpected.value = null;
      return;
    }
    if (subChanged || (!customInputText.value.trim() && cases.length > 0)) {
      const firstPub = cases.find((c) => c.is_public) ?? cases[0];
      if (firstPub) {
        loadPresetCaseIntoRunner(firstPub, firstPub.is_public ? "示例 1" : "隐藏 1", false);
      } else if (subChanged) {
        customInputText.value = "";
        loadedSampleLabel.value = null;
        loadedSampleExpected.value = null;
      }
    }
  },
  { immediate: true }
);

async function handleRunStudentCode(): Promise<void> {
  if (!props.submissionId || isRunningStudentCode.value) return;

  const targetSubId = props.submissionId;
  const seq = ++runSeq;
  isRunningStudentCode.value = true;
  customRunError.value = "";
  runnerExpanded.value = true;

  try {
    const parsedInput = parseCaseInputForLanguage(customInputText.value, props.language);
    const resp = await runTeacherCustomSubmissionApi(targetSubId, {
      custom_input: parsedInput,
      expected_output: loadedSampleExpected.value,
    });
    if (seq !== runSeq || props.submissionId !== targetSubId) return;
    customRunResult.value = resp;
    runnerTab.value = "result";
  } catch (err: unknown) {
    if (seq !== runSeq || props.submissionId !== targetSubId) return;
    const msg = getApiErrorMessage(err, "运行学生代码失败，请检查沙箱服务与输入格式后重试");
    customRunError.value = msg;
    runnerTab.value = "result";
    ElMessage.error(msg);
  } finally {
    if (seq === runSeq) {
      isRunningStudentCode.value = false;
    }
  }
}

function getCustomRunStatusMeta(res: TeacherCustomRunResponse): { label: string; cls: string } {
  if (res.status === "compile_error") return { label: "编译错误", cls: "b-red" };
  if (res.status === "timeout") return { label: "运行超时 (TLE)", cls: "b-red" };
  if (res.status === "oom") return { label: "内存超限 (MLE)", cls: "b-red" };
  if (res.status === "runtime_error") return { label: "运行时异常", cls: "b-red" };
  if (res.status === "infra_error") return { label: "沙箱异常", cls: "b-amber" };
  if (res.matched_expected === true) return { label: "输出匹配期望", cls: "b-green" };
  if (res.matched_expected === false) return { label: "输出与期望不一致", cls: "b-amber" };
  return { label: "运行完成", cls: "b-blue" };
}
</script>

<template>
  <div class="teacher-runner-dock" :class="{ collapsed: !runnerExpanded }">
    <button
      type="button"
      class="runner-collapse-handle"
      :title="runnerExpanded ? '收起自测运行面板' : '展开自测运行面板'"
      @click="runnerExpanded = !runnerExpanded"
    >
      <AppIcon :name="runnerExpanded ? 'chevron-down' : 'chevron-up'" :size="13" />
    </button>

    <div class="runner-bar">
      <div class="runner-bar-l">
        <button
          type="button"
          class="runner-tab"
          :class="{ active: runnerTab === 'result' }"
          @click="
            runnerTab = 'result';
            runnerExpanded = true;
          "
        >
          <span>运行结果</span>
          <span
            v-if="customRunResult"
            class="runner-dot"
            :class="
              customRunResult.status === 'ok' && customRunResult.matched_expected !== false
                ? 'dot-ok'
                : 'dot-warn'
            "
          ></span>
        </button>

        <button
          type="button"
          class="runner-tab"
          :class="{ active: runnerTab === 'input' }"
          @click="
            runnerTab = 'input';
            runnerExpanded = true;
          "
        >
          自测输入
        </button>

        <button
          type="button"
          class="ec-btn ec-btn-sm runner-exec-btn"
          :disabled="!submissionId || isRunningStudentCode"
          @click="handleRunStudentCode"
        >
          <AppIcon v-if="!isRunningStudentCode" name="play" :size="12" />
          {{ isRunningStudentCode ? "沙箱运行中..." : "运行学生代码" }}
        </button>
      </div>

      <div class="runner-bar-r">
        <span v-if="loadedSampleLabel" class="sample-mode-pill">
          已载入 {{ loadedSampleLabel }}（自动比对期望）
        </span>
        <span v-else class="sample-mode-hint">
          {{ language === "python" ? "Python JSON 参数格式" : "标准输入 stdin 文本" }}
        </span>
      </div>
    </div>

    <div v-show="runnerExpanded" class="runner-body">
      <div v-if="runnerTab === 'input'" class="runner-input-pane">
        <textarea
          v-model="customInputText"
          class="runner-textarea ec-mono"
          rows="4"
          :placeholder="
            language === 'python'
              ? '输入 Python 入口函数参数（JSON 格式，如 [[1, 3, 5], 3]）...'
              : '输入标准输入测试数据（stdin 多行文本，如 6）...'
          "
          @input="handleCustomInputEdited"
        ></textarea>

        <div class="runner-sample-strip">
          <span class="strip-lbl">更换样例：</span>
          <button
            v-for="(tc, idx) in testCases"
            :key="tc.case_id"
            type="button"
            class="sample-chip"
            :class="{
              active:
                loadedSampleLabel === (tc.is_public ? `示例 ${idx + 1}` : `隐藏 ${idx + 1}`),
              'is-hidden': !tc.is_public,
            }"
            @click="
              loadPresetCaseIntoRunner(
                tc,
                tc.is_public ? `示例 ${idx + 1}` : `隐藏 ${idx + 1}`
              )
            "
          >
            <AppIcon v-if="!tc.is_public" name="lock" :size="11" />
            载入{{ tc.is_public ? "示例" : "隐藏" }} {{ idx + 1 }}
          </button>
          <button
            type="button"
            class="sample-chip sample-clear"
            @click="
              customInputText = '';
              loadedSampleLabel = null;
              loadedSampleExpected = null;
            "
          >
            清空自定义
          </button>
        </div>
      </div>

      <div v-else class="runner-result-pane">
        <div v-if="customRunError" class="runner-err-box">{{ customRunError }}</div>
        <div v-else-if="!customRunResult" class="runner-empty-hint">
          点击上方「运行学生代码」，将在隔离加固沙箱中执行当前学生提交并展示输出。
        </div>
        <div v-else class="runner-res-content">
          <div class="runner-res-head">
            <span class="ec-badge" :class="getCustomRunStatusMeta(customRunResult).cls">
              {{ getCustomRunStatusMeta(customRunResult).label }}
            </span>
            <span class="ec-mono runner-time">耗时 {{ customRunResult.duration_ms }} ms</span>
            <button
              v-if="customRunResult.error_line"
              type="button"
              class="ec-btn ec-btn-ghost ec-btn-sm"
              @click="emit('jump-line', customRunResult.error_line)"
            >
              定位第 {{ customRunResult.error_line }} 行 →
            </button>
          </div>

          <div class="runner-io-grid">
            <div class="runner-io-box">
              <div class="io-lbl">实际输出</div>
              <pre class="io-pre ec-mono">{{
                customRunResult.actual !== null && customRunResult.actual !== undefined
                  ? formatJsonValue(customRunResult.actual)
                  : customRunResult.stdout || "（无输出）"
              }}</pre>
            </div>

            <div v-if="loadedSampleExpected !== null" class="runner-io-box">
              <div class="io-lbl">期望输出（{{ loadedSampleLabel }}）</div>
              <pre class="io-pre ec-mono">{{ formatJsonValue(loadedSampleExpected) }}</pre>
            </div>
          </div>

          <div
            v-if="customRunResult.error || customRunResult.stderr"
            class="runner-stderr-box"
          >
            <div class="io-lbl">错误 / 标准错误输出 (stderr)</div>
            <pre class="io-pre ec-mono">{{
              customRunResult.error || customRunResult.stderr
            }}</pre>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.teacher-runner-dock {
  position: relative;
  flex-shrink: 0;
  border-top: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text);
  display: flex;
  flex-direction: column;
}

.runner-collapse-handle {
  position: absolute;
  top: -11px;
  left: 50%;
  transform: translateX(-50%);
  width: 28px;
  height: 22px;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text-2);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  z-index: 4;
  box-shadow: var(--shadow-sm);
  transition: border-color 0.14s, color 0.14s;
}

.runner-collapse-handle:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.runner-bar {
  padding: 8px 14px;
  border-bottom: 1px solid var(--border);
  background: #fafbfd;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.runner-bar-l {
  display: flex;
  align-items: center;
  gap: 6px;
}

.runner-tab {
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-2);
  border-radius: 7px;
  padding: 4.5px 10px;
  font-size: 12.4px;
  font-weight: 600;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: all 0.14s ease;
}

.runner-tab:hover {
  color: var(--text);
  background: var(--subtle);
}

.runner-tab.active {
  background: var(--primary-soft);
  color: var(--primary);
  border-color: rgba(37, 99, 235, 0.22);
}

.runner-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.runner-dot.dot-ok {
  background: var(--green);
}

.runner-dot.dot-warn {
  background: var(--amber);
}

.runner-exec-btn {
  border-color: var(--primary) !important;
  color: var(--primary) !important;
  background: #ffffff !important;
  font-weight: 600;
}

.runner-exec-btn:hover:not(:disabled) {
  background: var(--primary) !important;
  color: #ffffff !important;
}

.runner-bar-r {
  display: flex;
  align-items: center;
  gap: 6px;
}

.sample-mode-pill {
  font-size: 11.4px;
  color: var(--primary);
  background: var(--primary-soft);
  padding: 2px 8.5px;
  border-radius: 999px;
  font-weight: 600;
}

.sample-mode-hint {
  font-size: 11.4px;
  color: var(--muted);
}

.runner-body {
  padding: 11px 14px 13px;
  max-height: 224px;
  overflow-y: auto;
  background: var(--surface);
}

.runner-input-pane,
.runner-result-pane,
.runner-res-content {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.runner-textarea {
  width: 100%;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 8px 11px;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--text);
  background: #fafbfd;
  resize: vertical;
  min-height: 76px;
  outline: none;
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s;
}

.runner-textarea:focus {
  border-color: var(--primary);
  background: #ffffff;
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.runner-sample-strip {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.strip-lbl {
  font-size: 11.6px;
  color: var(--muted);
}

.sample-chip {
  border: 1px solid var(--border);
  background: var(--subtle);
  color: var(--text-2);
  border-radius: 6px;
  padding: 3px 9px;
  font-size: 11.6px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  transition: all 0.14s ease;
}

.sample-chip:hover,
.sample-chip.active {
  border-color: var(--primary);
  color: var(--primary);
  background: var(--primary-soft);
}

.sample-chip.active {
  font-weight: 600;
}

.sample-chip.sample-clear {
  margin-left: auto;
  color: var(--muted);
}

.runner-empty-hint {
  padding: 20px 12px;
  text-align: center;
  color: var(--muted);
  font-size: 12.5px;
}

.runner-err-box {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.5px;
}

.runner-res-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.runner-time {
  font-size: 12px;
  color: var(--muted);
}

.runner-io-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 8px;
}

.runner-io-box,
.runner-stderr-box {
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #fafbfd;
  padding: 8px 11px;
}

.runner-stderr-box {
  border-color: var(--red-border);
  background: var(--red-soft);
}

.io-lbl {
  font-size: 11.4px;
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: 4px;
}

.io-pre {
  margin: 0;
  font-size: 12.2px;
  line-height: 1.52;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 110px;
  overflow-y: auto;
}
</style>
