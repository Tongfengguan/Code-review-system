<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  HIDDEN_CASE_REDACTED,
  type AnnotationCategory,
  type AnnotationSeverity,
  type AssignmentLanguage,
  type CaseExecutionResult,
  type JsonValue,
  type SandboxRunResult,
  type SandboxTestCaseSpec,
  type StaticAnalysisResult,
  type SubmissionStatus,
  type TeacherAssignmentDetailResponse,
  type TeacherCustomRunResponse,
  type TeacherQueueItemDTO,
  type TeacherReviewDecisionRequest,
  type TeacherReviewReportDetailResponse,
} from "@/types/api";
import { runTeacherCustomSubmissionApi } from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { MonacoAnnotationBridge } from "@/components/editor/MonacoAnnotationBridge";
import {
  formatDateTime,
  formatEntryModeHint,
  formatJsonValue,
  formatLanguageLabel,
  formatPercent,
  getStudentStatusBadge,
  parseCaseInputForLanguage,
} from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";
import AppIcon from "@/components/AppIcon.vue";

const props = withDefaults(
  defineProps<{
    queueItem: TeacherQueueItemDTO | null;
    report: TeacherReviewReportDetailResponse | null;
    assignmentDetail?: TeacherAssignmentDetailResponse | null;
    loadingReport?: boolean;
    reportError?: string;
    submittingDecision?: boolean;
    canPrev?: boolean;
    canNext?: boolean;
  }>(),
  {
    assignmentDetail: null,
    loadingReport: false,
    reportError: "",
    submittingDecision: false,
    canPrev: false,
    canNext: false,
  }
);

const emit = defineEmits<{
  (e: "step", delta: -1 | 1): void;
  (
    e: "open-diff",
    payload: {
      baseId: string;
      targetId: string;
      language: AssignmentLanguage;
      title: string;
    }
  ): void;
  (e: "submit-decision", payload: TeacherReviewDecisionRequest): void;
  (e: "retry-report"): void;
}>();

const editorHostRef = ref<HTMLDivElement | null>(null);
let editorBridge: MonacoAnnotationBridge | null = null;
let mountSeq = 0;
let isUnmounted = false;

const editorTheme = ref<"vs-dark" | "vs">("vs-dark");
const editorFontSize = ref<number>(13.5);
const problemBriefOpen = ref<boolean>(false);
const activeRightTab = ref<"diag" | "cases">("diag");
const showGuardrailDetails = ref<boolean>(false);

// 教师自定义运行学生代码面板状态（仿 OJ 底部自测区，融入 EduCode 主题）
const runnerExpanded = ref<boolean>(true);
const runnerTab = ref<"input" | "result">("input");
const customInputText = ref<string>("");
const loadedSampleLabel = ref<string | null>(null);
const loadedSampleExpected = shallowRef<JsonValue | null>(null);
const isRunningStudentCode = ref<boolean>(false);
const customRunResult = shallowRef<TeacherCustomRunResponse | null>(null);
const customRunError = ref<string>("");

const activeSubmissionId = computed<string | null>(
  () => props.report?.submission_id ?? props.queueItem?.submission_id ?? null
);

const presetTestCases = computed<SandboxTestCaseSpec[]>(
  () => props.assignmentDetail?.test_cases_config ?? []
);

function serializeInputForRunner(val: JsonValue, lang: AssignmentLanguage): string {
  if (lang === "c" || lang === "cpp") {
    return typeof val === "string" ? val : JSON.stringify(val);
  }
  return JSON.stringify(val);
}

function loadPresetCaseIntoRunner(tc: SandboxTestCaseSpec, displayLabel: string): void {
  customInputText.value = serializeInputForRunner(tc.input, effectiveLanguage.value);
  loadedSampleLabel.value = displayLabel;
  loadedSampleExpected.value = tc.expected;
  runnerTab.value = "input";
  runnerExpanded.value = true;
}

function handleCustomInputEdited(): void {
  if (loadedSampleLabel.value !== null) {
    loadedSampleLabel.value = null;
    loadedSampleExpected.value = null;
  }
}

watch(
  () => [activeSubmissionId.value, props.assignmentDetail?.id] as const,
  ([subId]) => {
    customRunResult.value = null;
    customRunError.value = "";
    runnerTab.value = "input";
    if (!subId) {
      customInputText.value = "";
      loadedSampleLabel.value = null;
      loadedSampleExpected.value = null;
      return;
    }
    const cases = props.assignmentDetail?.test_cases_config ?? [];
    const firstPub = cases.find((c) => c.is_public) ?? cases[0];
    if (firstPub) {
      loadPresetCaseIntoRunner(firstPub, firstPub.is_public ? "示例 1" : "隐藏 1");
    } else {
      customInputText.value = "";
      loadedSampleLabel.value = null;
      loadedSampleExpected.value = null;
    }
  },
  { immediate: true }
);

async function handleRunStudentCode(): Promise<void> {
  const subId = activeSubmissionId.value;
  if (!subId || isRunningStudentCode.value) return;

  isRunningStudentCode.value = true;
  customRunError.value = "";
  runnerExpanded.value = true;

  try {
    const parsedInput = parseCaseInputForLanguage(
      customInputText.value,
      effectiveLanguage.value
    );
    const resp = await runTeacherCustomSubmissionApi(subId, {
      custom_input: parsedInput,
      expected_output: loadedSampleExpected.value,
    });
    customRunResult.value = resp;
    runnerTab.value = "result";
  } catch (err: unknown) {
    const msg =
      err instanceof ApiHttpError
        ? err.detail
        : "运行学生代码失败，请检查沙箱服务与输入格式后重试";
    customRunError.value = msg;
    runnerTab.value = "result";
    ElMessage.error(msg);
  } finally {
    isRunningStudentCode.value = false;
  }
}

function getCustomRunStatusMeta(res: TeacherCustomRunResponse): {
  label: string;
  cls: string;
} {
  if (res.status === "compile_error") return { label: "编译错误", cls: "b-red" };
  if (res.status === "timeout") return { label: "运行超时 (TLE)", cls: "b-red" };
  if (res.status === "oom") return { label: "内存超限 (MLE)", cls: "b-red" };
  if (res.status === "runtime_error") return { label: "运行时异常", cls: "b-red" };
  if (res.status === "infra_error") return { label: "沙箱异常", cls: "b-amber" };
  if (res.matched_expected === true) return { label: "输出匹配期望", cls: "b-green" };
  if (res.matched_expected === false) return { label: "输出与期望不一致", cls: "b-amber" };
  return { label: "运行完成", cls: "b-blue" };
}

function jumpToLine(lineNo: number | null | undefined): void {
  if (lineNo && lineNo > 0) {
    editorBridge?.revealLine(lineNo);
  }
}

// 终审表单状态
const finalScoreInput = ref<number>(0);
const teacherCommentInput = ref<string>("");
const commentValidationErr = ref<boolean>(false);

const QUICK_COMMENTS: readonly { label: string; text: string }[] = [
  { label: "+ 逻辑清晰通过", text: "算法逻辑清晰，公开与隐藏边界用例覆盖完整，准予通过。" },
  { label: "+ 补充边界重交", text: "部分隐藏边界测试点未通过，请结合测试诊断检查极端输入边界后重新提交。" },
  { label: "+ 优化时空效率", text: "当前实现在大规模测试点下耗时偏高，请优化算法时间复杂度后重交。" },
  { label: "+ 规范代码结构", text: "核心功能已实现，建议精简冗余分支并消除静态检查警告。" },
];

const SEVERITY_BADGE_MAP: Record<
  AnnotationSeverity,
  { label: string; cls: string; cardCls: string }
> = {
  error: { label: "错误", cls: "b-red", cardCls: "sev-error" },
  warning: { label: "警告", cls: "b-amber", cardCls: "sev-warning" },
  info: { label: "提示", cls: "b-blue", cardCls: "sev-info" },
  hint: { label: "启发", cls: "b-gray", cardCls: "sev-hint" },
};

const CATEGORY_LABEL_MAP: Record<AnnotationCategory, string> = {
  logic: "逻辑与边界",
  runtime: "运行异常",
  style: "代码规范",
  complexity: "时空效率",
  security: "安全风险",
  rubric: "评分项扣分",
};

const assignmentMaxScore = computed<number>(() => props.assignmentDetail?.max_score ?? 100);

const effectiveStatus = computed<SubmissionStatus | null>(
  () => props.queueItem?.status ?? props.report?.status ?? null
);

const effectiveLanguage = computed<AssignmentLanguage>(
  () => props.report?.language ?? props.queueItem?.language ?? "python"
);

const totalTestCounts = computed<{ passed: number; total: number }>(() => {
  if (props.report) {
    return {
      passed: props.report.public_passed_count + props.report.hidden_passed_count,
      total: props.report.public_total_count + props.report.hidden_total_count,
    };
  }
  if (props.queueItem) {
    return {
      passed: props.queueItem.public_passed_count + props.queueItem.hidden_passed_count,
      total: props.queueItem.public_total_count + props.queueItem.hidden_total_count,
    };
  }
  return { passed: 0, total: 0 };
});

const parsedStaticEvidence = computed<StaticAnalysisResult | null>(() => {
  const raw = (props.report?.tool_evidence as Record<string, unknown> | undefined)?.["static"];
  if (
    raw &&
    typeof raw === "object" &&
    typeof (raw as StaticAnalysisResult).syntax_valid === "boolean" &&
    Array.isArray((raw as StaticAnalysisResult).issues)
  ) {
    return raw as StaticAnalysisResult;
  }
  return null;
});

const parsedSandboxEvidence = computed<SandboxRunResult | null>(() => {
  const raw = (props.report?.tool_evidence as Record<string, unknown> | undefined)?.["tests"];
  if (
    raw &&
    typeof raw === "object" &&
    typeof (raw as SandboxRunResult).total_count === "number" &&
    Array.isArray((raw as SandboxRunResult).case_results)
  ) {
    return raw as SandboxRunResult;
  }
  return null;
});

const allCaseResults = computed<CaseExecutionResult[]>(
  () => parsedSandboxEvidence.value?.case_results ?? []
);

const safeSummaryHtml = computed<string>(() =>
  renderSafeMarkdown(props.report?.summary_markdown ?? "")
);

const safeProblemDescHtml = computed<string>(() =>
  renderSafeMarkdown(props.assignmentDetail?.description_md ?? "")
);

function normalizeScore(rawScore: number, maxVal: number): number {
  return Math.min(maxVal, Math.max(0, Math.round(rawScore * 10) / 10));
}

function formatTeacherCaseActual(c: CaseExecutionResult): string {
  if (!c.is_public && c.actual === HIDDEN_CASE_REDACTED) {
    return "已按沙箱安全基线脱敏";
  }
  if (c.actual !== undefined && c.actual !== null) {
    return formatJsonValue(c.actual);
  }
  return "—";
}

function syncFormDefaultsFromCurrent(): void {
  const suggestedScore = props.report?.ai_score ?? props.queueItem?.ai_score ?? 0;
  const maxVal = assignmentMaxScore.value;
  if (effectiveStatus.value === "pending_teacher") {
    finalScoreInput.value = normalizeScore(suggestedScore, maxVal);
    teacherCommentInput.value = "";
    commentValidationErr.value = false;
  } else {
    finalScoreInput.value =
      props.report?.teacher_review?.final_score ??
      props.queueItem?.final_score ??
      normalizeScore(suggestedScore, maxVal);
    teacherCommentInput.value =
      props.report?.teacher_review?.teacher_comment ??
      props.queueItem?.teacher_comment ??
      "";
    commentValidationErr.value = false;
  }
}

async function syncMonacoWithReport(): Promise<void> {
  const currentReport = props.report;
  if (!currentReport) {
    editorBridge?.clearAnnotations();
    editorBridge?.setValue("", true);
    return;
  }

  const seq = ++mountSeq;
  await nextTick();
  const host = editorHostRef.value;
  if (!host || isUnmounted || seq !== mountSeq) return;

  if (!editorBridge) {
    const created = await MonacoAnnotationBridge.create(host, {
      initialCode: currentReport.source_code,
      language: currentReport.language,
      readOnly: true,
      theme: editorTheme.value,
      fontSize: editorFontSize.value,
    });
    if (isUnmounted || editorBridge) {
      created.dispose();
      if (isUnmounted) return;
    } else {
      editorBridge = created;
    }
    if (seq !== mountSeq) return;
  }

  const bridge = editorBridge as MonacoAnnotationBridge | null;
  if (!bridge) return;
  bridge.loadSource(currentReport.source_code, currentReport.language);
  bridge.setReadOnly(true);
  bridge.syncAnnotations(currentReport.annotations);
}

watch(
  () => props.queueItem?.submission_id,
  () => {
    showGuardrailDetails.value = false;
    syncFormDefaultsFromCurrent();
  },
  { immediate: true }
);

watch(
  () => props.report,
  (nextReport) => {
    if (nextReport) {
      if (effectiveStatus.value === "pending_teacher") {
        finalScoreInput.value = normalizeScore(
          nextReport.ai_score,
          assignmentMaxScore.value
        );
      }
      void syncMonacoWithReport();
    } else {
      editorBridge?.clearAnnotations();
      editorBridge?.setValue("", true);
    }
  },
  { immediate: true }
);

function toggleEditorTheme(): void {
  editorTheme.value = editorTheme.value === "vs-dark" ? "vs" : "vs-dark";
  editorBridge?.setTheme(editorTheme.value);
}

function adjustFontSize(delta: number): void {
  const next = Math.min(18, Math.max(12, editorFontSize.value + delta));
  editorFontSize.value = next;
  editorBridge?.setFontSize(next);
}

function jumpToCodeLine(lineNo: number | null | undefined): void {
  if (!lineNo || lineNo < 1) return;
  editorBridge?.revealLine(lineNo);
}

function handleOpenVersionDiff(): void {
  const item = props.queueItem;
  if (!item || !item.prev_submission_id) return;
  emit("open-diff", {
    baseId: item.prev_submission_id,
    targetId: item.submission_id,
    language: item.language,
    title: `${item.student_display_name} · 上一版本 vs 当前 v${item.version_no}`,
  });
}

function fillAiSuggestedScore(): void {
  const aiScore = props.report?.ai_score ?? props.queueItem?.ai_score ?? 0;
  finalScoreInput.value = normalizeScore(aiScore, assignmentMaxScore.value);
  ElMessage.info(`已填入 AI 建议分：${finalScoreInput.value} 分`);
}

function adjustFinalScore(delta: number): void {
  const maxVal = assignmentMaxScore.value;
  const current = Number.isFinite(finalScoreInput.value) ? finalScoreInput.value : 0;
  finalScoreInput.value = Math.min(maxVal, Math.max(0, Math.round((current + delta) * 10) / 10));
}

function setExactMaxScore(): void {
  finalScoreInput.value = assignmentMaxScore.value;
}

function applyQuickComment(text: string): void {
  teacherCommentInput.value = text;
  commentValidationErr.value = false;
}

function triggerDecision(decision: "correct" | "returned"): void {
  if (
    props.submittingDecision ||
    props.loadingReport ||
    effectiveStatus.value !== "pending_teacher"
  ) {
    return;
  }

  const trimmedComment = teacherCommentInput.value.trim();
  const maxVal = assignmentMaxScore.value;

  if (decision === "returned") {
    if (!trimmedComment) {
      commentValidationErr.value = true;
      ElMessage.warning("退回修改时必须填写退回原因或修改指导说明");
      return;
    }
    emit("submit-decision", {
      decision: "returned",
      final_score: null,
      teacher_comment: trimmedComment,
    });
    return;
  }

  const scoreNum = Number(finalScoreInput.value);
  if (Number.isNaN(scoreNum) || scoreNum < 0 || scoreNum > maxVal) {
    ElMessage.warning(`终审得分需在 0 ~ ${maxVal} 分之间`);
    return;
  }

  emit("submit-decision", {
    decision: "correct",
    final_score: scoreNum,
    teacher_comment: trimmedComment || "审核通过",
  });
}

function handleGlobalKeydown(e: KeyboardEvent): void {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
    if (
      effectiveStatus.value === "pending_teacher" &&
      !props.submittingDecision &&
      !props.loadingReport
    ) {
      e.preventDefault();
      triggerDecision("correct");
    }
  }
}

onMounted(() => {
  window.addEventListener("keydown", handleGlobalKeydown);
});

onBeforeUnmount(() => {
  isUnmounted = true;
  window.removeEventListener("keydown", handleGlobalKeydown);
  mountSeq += 1;
  editorBridge?.dispose();
  editorBridge = null;
});
</script>

<template>
  <div class="workspace-split" :class="{ 'ed-theme-light': editorTheme === 'vs' }">
    <!-- ==================== 中栏：只读 Monaco 源码与行级批注区 ==================== -->
    <section class="col-code">
      <template v-if="!queueItem && !report">
        <div class="code-head empty-head">
          <span>当前未选中任何提交记录</span>
        </div>
        <div class="empty-code-stage">
          <div class="empty-title">当前筛选下的待核验作业已全部处理完毕</div>
          <div class="empty-sub">
            可在左侧切换「已通过 / 已退回」查阅历史归档记录，或前往「作业发布与学情」查看全班统计。
          </div>
        </div>
      </template>

      <template v-else>
        <div class="code-head">
          <div class="student-meta">
            <strong class="stu-name">
              {{ queueItem?.student_display_name || "学生提交快照" }}
              <span v-if="queueItem?.student_no" class="stu-no">
                （{{ queueItem.student_no }}）
              </span>
            </strong>
            <span class="meta-sep">|</span>
            <span class="asg-title">
              {{ queueItem?.assignment_title || assignmentDetail?.title || "课程作业" }}
            </span>
            <span class="ec-badge b-gray ec-mono lang-chip">
              {{ formatLanguageLabel(effectiveLanguage) }} · v{{
                report?.version_no ?? queueItem?.version_no ?? 1
              }}
            </span>
            <span v-if="queueItem?.submitted_at || report?.created_at" class="sub-time">
              提交于 {{ formatDateTime(queueItem?.submitted_at ?? report?.created_at) }}
            </span>
          </div>

          <div class="code-tools">
            <button
              v-if="assignmentDetail"
              type="button"
              class="ed-btn"
              :class="{ active: problemBriefOpen }"
              @click="problemBriefOpen = !problemBriefOpen"
            >
              <AppIcon name="book-open" :size="13" />
              {{ problemBriefOpen ? "收起原题" : "原题要求" }}
            </button>

            <button
              v-if="queueItem?.prev_submission_id"
              type="button"
              class="ed-btn diff-btn"
              title="查看与该生上一版提交的代码差异"
              @click="handleOpenVersionDiff"
            >
              <AppIcon name="diff" :size="13" />
              对比上一版
            </button>

            <button
              type="button"
              class="ed-btn"
              title="缩小代码字号"
              @click="adjustFontSize(-1)"
            >
              A-
            </button>
            <button
              type="button"
              class="ed-btn"
              title="放大代码字号"
              @click="adjustFontSize(1)"
            >
              A+
            </button>
            <button type="button" class="ed-btn" @click="toggleEditorTheme">
              <AppIcon :name="editorTheme === 'vs-dark' ? 'sun' : 'moon'" :size="13" />
              {{ editorTheme === "vs-dark" ? "浅色" : "深色" }}
            </button>
          </div>
        </div>

        <!-- 原题题面折叠抽屉（不离开核验台即可对照题面与评分要求） -->
        <div v-if="problemBriefOpen && assignmentDetail" class="prob-brief-drawer">
          <div class="brief-head">
            <div>
              <strong>{{ assignmentDetail.title }}</strong>
              <span class="brief-spec">
                {{ formatEntryModeHint(assignmentDetail.language, assignmentDetail.entry_signature) }}
                · AI 门槛 {{ assignmentDetail.ai_pass_threshold }} 分 / 满分
                {{ assignmentDetail.max_score }} 分
              </span>
            </div>
            <button
              type="button"
              class="ec-btn ec-btn-ghost ec-btn-sm"
              @click="problemBriefOpen = false"
            >
              收起
            </button>
          </div>
          <div class="ec-markdown-prose brief-md" v-html="safeProblemDescHtml"></div>
        </div>

        <div
          v-loading="loadingReport"
          element-loading-text="正在加载学生源码与 AI 评审报告..."
          class="monaco-stage"
        >
          <div v-if="reportError" class="code-error-overlay">
            <span>{{ reportError }}</span>
            <button type="button" class="ec-btn ec-btn-sm" @click="emit('retry-report')">
              重新加载报告
            </button>
          </div>
          <div ref="editorHostRef" class="monaco-host"></div>
        </div>

        <!-- 底部可折叠教师自测运行面板（类似 OJ 自测输入/运行结果，融入 EduCode 蓝白主题） -->
        <div class="teacher-runner-dock" :class="{ collapsed: !runnerExpanded }">
          <button
            type="button"
            class="runner-collapse-handle"
            :title="runnerExpanded ? '收起自测运行面板' : '展开自测运行面板'"
            @click="runnerExpanded = !runnerExpanded"
          >
            <AppIcon
              :name="runnerExpanded ? 'chevron-down' : 'chevron-up'"
              :size="13"
            />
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
                    customRunResult.status === 'ok' &&
                    customRunResult.matched_expected !== false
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
                :disabled="!activeSubmissionId || isRunningStudentCode"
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
                {{
                  effectiveLanguage === "python"
                    ? "Python JSON 参数格式"
                    : "标准输入 stdin 文本"
                }}
              </span>
            </div>
          </div>

          <div v-show="runnerExpanded" class="runner-body">
            <!-- Tab 1: 自测输入 + 一键切换样例 -->
            <div v-if="runnerTab === 'input'" class="runner-input-pane">
              <textarea
                v-model="customInputText"
                class="runner-textarea ec-mono"
                rows="4"
                :placeholder="
                  effectiveLanguage === 'python'
                    ? '输入 Python 入口函数参数（JSON 格式，如 [[1, 3, 5], 3]）...'
                    : '输入标准输入测试数据（stdin 多行文本，如 6）...'
                "
                @input="handleCustomInputEdited"
              ></textarea>

              <div class="runner-sample-strip">
                <span class="strip-lbl">更换样例：</span>
                <button
                  v-for="(tc, idx) in presetTestCases"
                  :key="tc.case_id"
                  type="button"
                  class="sample-chip"
                  :class="{
                    active:
                      loadedSampleLabel ===
                      (tc.is_public ? `示例 ${idx + 1}` : `隐藏 ${idx + 1}`),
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

            <!-- Tab 2: 运行结果展示 -->
            <div v-else class="runner-result-pane">
              <div v-if="customRunError" class="runner-err-box">
                {{ customRunError }}
              </div>
              <div v-else-if="!customRunResult" class="runner-empty-hint">
                点击上方「运行学生代码」，将在隔离加固沙箱中执行当前学生提交并展示输出。
              </div>
              <div v-else class="runner-res-content">
                <div class="runner-res-head">
                  <span
                    class="ec-badge"
                    :class="getCustomRunStatusMeta(customRunResult).cls"
                  >
                    {{ getCustomRunStatusMeta(customRunResult).label }}
                  </span>
                  <span class="ec-mono runner-time">
                    耗时 {{ customRunResult.duration_ms }} ms
                  </span>
                  <button
                    v-if="customRunResult.error_line"
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm"
                    @click="jumpToLine(customRunResult.error_line)"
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
                    <pre class="io-pre ec-mono">{{
                      formatJsonValue(loadedSampleExpected)
                    }}</pre>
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
    </section>

    <!-- ==================== 右栏：AI 评审诊断 + 全量测试点 + 固定人工终审栏 ==================== -->
    <aside class="col-review">
      <template v-if="!queueItem && !report">
        <div class="empty-review-pane">
          左侧选择一条提交记录后，此处将同步展示沙箱全量测试明细、AI 分项得分与人工终审操作栏。
        </div>
      </template>

      <template v-else>
        <div class="rev-tabs">
          <div class="rev-tab-group">
            <button
              type="button"
              class="rtab"
              :class="{ active: activeRightTab === 'diag' }"
              @click="activeRightTab = 'diag'"
            >
              AI 诊断与批注
              <span v-if="report" class="tab-pill">{{ report.annotations.length }}</span>
            </button>
            <button
              type="button"
              class="rtab"
              :class="{ active: activeRightTab === 'cases' }"
              @click="activeRightTab = 'cases'"
            >
              全量测试点 ({{ totalTestCounts.passed }}/{{ totalTestCounts.total }})
            </button>
          </div>

          <div class="step-btns">
            <button
              type="button"
              class="ec-btn ec-btn-ghost ec-btn-sm"
              :disabled="!canPrev"
              title="上一份提交"
              @click="emit('step', -1)"
            >
              &lt;
            </button>
            <button
              type="button"
              class="ec-btn ec-btn-ghost ec-btn-sm"
              :disabled="!canNext"
              title="下一份提交"
              @click="emit('step', 1)"
            >
              &gt;
            </button>
          </div>
        </div>

        <div v-loading="loadingReport" class="rev-body">
          <template v-if="report">
            <!-- AI 初审分与护栏/降级审计概览卡 -->
            <div class="ai-score-card">
              <div class="score-left">
                <div class="score-label-row">
                  <span class="score-lbl">AI 初审建议分</span>
                  <span
                    v-if="effectiveStatus"
                    class="ec-badge"
                    :class="getStudentStatusBadge(effectiveStatus).badgeClass"
                  >
                    <AppIcon :name="getStudentStatusBadge(effectiveStatus).icon" :size="12" />
                    {{ getStudentStatusBadge(effectiveStatus).label }}
                  </span>
                </div>
                <div class="score-sub">
                  公开 {{ report.public_passed_count }}/{{ report.public_total_count }} · 隐藏
                  {{ report.hidden_passed_count }}/{{ report.hidden_total_count }}（通过率
                  {{ formatPercent(report.test_pass_rate, 0) }}）· 门槛
                  {{ report.ai_pass_threshold }} 分
                </div>
                <div class="audit-tags">
                  <span v-if="report.short_circuited" class="ec-badge b-red">
                    <AppIcon name="zap" :size="12" />
                    语法/编译短路
                  </span>
                  <span v-if="report.signature_gated" class="ec-badge b-red">
                    <AppIcon name="door-open" :size="12" />
                    入口签名不匹配
                  </span>
                  <span v-if="report.is_degraded" class="ec-badge b-amber">
                    <AppIcon name="alert-triangle" :size="12" />
                    确定性降级 (is_degraded)
                  </span>
                  <button
                    v-if="report.guardrail_audit.l1_l2_triggered"
                    type="button"
                    class="ec-badge b-amber audit-toggle-btn"
                    @click="showGuardrailDetails = !showGuardrailDetails"
                  >
                    <AppIcon name="shield-alert" :size="12" />
                    L1/L2 护栏已触发 ({{ report.guardrail_audit.violations.length }})
                    <AppIcon :name="showGuardrailDetails ? 'chevron-up' : 'chevron-down'" :size="12" />
                  </button>
                  <span v-else class="ec-badge b-green">
                    <AppIcon name="shield-check" :size="12" />
                    L1/L2 护栏校验通过
                  </span>
                  <span class="perf-meta">
                    {{ report.latency_ms }}ms · {{ report.total_tokens }} tokens
                  </span>
                </div>
              </div>

              <div class="ai-score-num">
                {{ report.ai_score }}
                <span class="max-unit">/ {{ assignmentMaxScore }}</span>
              </div>
            </div>

            <!-- 护栏违规审计详情折叠卡 -->
            <div
              v-if="showGuardrailDetails && report.guardrail_audit.l1_l2_triggered"
              class="guardrail-audit-box"
            >
              <div class="ga-title">
                护栏拦截审计记录（定向重试：{{
                  report.guardrail_audit.retried_once ? "是" : "否"
                }}
                · 安全模板兜底：{{ report.guardrail_audit.fallback_applied ? "是" : "否" }}）
              </div>
              <div
                v-for="(v, idx) in report.guardrail_audit.violations"
                :key="`${v.rule_id}-${idx}`"
                class="ga-item"
              >
                <div>
                  <code>[{{ v.layer }} · {{ v.rule_id }}]</code>
                  <span class="ga-field">{{ v.field_path }}</span>
                </div>
                <div class="ga-reason">{{ v.reason }}</div>
              </div>
            </div>

            <!-- Tab 1: Rubric 分项得分 + AI 总结 + 行级批注卡片 -->
            <template v-if="activeRightTab === 'diag'">
              <div v-if="report.rubric_scores.length > 0" class="section-block">
                <div class="sec-heading">AI 分项 Rubric 评分明细</div>
                <div class="rubric-list">
                  <div
                    v-for="r in report.rubric_scores"
                    :key="r.item_id"
                    class="rubric-card"
                  >
                    <div class="rc-top">
                      <span class="rc-title">{{ r.title }}</span>
                      <strong class="rc-score">
                        {{ r.awarded_score }}
                        <span v-if="r.max_score != null">/ {{ r.max_score }}</span> 分
                      </strong>
                    </div>
                    <div v-if="r.rationale" class="rc-rationale">{{ r.rationale }}</div>
                  </div>
                </div>
              </div>

              <div v-if="report.summary_markdown" class="section-block">
                <div class="sec-heading">AI 总体评审结论</div>
                <div class="summary-card ec-markdown-prose" v-html="safeSummaryHtml"></div>
              </div>

              <div class="section-block">
                <div class="sec-heading">
                  AI 行级批注卡片（点击可联动定位左侧代码行）
                </div>

                <div v-if="report.annotations.length === 0" class="clean-diag-empty">
                  <AppIcon name="check" :size="14" />
                  <span>当前版本未检出行级缺陷或扣分批注。</span>
                </div>

                <div
                  v-for="ann in report.annotations"
                  :key="ann.annotation_id"
                  class="diag-item"
                  :class="SEVERITY_BADGE_MAP[ann.severity].cardCls"
                  @click="jumpToCodeLine(ann.line_start)"
                >
                  <div class="diag-title">
                    <div class="diag-title-left">
                      <span
                        class="ec-badge"
                        :class="SEVERITY_BADGE_MAP[ann.severity].cls"
                      >
                        {{ SEVERITY_BADGE_MAP[ann.severity].label }}
                      </span>
                      <strong>
                        第
                        {{
                          ann.line_end > ann.line_start
                            ? `${ann.line_start}-${ann.line_end}`
                            : ann.line_start
                        }}
                        行 · {{ ann.title }}
                      </strong>
                    </div>
                    <span class="jump-link">跳至该行 →</span>
                  </div>

                  <div class="diag-submeta">
                    <span>分类：{{ CATEGORY_LABEL_MAP[ann.category] }}</span>
                    <span v-if="ann.evidence_source">来源：{{ ann.evidence_source }}</span>
                    <span v-if="ann.rubric_item_id">维度：{{ ann.rubric_item_id }}</span>
                  </div>

                  <div class="diag-text">
                    <strong>客观诊断：</strong>{{ ann.diagnosis }}
                  </div>
                  <div v-if="ann.socratic_hint" class="diag-hint">
                    <strong>启发引导语：</strong>{{ ann.socratic_hint }}
                  </div>
                  <div
                    v-if="ann.minimal_fix && ann.minimal_fix.suggested_snippet"
                    class="diag-fix"
                  >
                    <div class="fix-rationale">
                      微修参考：{{ ann.minimal_fix.rationale }}
                    </div>
                    <pre class="fix-pre">{{ ann.minimal_fix.suggested_snippet }}</pre>
                  </div>
                </div>
              </div>
            </template>

            <!-- Tab 2: 公开与隐藏全量测试用例结果 + 静态检查证据 -->
            <template v-else>
              <div
                v-if="parsedStaticEvidence && parsedStaticEvidence.issues.length > 0"
                class="section-block"
              >
                <div class="sec-heading">
                  前置静态检查 / 编译诊断 ({{ parsedStaticEvidence.issues.length }})
                </div>
                <div
                  v-for="(iss, idx) in parsedStaticEvidence.issues"
                  :key="`${iss.code}-${iss.line}-${idx}`"
                  class="static-issue-row"
                  @click="jumpToCodeLine(iss.line)"
                >
                  <div class="si-head">
                    <code>[{{ iss.source }} · {{ iss.code }}]</code>
                    <span class="jump-link">第 {{ iss.line }} 行 →</span>
                  </div>
                  <div class="si-msg">{{ iss.message }}</div>
                </div>
              </div>

              <div class="section-block">
                <div class="sec-heading">
                  公开与隐藏全量沙箱测试结果（教师视角可见隐藏输入与期望值，隐藏实际输出按沙箱基线脱敏）
                </div>

                <div v-if="allCaseResults.length === 0" class="clean-diag-empty">
                  {{
                    report.short_circuited || report.signature_gated
                      ? "因前置语法/编译或入口签名拦截，本次提交未进入沙箱跑测阶段。"
                      : "暂无逐条沙箱用例执行记录。"
                  }}
                </div>

                <div
                  v-for="c in allCaseResults"
                  :key="c.case_id"
                  class="case-row"
                  :class="{ failed: !c.passed }"
                >
                  <div class="case-row-head">
                    <div class="case-head-left">
                      <strong>{{ c.case_id }}</strong>
                      <span
                        class="ec-badge"
                        :class="c.is_public ? 'b-gray' : 'b-blue'"
                      >
                        <AppIcon v-if="!c.is_public" name="lock" :size="12" />
                        {{ c.is_public ? "公开示例" : "隐藏用例" }}
                      </span>
                    </div>
                    <span class="ec-badge" :class="c.passed ? 'b-green' : 'b-red'">
                      <AppIcon :name="c.passed ? 'check' : 'x'" :size="12" />
                      {{ c.passed ? "通过" : "未通过" }}
                    </span>
                  </div>

                  <div class="case-io-lines">
                    <div>
                      <span class="io-lbl">输入：</span>{{ formatJsonValue(c.input) }}
                    </div>
                    <div>
                      <span class="io-lbl">期望：</span>{{ formatJsonValue(c.expected) }}
                      <span class="io-sep">|</span>
                      <span class="io-lbl">实际：</span>
                      <strong>{{ formatTeacherCaseActual(c) }}</strong>
                    </div>
                    <div v-if="c.error" class="case-err-line">
                      <span>异常：{{ c.error }}</span>
                      <button
                        v-if="c.error_line"
                        type="button"
                        class="inline-line-btn"
                        @click="jumpToCodeLine(c.error_line)"
                      >
                        定位第 {{ c.error_line }} 行 →
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </template>
          </template>
        </div>

        <!-- ==================== 右下固定人工终审操作栏 ==================== -->
        <div v-if="effectiveStatus === 'pending_teacher'" class="grade-card">
          <div class="grade-row1">
            <div class="grade-title-group">
              <span class="grade-lbl">终审给分</span>
              <button
                type="button"
                class="ec-btn ec-btn-sm ai-fill-btn"
                @click="fillAiSuggestedScore"
              >
                一键填入 AI 建议分 ({{ report?.ai_score ?? queueItem?.ai_score ?? 0 }})
              </button>
            </div>

            <div class="score-adjusters">
              <button type="button" class="adj-btn" @click="adjustFinalScore(-5)">-5</button>
              <button type="button" class="adj-btn" @click="adjustFinalScore(-2)">-2</button>
              <input
                v-model.number="finalScoreInput"
                class="score-inp"
                type="number"
                min="0"
                :max="assignmentMaxScore"
                step="0.5"
                aria-label="终审得分"
              />
              <button type="button" class="adj-btn" @click="adjustFinalScore(2)">+2</button>
              <button type="button" class="adj-btn" @click="setExactMaxScore">满分</button>
            </div>
          </div>

          <textarea
            v-model="teacherCommentInput"
            class="comment-area"
            :class="{ err: commentValidationErr }"
            rows="2"
            maxlength="2000"
            placeholder="填写终审评语或退回修改说明（退回修改时必填）..."
            @input="commentValidationErr = false"
          ></textarea>

          <div class="quick-tags">
            <button
              v-for="qt in QUICK_COMMENTS"
              :key="qt.label"
              type="button"
              class="qtag"
              @click="applyQuickComment(qt.text)"
            >
              {{ qt.label }}
            </button>
          </div>

          <div class="grade-actions">
            <button
              type="button"
              class="ec-btn btn-return"
              :disabled="submittingDecision || loadingReport"
              @click="triggerDecision('returned')"
            >
              <AppIcon name="undo" :size="14" />
              退回修改 (标 returned)
            </button>
            <button
              type="button"
              class="ec-btn ec-btn-green btn-approve"
              :disabled="submittingDecision || loadingReport"
              title="快捷键 Ctrl + Enter 快速审核通过"
              @click="triggerDecision('correct')"
            >
              <AppIcon v-if="!submittingDecision" name="check" :size="14" />
              <span>{{
                submittingDecision ? "正在提交终审..." : "审核通过 (标 correct 并上榜)"
              }}</span>
              <span class="kbd-tag">Ctrl+↵</span>
            </button>
          </div>
        </div>

        <div v-else class="grade-card archived-grade-card">
          <div class="archived-head">
            <span
              v-if="effectiveStatus === 'correct'"
              class="ec-badge b-green"
            >
              <AppIcon name="check" :size="12" />
              已审核通过 ·
              {{
                report?.teacher_review?.final_score ?? queueItem?.final_score ?? "—"
              }}
              分（已计入排行榜）
            </span>
            <span
              v-else-if="effectiveStatus === 'returned'"
              class="ec-badge b-amber"
            >
              <AppIcon name="undo" :size="12" />
              已退回学生修改
            </span>
            <span v-else-if="effectiveStatus" class="ec-badge b-gray">
              <AppIcon :name="getStudentStatusBadge(effectiveStatus).icon" :size="12" />
              {{ getStudentStatusBadge(effectiveStatus).label }}
            </span>

            <span class="archived-time">
              {{
                formatDateTime(
                  report?.teacher_review?.reviewed_at ?? queueItem?.reviewed_at
                )
              }}
            </span>
          </div>

          <div class="archived-comment">
            <strong>教师评语：</strong>{{
              report?.teacher_review?.teacher_comment ||
                queueItem?.teacher_comment ||
                "暂无人工终审评语"
            }}
          </div>
        </div>
      </template>
    </aside>
  </div>
</template>

<style scoped>
.workspace-split {
  display: grid;
  grid-template-columns: 1fr 428px;
  height: 100%;
  min-height: 0;
  background: var(--surface);
}

/* ==================== 中栏：代码阅读器 ==================== */
.col-code {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--ed-bg);
  position: relative;
}

.code-head {
  min-height: 48px;
  padding: 6px 15px;
  background: var(--ed-bar);
  border-bottom: 1px solid var(--ed-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ed-text);
  font-size: 13px;
  flex-shrink: 0;
  flex-wrap: wrap;
}

.empty-head {
  color: var(--ed-ln);
}

.student-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.stu-name {
  font-size: 13.5px;
}

.stu-no {
  font-weight: 400;
  opacity: 0.78;
}

.meta-sep {
  opacity: 0.35;
}

.asg-title {
  font-weight: 600;
  color: #60a5fa;
}

.ed-theme-light .asg-title {
  color: var(--primary);
}

.lang-chip {
  font-size: 11.6px;
  padding: 2px 7px;
}

.sub-time {
  font-size: 11.8px;
  opacity: 0.7;
}

.code-tools {
  display: flex;
  align-items: center;
  gap: 5px;
}

.ed-btn {
  border: 1px solid transparent;
  background: rgba(148, 163, 184, 0.12);
  color: var(--ed-text);
  height: 27px;
  padding: 0 9px;
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  transition: background-color 0.14s, border-color 0.14s;
}

.ed-btn:hover {
  background: rgba(148, 163, 184, 0.24);
}

.ed-btn.active,
.ed-btn.diff-btn {
  border-color: rgba(96, 165, 250, 0.45);
  background: rgba(37, 99, 235, 0.24);
}

.prob-brief-drawer {
  background: #fffdf5;
  color: #1e293b;
  border-bottom: 1px solid var(--amber-border);
  padding: 12px 16px;
  max-height: 224px;
  overflow-y: auto;
  flex-shrink: 0;
}

.brief-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 6px;
  font-size: 13px;
}

.brief-spec {
  margin-left: 8px;
  font-size: 11.8px;
  color: var(--muted);
  font-family: var(--mono);
}

.brief-md {
  font-size: 13px;
}

.monaco-stage {
  flex: 1;
  min-height: 0;
  position: relative;
}

.monaco-host {
  width: 100%;
  height: 100%;
}

.code-error-overlay {
  position: absolute;
  inset: 0;
  z-index: 5;
  background: rgba(15, 23, 42, 0.84);
  backdrop-filter: blur(4px);
  color: #fecaca;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 24px;
  font-size: 13.5px;
}

.empty-code-stage {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 36px 24px;
  text-align: center;
  color: var(--ed-ln);
}

.empty-title {
  font-size: 15.5px;
  font-weight: 600;
  margin-bottom: 6px;
}

.empty-sub {
  font-size: 13px;
  max-width: 420px;
  line-height: 1.6;
}

/* ==================== 右栏：诊断与人工终审 ==================== */
.col-review {
  border-left: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--surface);
}

.empty-review-pane {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px 24px;
  text-align: center;
  color: var(--muted);
  font-size: 13.4px;
  line-height: 1.65;
}

.rev-tabs {
  height: 48px;
  padding: 0 15px;
  border-bottom: 1px solid var(--border);
  background: #fafbfd;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
}

.rev-tab-group {
  display: flex;
  gap: 16px;
  height: 100%;
}

.rtab {
  border: none;
  background: transparent;
  height: 100%;
  padding: 0 2px;
  font-size: 13.2px;
  font-weight: 500;
  color: var(--muted);
  border-bottom: 2.5px solid transparent;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: color 0.14s ease;
}

.rtab:hover {
  color: var(--text);
}

.rtab.active {
  color: var(--primary);
  border-bottom-color: var(--primary);
  font-weight: 600;
}

.tab-pill {
  background: var(--subtle);
  color: var(--text-2);
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 99px;
}

.step-btns {
  display: flex;
  gap: 4px;
}

.rev-body {
  flex: 1;
  overflow-y: auto;
  padding: 15px;
  display: flex;
  flex-direction: column;
  gap: 13px;
}

.ai-score-card {
  background: linear-gradient(135deg, #f8fbff 0%, #f1f6ff 100%);
  border: 1px solid rgba(37, 99, 235, 0.16);
  border-radius: 12px;
  padding: 13px 15px;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.score-left {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.score-label-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.score-lbl {
  font-size: 13px;
  font-weight: 700;
  color: var(--text);
}

.score-sub {
  font-size: 12px;
  color: var(--text-2);
  line-height: 1.48;
}

.audit-tags {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  margin-top: 2px;
}

.audit-toggle-btn {
  cursor: pointer;
}

.perf-meta {
  font-size: 11.4px;
  color: var(--muted);
  font-family: var(--mono);
}

.ai-score-num {
  font-size: 29px;
  font-weight: 800;
  color: var(--primary);
  line-height: 1;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
  text-align: right;
}

.max-unit {
  display: block;
  font-size: 11.4px;
  font-weight: 500;
  color: var(--muted);
  margin-top: 4px;
}

.guardrail-audit-box {
  background: var(--amber-soft);
  border: 1px solid var(--amber-border);
  border-radius: 10px;
  padding: 10px 12px;
  font-size: 12.2px;
  color: #78350f;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ga-title {
  font-weight: 700;
}

.ga-item {
  padding-top: 5px;
  border-top: 1px dashed #fcd34d;
}

.ga-field {
  margin-left: 6px;
  font-family: var(--mono);
  color: var(--muted);
}

.ga-reason {
  margin-top: 2px;
}

.section-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sec-heading {
  font-size: 12.4px;
  font-weight: 700;
  color: var(--muted);
}

.rubric-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.rubric-card {
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 9px 12px;
  background: #fafbfd;
}

.rc-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12.8px;
}

.rc-title {
  font-weight: 600;
  color: var(--text);
}

.rc-score {
  color: var(--primary);
  font-variant-numeric: tabular-nums;
}

.rc-rationale {
  margin-top: 3px;
  font-size: 12px;
  color: var(--text-2);
  line-height: 1.55;
}

.summary-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 11px 13px;
  background: #fafbfd;
  font-size: 13px;
}

.clean-diag-empty {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 12px 13px;
  background: #fafbfd;
  border: 1px solid var(--border);
  border-radius: 9px;
  font-size: 12.6px;
  color: var(--text-2);
}

.diag-item {
  border: 1px solid var(--border);
  border-left: 3.5px solid var(--amber);
  border-radius: 10px;
  padding: 11px 13px;
  cursor: pointer;
  font-size: 12.6px;
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s, transform 0.12s;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.diag-item.sev-error {
  border-left-color: var(--red);
}

.diag-item.sev-warning {
  border-left-color: var(--amber);
}

.diag-item.sev-info,
.diag-item.sev-hint {
  border-left-color: var(--primary);
}

.diag-item:hover {
  border-color: var(--primary);
  background: #fafcff;
  box-shadow: 0 3px 10px -2px rgba(37, 99, 235, 0.1);
  transform: translateY(-1px);
}

.diag-title {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.diag-title-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.jump-link {
  color: var(--primary);
  font-size: 11.8px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
}

.diag-submeta {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 11.4px;
  color: var(--muted);
}

.diag-text,
.diag-hint {
  color: var(--text-2);
  line-height: 1.58;
}

.diag-fix {
  margin-top: 3px;
  background: #f4f7fb;
  border: 1px solid var(--border-subtle);
  border-radius: 7px;
  padding: 8px 10px;
}

.fix-rationale {
  font-size: 11.6px;
  color: var(--text-2);
  margin-bottom: 4px;
}

.fix-pre {
  margin: 0;
  font-family: var(--mono);
  font-size: 12px;
  color: #0f172a;
  white-space: pre-wrap;
}

.static-issue-row {
  border: 1px solid var(--red-border);
  background: var(--red-soft);
  border-radius: 8px;
  padding: 9px 11px;
  cursor: pointer;
  font-size: 12.3px;
}

.si-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 3px;
}

.si-msg {
  color: var(--red-text);
}

.case-row {
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 9px;
  font-size: 12.5px;
  background: var(--surface);
}

.case-row.failed {
  border-color: var(--red-border);
  background: #fffbfb;
}

.case-row-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}

.case-head-left {
  display: flex;
  align-items: center;
  gap: 6px;
}

.case-io-lines {
  font-family: var(--mono);
  font-size: 11.8px;
  color: var(--text-2);
  background: #f8fafc;
  border: 1px solid var(--border-subtle);
  padding: 7px 10px;
  border-radius: 7px;
  line-height: 1.58;
  word-break: break-all;
}

.case-row.failed .case-io-lines {
  background: #fef2f2;
  border-color: rgba(239, 68, 68, 0.16);
  color: var(--red-text);
}

.io-lbl {
  opacity: 0.78;
}

.io-sep {
  margin: 0 6px;
  opacity: 0.45;
}

.case-err-line {
  margin-top: 4px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.inline-line-btn {
  border: none;
  background: transparent;
  color: var(--primary);
  font-weight: 600;
  font-size: 11.8px;
  cursor: pointer;
  padding: 0;
}

/* ==================== 右下固定终审打分栏 ==================== */
.grade-card {
  border-top: 1px solid var(--border);
  padding: 13px 15px;
  background: #fafbfd;
  box-shadow: 0 -4px 16px -4px rgba(15, 23, 42, 0.06);
  flex-shrink: 0;
}

.grade-row1 {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 9px;
  flex-wrap: wrap;
}

.grade-title-group {
  display: flex;
  align-items: center;
  gap: 7px;
}

.grade-lbl {
  font-weight: 700;
  font-size: 13.2px;
  color: var(--text);
}

.ai-fill-btn {
  font-size: 11.6px;
  height: 26px;
  padding: 0 8.5px;
  color: var(--primary);
  border-color: var(--primary-border);
  background: var(--primary-soft);
}

.score-adjusters {
  display: flex;
  align-items: center;
  gap: 4px;
}

.adj-btn {
  height: 28px;
  padding: 0 7.5px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  border-radius: 6px;
  font-size: 11.8px;
  font-weight: 600;
  color: var(--text-2);
  cursor: pointer;
  transition: all 0.14s ease;
}

.adj-btn:hover {
  border-color: var(--primary);
  color: var(--primary);
  background: var(--primary-soft);
}

.score-inp {
  width: 64px;
  height: 30px;
  text-align: center;
  font-size: 15px;
  font-weight: 800;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: var(--surface);
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.score-inp:focus,
.comment-area:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.comment-area {
  width: 100%;
  padding: 8px 11px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  font-size: 12.8px;
  line-height: 1.5;
  resize: none;
  background: var(--surface);
  color: var(--text);
  margin-bottom: 7px;
  transition: border-color 0.14s, box-shadow 0.14s;
}

.comment-area.err {
  border-color: var(--red);
  background: var(--red-soft);
}

.quick-tags {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.qtag {
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-2);
  border-radius: 999px;
  padding: 2.5px 9px;
  font-size: 11.4px;
  cursor: pointer;
  transition: all 0.14s ease;
}

.qtag:hover {
  border-color: var(--primary);
  color: var(--primary);
  background: var(--primary-soft);
}

.grade-actions {
  display: grid;
  grid-template-columns: 1fr 1.48fr;
  gap: 8px;
}

.btn-return,
.btn-approve {
  height: 35px;
  font-size: 12.6px;
  border-radius: 8px;
}

.kbd-tag {
  font-family: var(--mono);
  font-size: 10.8px;
  opacity: 0.88;
  background: rgba(255, 255, 255, 0.22);
  padding: 1px 5px;
  border-radius: 4px;
}

.archived-grade-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.archived-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.archived-time {
  font-size: 11.8px;
  color: var(--muted);
}

.archived-comment {
  font-size: 12.8px;
  color: var(--text-2);
  line-height: 1.55;
}

@media (max-width: 1100px) {
  .workspace-split {
    grid-template-columns: 1fr;
    height: auto;
  }
  .col-code {
    height: 440px;
  }
}

/* ==================== 教师自测运行面板（EduCode 主题） ==================== */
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

.runner-input-pane {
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

.sample-chip:hover {
  border-color: var(--primary);
  color: var(--primary);
  background: var(--primary-soft);
}

.sample-chip.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.sample-chip.sample-clear {
  margin-left: auto;
  color: var(--muted);
}

.runner-result-pane {
  display: flex;
  flex-direction: column;
  gap: 8px;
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

.runner-res-content {
  display: flex;
  flex-direction: column;
  gap: 8px;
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
