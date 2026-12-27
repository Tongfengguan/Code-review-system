<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type {
  AssignmentListItemResponse,
  CodeAnnotation,
  DryRunResponse,
  GuardrailAudit,
  HiddenTestCoarseStatus,
  PipelineStepName,
  PublicCaseExecutionResult,
  RubricItemScore,
  SSEGuardrailPayload,
  StaticAnalysisResult,
  StudentAssignmentDetailResponse,
  StudentReviewReportDetailResponse,
  StudentSandboxSummary,
  SubmissionHistoryItemResponse,
  SubmissionStatus,
  TeacherReviewSummaryDTO,
} from "@/types/api";
import {
  dryRunAssignmentApi,
  getStudentAssignmentDetailApi,
  getStudentSubmissionReportApi,
  listAssignmentsApi,
  listMySubmissionsApi,
} from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { isAbortError, streamSubmissionReview } from "@/api/sseClient";
import { useAuthStore } from "@/stores/auth";
import { MonacoAnnotationBridge } from "@/components/editor/MonacoAnnotationBridge";
import LeaderboardDrawer from "@/components/LeaderboardDrawer.vue";
import SolutionForumDrawer from "@/components/SolutionForumDrawer.vue";
import VersionDiffModal from "@/components/VersionDiffModal.vue";
import MascotFeedbackPopup, { type MascotPopupKind } from "@/components/MascotFeedbackPopup.vue";
import AppIcon, { type AppIconName } from "@/components/AppIcon.vue";
import {
  defaultFilenameForLanguage,
  formatEntryModeHint,
  formatJsonValue,
  formatLanguageLabel,
  formatShortDateTime,
  getDeadlineCountdown,
  getStudentStatusBadge,
  isEntrySignatureSpec,
  isPastDeadline,
} from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";

type StepVisualState = "pending" | "active" | "done" | "skipped" | "error";

interface PipelineStepUI {
  key: Exclude<PipelineStepName, "done">;
  label: string;
  state: StepVisualState;
}

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();

const assignmentId = computed<string>(() => String(route.params.assignmentId ?? ""));

const loadingPage = ref<boolean>(false);
const pageError = ref<string>("");

const hallAssignments = ref<AssignmentListItemResponse[]>([]);
const assignment = shallowRef<StudentAssignmentDetailResponse | null>(null);
const historyList = ref<SubmissionHistoryItemResponse[]>([]);

// 编辑器与草稿状态
const editorHostRef = ref<HTMLDivElement | null>(null);
let editorBridge: MonacoAnnotationBridge | null = null;
let editorMountSeq = 0;
let isUnmounted = false;
const editorCode = ref<string>("");
const editorTheme = ref<"vs-dark" | "vs">("vs-dark");
const editorFontSize = ref<number>(13.5);
const draftSavedHint = ref<string>("草稿实时自动保存");
const leftProblemCollapsed = ref<boolean>(false);
const rightFeedbackCollapsed = ref<boolean>(true);

// 当前查看模式：'draft' 编辑当前草稿 | string 回看指定历史 submissionId 快照
const viewingSubmissionId = ref<string | null>(null);
const loadingReport = ref<boolean>(false);

// 试运行与流式评审状态
const isDryRunning = ref<boolean>(false);
const dryRunResult = shallowRef<DryRunResponse | null>(null);
const feedbackMode = ref<"none" | "dry_run" | "review">("none");

const isStreaming = ref<boolean>(false);
let activeAbortController: AbortController | null = null;
const streamProgressMsg = ref<string>("");
const currentPipelineStep = ref<PipelineStepName | null>(null);
const streamGuardrailNotice = ref<SSEGuardrailPayload | null>(null);

// 正式评审结果状态（来自实时 POST-SSE 或历史 StudentReviewReportDetailResponse）
const activeReportStatus = ref<SubmissionStatus | null>(null);
const activeVersionNo = ref<number | null>(null);
const activeAiScore = ref<number | null>(null);
const activeFinalScore = ref<number | null>(null);
const activeRubricScores = ref<RubricItemScore[]>([]);
const activeAnnotations = ref<CodeAnnotation[]>([]);
const activeSummaryMarkdown = ref<string>("");
const activeStaticResult = shallowRef<StaticAnalysisResult | null>(null);
const activeSandboxSummary = shallowRef<StudentSandboxSummary | null>(null);
const activePublicCounts = ref<{ passed: number; total: number } | null>(null);
const activeHiddenTestStatus = ref<HiddenTestCoarseStatus | null>(null);
const activeShortCircuited = ref<boolean>(false);
const activeSignatureGated = ref<boolean>(false);
const activeIsDegraded = ref<boolean>(false);
const activeGuardrailAudit = ref<GuardrailAudit | null>(null);
const activeTeacherReview = ref<TeacherReviewSummaryDTO | null>(null);
const activeLatencyMs = ref<number | null>(null);

// 弹窗状态
const diffModalOpen = ref<boolean>(false);
const diffBaseId = ref<string | null>(null);
const diffTargetId = ref<string | null>(null);
const leaderboardOpen = ref<boolean>(false);
const solutionDrawerOpen = ref<boolean>(false);
const leftPaneTab = ref<"problem" | "std">("problem");

// 趣味互动贴纸弹窗（通过弹出 点赞.png，未通过弹出 达咩拒绝.png）
const mascotPopup = ref<{
  visible: boolean;
  kind: MascotPopupKind;
  title: string;
  subtitle: string;
  scoreBadge: string;
}>({
  visible: false,
  kind: "pass",
  title: "",
  subtitle: "",
  scoreBadge: "",
});

function triggerMascotPopup(
  kind: MascotPopupKind,
  title: string,
  subtitle: string,
  scoreBadge = ""
): void {
  mascotPopup.value.visible = false;
  void nextTick(() => {
    mascotPopup.value = {
      visible: true,
      kind,
      title,
      subtitle,
      scoreBadge,
    };
  });
}

watch(assignmentId, () => {
  leftPaneTab.value = "problem";
});

async function copyReferenceSolution(): Promise<void> {
  const code = assignment.value?.reference_solution;
  if (!code) return;
  try {
    await navigator.clipboard.writeText(code);
    ElMessage.success("参考答案 (std) 已复制到剪贴板");
  } catch {
    ElMessage.warning("浏览器不支持一键复制，请手动选中复制");
  }
}

const currentFilename = computed<string>(() =>
  assignment.value ? defaultFilenameForLanguage(assignment.value.language) : "solution.py"
);

const deadlineExpired = computed<boolean>(() =>
  assignment.value ? isPastDeadline(assignment.value.deadline) : false
);

const isLockedCorrect = computed<boolean>(() =>
  Boolean(
    assignment.value?.is_locked_correct ||
      assignment.value?.my_latest_status === "correct"
  )
);

const isViewingSnapshot = computed<boolean>(() => viewingSubmissionId.value !== null);

const editorReadOnly = computed<boolean>(
  () => isLockedCorrect.value || isViewingSnapshot.value || isStreaming.value
);

const canDryRun = computed<boolean>(
  () =>
    Boolean(assignment.value) &&
    !isViewingSnapshot.value &&
    !isDryRunning.value &&
    !isStreaming.value
);

const canSubmitReview = computed<boolean>(
  () =>
    Boolean(assignment.value) &&
    !isLockedCorrect.value &&
    !deadlineExpired.value &&
    !isViewingSnapshot.value &&
    !isDryRunning.value &&
    !isStreaming.value
);

const lockOrDeadlineBanner = computed<{
  type: "correct" | "expired" | "snapshot";
  icon: AppIconName;
  text: string;
} | null>(
  () => {
    if (isViewingSnapshot.value) {
      const hit = historyList.value.find((h) => h.id === viewingSubmissionId.value);
      return {
        type: "snapshot",
        icon: "clock",
        text: `正在回看历史提交版本 v${hit?.version_no ?? "?"}（只读快照模式）`,
      };
    }
    if (isLockedCorrect.value) {
      const fs = assignment.value?.my_final_score ?? activeFinalScore.value;
      return {
        type: "correct",
        icon: "lock",
        text: `本题已通过教师人工终审${fs != null ? `（核定成绩 ${fs} 分）` : ""}，代码已锁定归档`,
      };
    }
    if (deadlineExpired.value) {
      return {
        type: "expired",
        icon: "alarm-clock",
        text: "本题已过截止时间，现仅支持在线自测公开用例，不可提交正式初审",
      };
    }
    return null;
  }
);

const currentNavIndex = computed<number>(() =>
  hallAssignments.value.findIndex((a) => a.id === assignmentId.value)
);

// 4 步确定性流水线进度条状态计算
const pipelineSteps = computed<PipelineStepUI[]>(() => {
  const order: Array<Exclude<PipelineStepName, "done">> = [
    "pre_check",
    "sandbox_test",
    "ai_review",
    "guardrail",
  ];
  const labels: Record<Exclude<PipelineStepName, "done">, string> = {
    pre_check: "1. 静态取证",
    sandbox_test: "2. 沙箱实测",
    ai_review: "3. AI 评审",
    guardrail: "4. 防泄露校验",
  };

  if (feedbackMode.value === "dry_run" && dryRunResult.value) {
    const sc = dryRunResult.value.short_circuited || dryRunResult.value.signature_gated;
    return [
      { key: "pre_check", label: labels.pre_check, state: sc ? "error" : "done" },
      { key: "sandbox_test", label: labels.sandbox_test, state: sc ? "skipped" : "done" },
      { key: "ai_review", label: labels.ai_review, state: "skipped" },
      { key: "guardrail", label: labels.guardrail, state: "skipped" },
    ];
  }

  if (isStreaming.value) {
    const activeIdx = currentPipelineStep.value
      ? currentPipelineStep.value === "done"
        ? 4
        : order.indexOf(currentPipelineStep.value)
      : 0;
    return order.map((key, idx) => ({
      key,
      label: labels[key],
      state: idx < activeIdx ? "done" : idx === activeIdx ? "active" : "pending",
    }));
  }

  if (feedbackMode.value === "review" && activeReportStatus.value) {
    if (activeShortCircuited.value || activeSignatureGated.value) {
      return [
        { key: "pre_check", label: labels.pre_check, state: "done" },
        { key: "sandbox_test", label: labels.sandbox_test, state: "skipped" },
        { key: "ai_review", label: labels.ai_review, state: "skipped" },
        { key: "guardrail", label: labels.guardrail, state: "skipped" },
      ];
    }
    return order.map((key) => ({
      key,
      label: labels[key],
      state: activeReportStatus.value === "failed" ? "error" : "done",
    }));
  }

  return order.map((key) => ({
    key,
    label: labels[key],
    state: "pending",
  }));
});

const displayedPublicCases = computed<PublicCaseExecutionResult[]>(() => {
  if (feedbackMode.value === "dry_run" && dryRunResult.value?.sandbox_result) {
    return dryRunResult.value.sandbox_result.case_results
      .filter((c) => c.is_public)
      .map((c) => ({
        case_id: c.case_id,
        is_public: true as const,
        passed: c.passed,
        input: c.input,
        expected: c.expected,
        actual: c.actual,
        error: c.error,
        error_line: c.error_line,
      }));
  }
  if (feedbackMode.value === "review" && activeSandboxSummary.value) {
    return activeSandboxSummary.value.public_case_results;
  }
  return [];
});

const hiddenStatusMeta = computed<{ label: string; icon: AppIconName; badgeClass: string } | null>(() => {
  const st = activeHiddenTestStatus.value ?? activeSandboxSummary.value?.hidden_test_status ?? null;
  if (!st || st === "not_configured" || st === "not_evaluated") {
    return null;
  }
  if (st === "all_passed") {
    return { label: "隐藏边界测试：全部通过", icon: "check", badgeClass: "b-green" };
  }
  return {
    label: "隐藏边界测试：未全部通过（请继续排查极端边界条件）",
    icon: "x",
    badgeClass: "b-amber",
  };
});

const displayedSandboxStatus = computed<string | null>(() => {
  if (feedbackMode.value === "dry_run") {
    return dryRunResult.value?.sandbox_result?.status ?? null;
  }
  return activeSandboxSummary.value?.status ?? null;
});

const displayedSandboxStderr = computed<string>(() => {
  if (feedbackMode.value === "dry_run") {
    return dryRunResult.value?.sandbox_result?.stderr ?? "";
  }
  return activeSandboxSummary.value?.stderr ?? "";
});

const displayedPublicSummary = computed<{ passed: number; total: number } | null>(() => {
  if (feedbackMode.value === "dry_run" && dryRunResult.value?.sandbox_result) {
    return {
      passed: dryRunResult.value.sandbox_result.public_passed,
      total: dryRunResult.value.sandbox_result.public_total,
    };
  }
  if (activePublicCounts.value) {
    return activePublicCounts.value;
  }
  if (activeSandboxSummary.value) {
    return {
      passed: activeSandboxSummary.value.public_passed,
      total: activeSandboxSummary.value.public_total,
    };
  }
  return null;
});

function draftStorageKey(asgId: string): string {
  const userScope = authStore.user?.id ?? "anon";
  return `educode_student_draft_${userScope}_${asgId}`;
}

function readLocalDraft(asgId: string): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(draftStorageKey(asgId));
}

function saveLocalDraft(asgId: string, code: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(draftStorageKey(asgId), code);
  draftSavedHint.value = "草稿已自动保存";
}

function isStaticAnalysisResult(val: unknown): val is StaticAnalysisResult {
  return Boolean(
    val &&
      typeof val === "object" &&
      typeof (val as StaticAnalysisResult).syntax_valid === "boolean" &&
      Array.isArray((val as StaticAnalysisResult).issues)
  );
}

function isStudentSandboxSummary(val: unknown): val is StudentSandboxSummary {
  return Boolean(
    val &&
      typeof val === "object" &&
      typeof (val as StudentSandboxSummary).public_total === "number" &&
      Array.isArray((val as StudentSandboxSummary).public_case_results)
  );
}

async function ensureEditorMounted(code: string, language: "python" | "c" | "cpp"): Promise<void> {
  const seq = ++editorMountSeq;
  await nextTick();
  const host = editorHostRef.value;
  if (!host || isUnmounted || seq !== editorMountSeq) return;

  if (!editorBridge) {
    const created = await MonacoAnnotationBridge.create(host, {
      initialCode: code,
      language,
      readOnly: editorReadOnly.value,
      theme: editorTheme.value,
      fontSize: editorFontSize.value,
      onChange: (nextCode) => {
        editorCode.value = nextCode;
        if (!isViewingSnapshot.value && assignment.value) {
          saveLocalDraft(assignment.value.id, nextCode);
        }
      },
      onCtrlEnter: () => {
        if (canDryRun.value) {
          void handleDryRun();
        }
      },
    });
    if (isUnmounted || editorBridge) {
      created.dispose();
      if (isUnmounted) return;
    } else {
      editorBridge = created;
    }
    if (seq !== editorMountSeq) return;
  }

  const bridge = editorBridge as MonacoAnnotationBridge | null;
  if (!bridge) return;
  bridge.loadSource(code, language);
  bridge.setReadOnly(editorReadOnly.value);
}

function applyReportToFeedbackState(report: StudentReviewReportDetailResponse): void {
  feedbackMode.value = "review";
  activeReportStatus.value = report.status;
  activeVersionNo.value = report.version_no;
  activeAiScore.value = report.ai_score;
  activeFinalScore.value =
    report.teacher_review?.final_score ?? assignment.value?.my_final_score ?? null;
  activeRubricScores.value = report.rubric_scores;
  activeAnnotations.value = report.annotations;
  activeSummaryMarkdown.value = report.summary_markdown;
  activeShortCircuited.value = report.short_circuited;
  activeSignatureGated.value = report.signature_gated;
  activeIsDegraded.value = report.is_degraded;
  activeGuardrailAudit.value = report.guardrail_audit;
  activeTeacherReview.value = report.teacher_review ?? null;
  activeLatencyMs.value = report.latency_ms;
  activePublicCounts.value = {
    passed: report.public_passed_count,
    total: report.public_total_count,
  };
  activeHiddenTestStatus.value = report.hidden_test_status;

  const evidence = report.tool_evidence;
  activeStaticResult.value = isStaticAnalysisResult(evidence?.static) ? evidence.static : null;
  activeSandboxSummary.value = isStudentSandboxSummary(evidence?.tests) ? evidence.tests : null;

  editorBridge?.syncAnnotations(report.annotations);
}

function resetFeedbackState(): void {
  feedbackMode.value = "none";
  dryRunResult.value = null;
  streamGuardrailNotice.value = null;
  activeReportStatus.value = null;
  activeVersionNo.value = null;
  activeAiScore.value = null;
  activeFinalScore.value = null;
  activeRubricScores.value = [];
  activeAnnotations.value = [];
  activeSummaryMarkdown.value = "";
  activeStaticResult.value = null;
  activeSandboxSummary.value = null;
  activePublicCounts.value = null;
  activeHiddenTestStatus.value = null;
  activeShortCircuited.value = false;
  activeSignatureGated.value = false;
  activeIsDegraded.value = false;
  activeGuardrailAudit.value = null;
  activeTeacherReview.value = null;
  activeLatencyMs.value = null;
  editorBridge?.clearAnnotations();
}

async function loadWorkbenchData(targetAssignmentId: string): Promise<void> {
  if (!targetAssignmentId) return;
  if (isStreaming.value) {
    handleAbortReview(true);
  }

  loadingPage.value = true;
  pageError.value = "";
  viewingSubmissionId.value = null;
  rightFeedbackCollapsed.value = true;
  mascotPopup.value.visible = false;
  resetFeedbackState();

  try {
    const [detail, mySubs, allList] = await Promise.all([
      getStudentAssignmentDetailApi(targetAssignmentId),
      listMySubmissionsApi(targetAssignmentId),
      hallAssignments.value.length > 0
        ? Promise.resolve(hallAssignments.value)
        : listAssignmentsApi(),
    ]);

    assignment.value = detail;
    hallAssignments.value = allList.filter((a) => a.is_published);
    historyList.value = [...mySubs].sort((a, b) => b.version_no - a.version_no);

    let initialSource = readLocalDraft(targetAssignmentId);
    let latestReport: StudentReviewReportDetailResponse | null = null;
    const latestWithReport = historyList.value.find(
      (h) => h.status !== "failed" && h.status !== "ai_reviewing"
    );

    if (latestWithReport) {
      try {
        latestReport = await getStudentSubmissionReportApi(latestWithReport.id);
        if (detail.is_locked_correct || initialSource === null) {
          initialSource = latestReport.source_code;
        }
      } catch {
        // 若历史记录无报告，回退草稿或 starter_code
      }
    }

    const codeToLoad = initialSource ?? detail.starter_code;
    editorCode.value = codeToLoad;
    await ensureEditorMounted(codeToLoad, detail.language);

    if (latestReport) {
      applyReportToFeedbackState(latestReport);
    }
  } catch (err: unknown) {
    pageError.value =
      err instanceof ApiHttpError ? err.detail : "加载作业工作台失败，请稍后重试";
  } finally {
    loadingPage.value = false;
  }
}

watch(editorReadOnly, (ro) => {
  editorBridge?.setReadOnly(ro);
});

watch(assignmentId, (nextId) => {
  if (nextId) {
    void loadWorkbenchData(nextId);
  }
});

function handleSwitchAssignment(nextId: string): void {
  if (nextId && nextId !== assignmentId.value) {
    void router.push(`/workbench/${encodeURIComponent(nextId)}`);
  }
}

function stepNeighborAssignment(delta: number): void {
  const idx = currentNavIndex.value;
  if (idx < 0) return;
  const target = hallAssignments.value[idx + delta];
  if (target) {
    handleSwitchAssignment(target.id);
  }
}

async function handleResetStarter(): Promise<void> {
  if (!assignment.value || editorReadOnly.value) return;
  try {
    await ElMessageBox.confirm(
      "确定恢复为本题初始代码模板吗？当前编辑器中的草稿将被覆盖。",
      "恢复初始模板",
      {
        confirmButtonText: "确认恢复",
        cancelButtonText: "取消",
        type: "warning",
      }
    );
    const tpl = assignment.value.starter_code;
    editorCode.value = tpl;
    saveLocalDraft(assignment.value.id, tpl);
    editorBridge?.loadSource(tpl, assignment.value.language);
    ElMessage.success("已恢复为初始代码模板");
  } catch {
    // 用户取消
  }
}

function adjustFontSize(delta: number): void {
  const next = Math.min(18, Math.max(12, editorFontSize.value + delta));
  editorFontSize.value = next;
  editorBridge?.setFontSize(next);
}

function toggleEditorTheme(): void {
  editorTheme.value = editorTheme.value === "vs-dark" ? "vs" : "vs-dark";
  editorBridge?.setTheme(editorTheme.value);
}

// 一键试运行公开用例 (0 AI 调用，不写入 submissions)
async function handleDryRun(): Promise<void> {
  if (!assignment.value || !canDryRun.value) return;
  const source = editorBridge ? editorBridge.getValue() : editorCode.value;
  if (!source.trim()) {
    ElMessage.warning("请先编写代码后再试运行");
    return;
  }

  isDryRunning.value = true;
  rightFeedbackCollapsed.value = false;
  try {
    const res = await dryRunAssignmentApi(assignment.value.id, {
      filename: currentFilename.value,
      source_code: source,
    });

    dryRunResult.value = res;
    feedbackMode.value = "dry_run";
    activeStaticResult.value = res.static_check;
    activeSandboxSummary.value = null;
    activePublicCounts.value = res.sandbox_result
      ? {
          passed: res.sandbox_result.public_passed,
          total: res.sandbox_result.public_total,
        }
      : null;
    activeHiddenTestStatus.value = null;
    activeShortCircuited.value = res.short_circuited;
    activeSignatureGated.value = res.signature_gated;

    // 若试运行命中静态语法/编译错误，也在编辑器上标记对应行波浪线
    if (res.static_check.issues.length > 0) {
      const staticAnns: CodeAnnotation[] = res.static_check.issues.map((iss, idx) => ({
        annotation_id: `dryrun-static-${idx}`,
        line_start: Math.max(1, iss.line || 1),
        line_end: Math.max(1, iss.end_line || iss.line || 1),
        col_start: Math.max(1, iss.col || 1),
        col_end: iss.end_col || 0,
        severity: iss.severity === "error" ? "error" : iss.severity === "warning" ? "warning" : "info",
        category: "runtime",
        rubric_item_id: "",
        evidence_source: iss.source,
        title: `${iss.source.toUpperCase()} ${iss.code}`,
        diagnosis: iss.message,
        socratic_hint: "请先修复该处语法、类型或签名问题后再正式提交 AI 初审。",
      }));
      activeAnnotations.value = staticAnns;
      editorBridge?.syncAnnotations(staticAnns);
    } else {
      activeAnnotations.value = [];
      editorBridge?.clearAnnotations();
    }

    if (res.short_circuited || res.signature_gated) {
      ElMessage.warning("静态检查检出语法或入口签名问题（0 AI 消耗）");
      triggerMascotPopup(
        "reject",
        "达咩！语法或签名有误",
        "先修复右侧标出的语法或入口签名问题再试一次吧~",
        "0 AI 拦截"
      );
    } else if (
      res.sandbox_result?.ok &&
      res.sandbox_result.passed_count === res.sandbox_result.total_count &&
      res.sandbox_result.total_count > 0
    ) {
      ElMessage.success(
        `公开用例全部通过 (${res.sandbox_result.passed_count}/${res.sandbox_result.total_count})，0 AI 消耗`
      );
      triggerMascotPopup(
        "pass",
        "公开用例全部通过！",
        "太棒啦！快点击顶部提交 AI 初审冲刺高分吧~",
        `${res.sandbox_result.passed_count}/${res.sandbox_result.total_count} 通过`
      );
    } else {
      ElMessage.info("公开用例试运行完成，请查看右侧输出明细");
      triggerMascotPopup(
        "reject",
        "达咩！公开用例还没全过",
        "看看右侧预期与实际输出差异，修好再来挑战~",
        res.sandbox_result
          ? `${res.sandbox_result.passed_count}/${res.sandbox_result.total_count} 通过`
          : "未通过"
      );
    }
  } catch (err: unknown) {
    ElMessage.error(
      err instanceof ApiHttpError ? err.detail : "试运行请求失败，请检查沙箱与后端状态"
    );
  } finally {
    isDryRunning.value = false;
  }
}

// 正式提交 POST-SSE AI 初审
async function handleSubmitStreamReview(): Promise<void> {
  if (!assignment.value || !canSubmitReview.value) return;
  const source = editorBridge ? editorBridge.getValue() : editorCode.value;
  if (!source.trim()) {
    ElMessage.warning("提交代码不能为空");
    return;
  }

  // 初始化流式状态并自动展开右侧测评与反馈面板
  rightFeedbackCollapsed.value = false;
  isStreaming.value = true;
  feedbackMode.value = "review";
  dryRunResult.value = null;
  streamGuardrailNotice.value = null;
  currentPipelineStep.value = "pre_check";
  streamProgressMsg.value = "正在启动 4 步确定性代码初审流水线...";

  activeReportStatus.value = "ai_reviewing";
  activeAiScore.value = null;
  activeRubricScores.value = [];
  activeAnnotations.value = [];
  activeSummaryMarkdown.value = "";
  activeStaticResult.value = null;
  activeSandboxSummary.value = null;
  activePublicCounts.value = null;
  activeHiddenTestStatus.value = null;
  activeShortCircuited.value = false;
  activeSignatureGated.value = false;
  activeIsDegraded.value = false;
  activeGuardrailAudit.value = null;
  activeTeacherReview.value = null;
  editorBridge?.clearAnnotations();

  const abortController = new AbortController();
  activeAbortController = abortController;
  let finishedSubmissionId: string | null = null;
  let streamHadError = false;

  try {
    await streamSubmissionReview(
      assignment.value.id,
      {
        filename: currentFilename.value,
        source_code: source,
      },
      {
        onStageProgress: (ev) => {
          currentPipelineStep.value = ev.step_name;
          streamProgressMsg.value = ev.payload.message;
          if (ev.payload.version_no != null) {
            activeVersionNo.value = ev.payload.version_no;
          }
          if (ev.payload.submission_id) {
            finishedSubmissionId = ev.payload.submission_id;
          }
        },
        onToolResult: (ev) => {
          currentPipelineStep.value = ev.step_name;
          if (isStaticAnalysisResult(ev.payload.static)) {
            activeStaticResult.value = ev.payload.static;
          }
          if (isStudentSandboxSummary(ev.payload.tests)) {
            activeSandboxSummary.value = ev.payload.tests;
            activePublicCounts.value = {
              passed: ev.payload.tests.public_passed,
              total: ev.payload.tests.public_total,
            };
            activeHiddenTestStatus.value = ev.payload.tests.hidden_test_status;
          }
        },
        onGuardrail: (ev) => {
          currentPipelineStep.value = "guardrail";
          streamGuardrailNotice.value = ev.payload;
        },
        onAnnotation: (ev) => {
          if (currentPipelineStep.value !== "guardrail" && currentPipelineStep.value !== "done") {
            currentPipelineStep.value = "ai_review";
          }
          activeAnnotations.value = [...activeAnnotations.value, ev.payload.annotation];
          editorBridge?.syncAnnotations(activeAnnotations.value);
        },
        onSummaryChunk: (ev) => {
          if (currentPipelineStep.value !== "guardrail" && currentPipelineStep.value !== "done") {
            currentPipelineStep.value = "ai_review";
          }
          activeSummaryMarkdown.value += ev.payload.chunk;
        },
        onDone: (ev) => {
          currentPipelineStep.value = "done";
          finishedSubmissionId = ev.payload.submission_id;
          activeVersionNo.value = ev.payload.version_no;
          activeReportStatus.value = ev.payload.status;
          activeAiScore.value = ev.payload.overall_score;
          activePublicCounts.value = {
            passed: ev.payload.public_passed,
            total: ev.payload.public_total,
          };
          activeHiddenTestStatus.value = ev.payload.hidden_test_status;
          activeRubricScores.value = ev.payload.rubric_scores;
          activeShortCircuited.value = ev.payload.short_circuited;
          activeSignatureGated.value = ev.payload.signature_gated;
          activeIsDegraded.value = ev.payload.is_degraded;
          activeLatencyMs.value = ev.payload.latency_ms;
          streamProgressMsg.value = ev.payload.message;

          if (assignment.value) {
            assignment.value = {
              ...assignment.value,
              my_latest_status: ev.payload.status,
              my_latest_ai_score: ev.payload.overall_score,
            };
          }

          if (ev.payload.passed_ai_gate) {
            ElMessage.success(`AI 初审达标（${ev.payload.overall_score} 分），已自动流转至教师终审队列`);
            triggerMascotPopup(
              "pass",
              "AI 初审过关啦！",
              "成绩达标，已自动流转至任课教师终审队列~",
              `${ev.payload.overall_score} 分`
            );
          } else if (ev.payload.short_circuited || ev.payload.signature_gated) {
            ElMessage.warning("命中语法或签名门控，0 Token 秒级返回诊断");
            triggerMascotPopup(
              "reject",
              "达咩！静态门控未通过",
              "先修复右侧语法或入口函数签名问题再提交哦~",
              "0 Token 秒退"
            );
          } else {
            ElMessage.info("AI 初审完成，请根据行级启发引导修改后重新提交");
            triggerMascotPopup(
              "reject",
              "达咩！这次还没过关",
              "参考右侧 AI 的启发提示改改代码，马上就能过~",
              `${ev.payload.overall_score} 分`
            );
          }
        },
        onError: (ev) => {
          streamHadError = true;
          activeReportStatus.value = "failed";
          streamProgressMsg.value = ev.payload.message;
          if (assignment.value && !assignment.value.is_locked_correct) {
            assignment.value = {
              ...assignment.value,
              my_latest_status: "failed",
            };
          }
          ElMessage.error(`评审中断：${ev.payload.message}`);
          triggerMascotPopup(
            "reject",
            "达咩！评审过程意外中断",
            ev.payload.message || "请检查代码或稍后重新提交~"
          );
        },
      },
      abortController.signal
    );

    // 刷新历史提交列表与完整报告审计字段
    if (assignment.value) {
      const mySubs = await listMySubmissionsApi(assignment.value.id);
      historyList.value = [...mySubs].sort((a, b) => b.version_no - a.version_no);
      if (finishedSubmissionId && !streamHadError) {
        try {
          const fullReport = await getStudentSubmissionReportApi(finishedSubmissionId);
          applyReportToFeedbackState(fullReport);
        } catch {
          // 保持已通过 SSE 收集的实时结果
        }
      }
    }
  } catch (err: unknown) {
    if (isAbortError(err) || abortController.signal.aborted) {
      activeReportStatus.value = null;
      streamProgressMsg.value = "已手动中止本次 AI 初审";
      if (assignment.value) {
        try {
          const mySubs = await listMySubmissionsApi(assignment.value.id);
          historyList.value = [...mySubs].sort((a, b) => b.version_no - a.version_no);
        } catch {
          // ignore
        }
      }
      return;
    }

    activeReportStatus.value = "failed";
    if (err instanceof ApiHttpError) {
      if (err.status === 409) {
        ElMessage.warning(`提交冲突 (409)：${err.detail}`);
        void loadWorkbenchData(assignmentId.value);
      } else if (err.status === 429) {
        ElMessage.warning(`评审队列繁忙 (429)：${err.detail}`);
      } else if (err.status === 400) {
        ElMessage.error(`无法提交 (400)：${err.detail}`);
      } else {
        ElMessage.error(err.detail);
      }
    } else {
      ElMessage.error("流式连接意外中断，请检查网络后重试");
    }
  } finally {
    isStreaming.value = false;
    activeAbortController = null;
  }
}

function handleAbortReview(silent = false): void {
  if (activeAbortController) {
    activeAbortController.abort();
    activeAbortController = null;
  }
  isStreaming.value = false;
  if (!silent) {
    ElMessage.info("已中止本次 AI 初审连接");
  }
}

// 点击批注卡片联动左侧 Monaco 平滑滚动居中并高亮
function handleAnnotationCardClick(ann: CodeAnnotation): void {
  editorBridge?.revealLine(ann.line_start);
}

// 切换回看任意历史版本源码与评审报告
async function handleInspectHistoryVersion(item: SubmissionHistoryItemResponse): Promise<void> {
  if (isStreaming.value || !assignment.value) return;
  rightFeedbackCollapsed.value = false;
  loadingReport.value = true;
  try {
    const report = await getStudentSubmissionReportApi(item.id);
    viewingSubmissionId.value = item.id;
    editorBridge?.loadSource(report.source_code, report.language);
    applyReportToFeedbackState(report);
  } catch (err: unknown) {
    ElMessage.error(
      err instanceof ApiHttpError ? err.detail : "该历史提交暂无可回看的评审报告"
    );
  } finally {
    loadingReport.value = false;
  }
}

async function handleBackToDraft(): Promise<void> {
  if (!assignment.value) return;
  viewingSubmissionId.value = null;
  const savedDraft = readLocalDraft(assignment.value.id) ?? assignment.value.starter_code;
  editorCode.value = savedDraft;
  editorBridge?.loadSource(savedDraft, assignment.value.language);

  const latestWithReport = historyList.value.find(
    (h) => h.status !== "failed" && h.status !== "ai_reviewing"
  );
  if (latestWithReport) {
    try {
      const latestReport = await getStudentSubmissionReportApi(latestWithReport.id);
      applyReportToFeedbackState(latestReport);
    } catch {
      resetFeedbackState();
    }
  } else {
    resetFeedbackState();
  }
}

function openHistoryDiff(baseId?: string, targetId?: string): void {
  if (historyList.value.length < 2) {
    ElMessage.info("至少需要 2 次历史提交记录才能对比代码差异");
    return;
  }
  diffBaseId.value = baseId ?? historyList.value[1].id;
  diffTargetId.value = targetId ?? historyList.value[0].id;
  diffModalOpen.value = true;
}

onMounted(() => {
  if (assignmentId.value) {
    void loadWorkbenchData(assignmentId.value);
  }
});

onBeforeUnmount(() => {
  isUnmounted = true;
  editorMountSeq += 1;
  if (activeAbortController) {
    activeAbortController.abort();
    activeAbortController = null;
  }
  editorBridge?.dispose();
  editorBridge = null;
});
</script>

<template>
  <div class="wb-shell">
    <!-- 顶部工作台导航栏 -->
    <header class="wb-topbar">
      <div class="wb-top-l">
        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          @click="router.push('/hall')"
        >
          ← 作业大厅
        </button>

        <button
          type="button"
          class="nav-arrow"
          :disabled="currentNavIndex <= 0"
          title="上一题"
          @click="stepNeighborAssignment(-1)"
        >
          &lt;
        </button>

        <el-select
          :model-value="assignmentId"
          size="small"
          class="prob-switcher"
          placeholder="切换题目"
          @change="handleSwitchAssignment"
        >
          <el-option
            v-for="item in hallAssignments"
            :key="item.id"
            :label="item.title"
            :value="item.id"
          />
        </el-select>

        <button
          type="button"
          class="nav-arrow"
          :disabled="currentNavIndex < 0 || currentNavIndex >= hallAssignments.length - 1"
          title="下一题"
          @click="stepNeighborAssignment(1)"
        >
          &gt;
        </button>

        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          @click="leftProblemCollapsed = !leftProblemCollapsed"
        >
          <template v-if="leftProblemCollapsed">
            展开题面
            <AppIcon name="chevron-right" :size="13" />
          </template>
          <template v-else>
            <AppIcon name="chevron-left" :size="13" />
            收起题面
          </template>
        </button>
      </div>

      <div class="wb-top-c">
        <button
          type="button"
          class="ec-btn"
          :disabled="!canDryRun"
          title="快捷键 Ctrl + Enter：仅在加固沙箱跑公开用例，0 AI Token 消耗，不计提交次数"
          @click="handleDryRun"
        >
          <AppIcon v-if="!isDryRunning" name="play" :size="12" />
          {{ isDryRunning ? "试运行中..." : "一键试运行公开用例 (0 AI)" }}
          <span class="kbd-hint">Ctrl+↵</span>
        </button>

        <button
          v-if="!isStreaming"
          type="button"
          class="ec-btn ec-btn-green"
          :disabled="!canSubmitReview"
          @click="handleSubmitStreamReview"
        >
          <AppIcon name="cloud-upload" :size="14" />
          提交 AI 初审
        </button>

        <button
          v-else
          type="button"
          class="ec-btn ec-btn-danger"
          @click="handleAbortReview(false)"
        >
          <AppIcon name="x" :size="14" />
          中止初审
        </button>

        <button
          type="button"
          class="ec-btn ec-btn-sm"
          :disabled="historyList.length < 2"
          @click="openHistoryDiff()"
        >
          <AppIcon name="diff" :size="13" />
          历史版本与 Diff
        </button>
      </div>

      <div class="wb-top-r">
        <span v-if="draftSavedHint" class="draft-tip">
          <AppIcon name="dot" :size="10" />
          {{ draftSavedHint }}
        </span>
        <span
          v-if="assignment"
          class="ec-badge"
          :class="getStudentStatusBadge(assignment.my_latest_status).badgeClass"
        >
          <AppIcon
            :name="
              assignment.my_latest_status === 'correct' && assignment.my_final_score != null
                ? 'check'
                : getStudentStatusBadge(assignment.my_latest_status).icon
            "
            :size="12"
          />
          {{
            assignment.my_latest_status === "correct" && assignment.my_final_score != null
              ? `已通过 · ${assignment.my_final_score} 分`
              : getStudentStatusBadge(assignment.my_latest_status).label
          }}
        </span>
        <button
          v-if="assignment"
          type="button"
          class="ec-btn ec-btn-sm"
          @click="solutionDrawerOpen = true"
        >
          题解区
        </button>
        <button
          v-if="assignment"
          type="button"
          class="ec-btn ec-btn-sm"
          @click="leaderboardOpen = true"
        >
          <AppIcon name="trophy" :size="13" />
          排行榜
        </button>
        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          @click="rightFeedbackCollapsed = !rightFeedbackCollapsed"
        >
          <template v-if="rightFeedbackCollapsed">
            <AppIcon name="chevron-left" :size="13" />
            展开反馈
          </template>
          <template v-else>
            收起反馈
            <AppIcon name="chevron-right" :size="13" />
          </template>
        </button>
      </div>
    </header>

    <div v-if="pageError" class="wb-error-bar">
      <span>{{ pageError }}</span>
      <button
        type="button"
        class="ec-btn ec-btn-sm"
        @click="loadWorkbenchData(assignmentId)"
      >
        重试
      </button>
    </div>

    <!-- 主工作区：左题面 + 中暗色 IDE 编辑器 + 右反馈与批注面板（右侧默认收起，仅运行测试/提交初审或手动展开时显示） -->
    <main
      v-loading="loadingPage"
      class="wb-main"
      :class="{
        'collapsed-left': leftProblemCollapsed && !rightFeedbackCollapsed,
        'collapsed-right': !leftProblemCollapsed && rightFeedbackCollapsed,
        'collapsed-both': leftProblemCollapsed && rightFeedbackCollapsed,
      }"
    >
      <!-- 左栏：题目说明、入口规格、公开示例与 Rubric 评分维度 -->
      <section v-show="!leftProblemCollapsed" class="pane-problem">
        <template v-if="assignment">
          <div class="prob-pane-head">
            <h2>{{ assignment.title }}</h2>
            <div class="prob-tags">
              <span class="ec-badge b-blue ec-mono">
                {{ formatLanguageLabel(assignment.language) }}
              </span>
              <span class="ec-badge b-gray">
                AI 初审门槛 ≥ {{ assignment.ai_pass_threshold }} / {{ assignment.max_score }} 分
              </span>
              <span class="ec-badge b-gray">
                已通过 {{ assignment.passed_count }} / {{ assignment.participant_count }} 人
              </span>
              <span
                v-if="assignment.deadline"
                class="dl-inline"
                :class="{ urgent: getDeadlineCountdown(assignment.deadline).urgent }"
              >
                截止 {{ formatShortDateTime(assignment.deadline) }}（{{
                  getDeadlineCountdown(assignment.deadline).text
                }}）
              </span>
              <span v-else class="dl-inline">
                不限时间 · 公开日常训练
              </span>
            </div>

            <div class="left-pane-tabs">
              <button
                type="button"
                class="lp-tab"
                :class="{ active: leftPaneTab === 'problem' }"
                @click="leftPaneTab = 'problem'"
              >
                题目描述
              </button>
              <button
                type="button"
                class="lp-tab"
                :class="{ active: leftPaneTab === 'std' }"
                @click="leftPaneTab = 'std'"
              >
                <AppIcon
                  v-if="
                    !assignment.is_deadline_passed &&
                    !(assignment.deadline == null && isLockedCorrect)
                  "
                  name="lock"
                  :size="12"
                />
                参考答案 (std)
              </button>
            </div>
          </div>

          <template v-if="leftPaneTab === 'std'">
            <div
              v-if="
                !assignment.is_deadline_passed &&
                !(assignment.deadline == null && isLockedCorrect)
              "
              class="std-state-card"
            >
              <AppIcon name="lock" :size="20" />
              <strong>参考答案 (std) 暂未开放</strong>
              <p v-if="assignment.deadline">
                作业截止（{{ formatShortDateTime(assignment.deadline) }}）后将自动解锁教师参考答案。
              </p>
              <p v-else>
                本题为不限时间日常训练题，通过本题（教师终审正确）后将自动解锁教师参考答案。
              </p>
            </div>
            <div v-else-if="!assignment.reference_solution" class="std-state-card">
              <strong>教师暂未提供参考答案</strong>
              <p>本题已过截止时间，但教师尚未上传标准参考解 (std)，你可以前往「题解区」查看同学分享。</p>
            </div>
            <div v-else class="std-code-wrap">
              <div class="std-code-head">
                <span class="ec-mono">教师标准参考解 (std · {{ formatLanguageLabel(assignment.language) }})</span>
                <button type="button" class="std-copy-btn" @click="copyReferenceSolution">
                  复制代码
                </button>
              </div>
              <pre class="std-code-pre"><code>{{ assignment.reference_solution }}</code></pre>
            </div>
          </template>

          <template v-else>
          <!-- 语言执行模式与入口签名提示卡 -->
          <div class="mode-spec-card">
            <template
              v-if="
                assignment.language === 'python' &&
                isEntrySignatureSpec(assignment.entry_signature)
              "
            >
              <div class="ms-title">
                <AppIcon name="python" :size="15" />
                Python 3 函数级评测规格
              </div>
              <div class="ms-body">
                请保持入口函数签名
                <code>def {{ assignment.entry_signature.name }}(...)</code>（必填参数
                <strong>{{ assignment.entry_signature.required_args }}</strong> 个，总参数
                <strong>{{ assignment.entry_signature.total_args }}</strong>
                个），通过 <code>return</code> 返回计算结果，无需自行调用 <code>input()</code>。
              </div>
            </template>
            <template v-else>
              <div class="ms-title">
                <AppIcon name="settings" :size="14" />
                {{ formatLanguageLabel(assignment.language) }} 标准输入输出评测规格
              </div>
              <div class="ms-body">
                单文件可执行模式：请实现标准入口函数
                <code>int main()</code>，从标准输入（<code>stdin</code>）读取测试数据并向标准输出（<code>stdout</code>）打印结果，正常退出返回
                <code>0</code>。
              </div>
            </template>
          </div>

          <div class="sec-heading">题目描述</div>
          <!-- 安全 Markdown 渲染 -->
          <div
            class="ec-markdown-prose"
            v-html="renderSafeMarkdown(assignment.description_md)"
          ></div>

          <div class="sec-heading">
            <span>公开示例用例（{{ assignment.public_test_cases.length }} 组）</span>
            <span v-if="assignment.hidden_case_count > 0" class="sec-sub-note">
              另含 {{ assignment.hidden_case_count }} 组隐藏边界测试
            </span>
          </div>

          <div
            v-for="(tc, idx) in assignment.public_test_cases"
            :key="tc.case_id"
            class="example-card"
          >
            <div class="example-top">
              <span>{{ tc.name || `公开示例 #${idx + 1}` }}</span>
              <span class="ec-mono muted-id">{{ tc.case_id }}</span>
            </div>
            <div class="example-io">
              <div><span class="io-k">输入：</span>{{ formatJsonValue(tc.input) }}</div>
              <div>
                <span class="io-k">期望输出：</span>
                <strong>{{ formatJsonValue(tc.expected) }}</strong>
              </div>
              <div v-if="tc.description" class="example-desc">
                <span class="io-k">说明：</span>{{ tc.description }}
              </div>
            </div>
          </div>

          <div class="sec-heading">Rubric 评分维度（满分 {{ assignment.max_score }} 分）</div>
          <div class="rubric-spec-list">
            <div
              v-for="rub in assignment.rubric_config"
              :key="rub.item_id"
              class="rubric-spec-item"
            >
              <div class="rs-top">
                <strong>{{ rub.title }}</strong>
                <span class="ec-badge b-gray">{{ rub.max_score }} 分</span>
              </div>
              <div class="rs-desc">{{ rub.criteria }}</div>
            </div>
          </div>
          </template>
        </template>
      </section>

      <!-- 中栏：暗色 IDE 工具栏 + 懒加载 Monaco 代码编辑器 -->
      <section
        class="pane-editor"
        :class="{ 'ed-theme-light': editorTheme === 'vs' }"
      >
        <div class="editor-toolbar">
          <div class="ed-file-info">
            <span v-if="assignment" class="lang-tag">
              {{ formatLanguageLabel(assignment.language) }}
            </span>
            <span class="file-tag">{{ currentFilename }}</span>
            <span v-if="assignment" class="mode-mini">
              {{ formatEntryModeHint(assignment.language, assignment.entry_signature) }}
            </span>
          </div>

          <div class="ed-actions">
            <button
              type="button"
              class="ed-tool-btn"
              title="缩小代码字号"
              @click="adjustFontSize(-1)"
            >
              A-
            </button>
            <button
              type="button"
              class="ed-tool-btn"
              title="放大代码字号"
              @click="adjustFontSize(1)"
            >
              A+
            </button>
            <button
              type="button"
              class="ed-tool-btn"
              @click="toggleEditorTheme"
            >
              <AppIcon :name="editorTheme === 'vs-dark' ? 'sun' : 'moon'" :size="13" />
              {{ editorTheme === "vs-dark" ? "浅色" : "深色" }}
            </button>
            <button
              type="button"
              class="ed-tool-btn"
              :disabled="editorReadOnly"
              @click="handleResetStarter"
            >
              <AppIcon name="rotate-ccw" :size="13" />
              恢复初始模板
            </button>
          </div>
        </div>

        <!-- 锁定 / 已过截止时间 / 历史快照提示条 -->
        <div
          v-if="lockOrDeadlineBanner"
          class="lock-banner"
          :class="`lb-${lockOrDeadlineBanner.type}`"
        >
          <span class="lock-banner-text">
            <AppIcon :name="lockOrDeadlineBanner.icon" :size="14" />
            {{ lockOrDeadlineBanner.text }}
          </span>
          <button
            v-if="isViewingSnapshot"
            type="button"
            class="ec-btn ec-btn-sm"
            @click="handleBackToDraft"
          >
            返回当前草稿继续编辑
          </button>
        </div>

        <div class="monaco-viewport">
          <div ref="editorHostRef" class="monaco-host"></div>
        </div>
      </section>

      <!-- 右栏：4 步流水线进度条 + 人机协同横幅 + 测试结果 + 行级批注 + AI 总结 + 历史版本列表 -->
      <section v-show="!rightFeedbackCollapsed" v-loading="loadingReport" class="pane-feedback">
        <!-- 1. 4 步轻量流水线进度条 -->
        <div class="pipeline-box">
          <div class="pipe-header">
            <span class="pipe-title">4 步确定性评审流水线</span>
            <div class="pipe-header-r">
              <div class="pipe-badges">
              <span
                v-if="activeShortCircuited || activeSignatureGated || feedbackMode === 'dry_run'"
                class="ec-badge b-green"
              >
                <AppIcon name="zap" :size="12" />
                0 Token {{ feedbackMode === "dry_run" ? "公开自测" : "秒退" }}
              </span>
              <span
                v-if="
                  streamGuardrailNotice?.action === 'retry_once' ||
                  activeGuardrailAudit?.retried_once
                "
                class="ec-badge b-blue"
                title="防答案泄露护栏已自动完成启发式校准"
              >
                <AppIcon name="shield-check" :size="12" />
                护栏启发校准
              </span>
              <span
                v-if="
                  streamGuardrailNotice?.action === 'safe_template_fallback' ||
                  activeGuardrailAudit?.fallback_applied
                "
                class="ec-badge b-amber"
                title="已启用安全苏格拉底引导模板保护独立思考"
              >
                <AppIcon name="shield-alert" :size="12" />
                安全引导模板
              </span>
              <span
                v-if="activeIsDegraded || streamGuardrailNotice?.action === 'degraded_fallback'"
                class="ec-badge b-amber"
                title="大模型服务繁忙，已自动切换确定性静态/沙箱证据降级报告"
              >
                <AppIcon name="settings" :size="12" />
                确定性降级模式
              </span>
              </div>
              <button
                type="button"
                class="pipe-collapse-btn"
                title="收起 AI 测评与反馈面板"
                @click="rightFeedbackCollapsed = true"
              >
                <AppIcon name="chevron-right" :size="13" />
                收起
              </button>
            </div>
          </div>

          <div class="pipe-steps-grid">
            <div
              v-for="st in pipelineSteps"
              :key="st.key"
              class="pstep"
              :class="`ps-${st.state}`"
            >
              <span class="ps-dot">
                <AppIcon v-if="st.state === 'done'" name="check" :size="11" :stroke-width="2.5" />
                <AppIcon v-else-if="st.state === 'active'" name="ellipsis" :size="11" />
                <template v-else-if="st.state === 'skipped'">—</template>
                <template v-else-if="st.state === 'error'">!</template>
                <AppIcon v-else name="dot" :size="9" />
              </span>
              <span class="ps-lbl">{{ st.label }}</span>
            </div>
          </div>

          <div v-if="isStreaming || streamProgressMsg" class="pipe-msg">
            {{ streamProgressMsg }}
          </div>
        </div>

        <div class="feedback-scroll">
          <!-- 空态提示 -->
          <div v-if="feedbackMode === 'none' && !isStreaming" class="empty-feedback">
            <div class="ef-title">尚未运行或提交代码</div>
            <p>
              可先点击顶部 <strong>一键试运行公开用例 (0 AI)</strong> 验证输入输出，确认无误后点击
              <strong>提交 AI 初审</strong> 获取行级诊断与苏格拉底启发引导。
            </p>
          </div>

          <!-- 试运行横幅 -->
          <div
            v-if="feedbackMode === 'dry_run' && dryRunResult"
            class="verdict-banner"
            :class="
              dryRunResult.short_circuited || dryRunResult.signature_gated
                ? 'v-red'
                : dryRunResult.sandbox_result?.ok &&
                    dryRunResult.sandbox_result.passed_count ===
                      dryRunResult.sandbox_result.total_count
                  ? 'v-green'
                  : 'v-amber'
            "
          >
            <div>
              <div class="verdict-title">
                <template v-if="dryRunResult.short_circuited">静态语法/编译检查未通过</template>
                <template v-else-if="dryRunResult.signature_gated">Python 入口函数签名不匹配</template>
                <template
                  v-else-if="
                    dryRunResult.sandbox_result &&
                    dryRunResult.sandbox_result.passed_count ===
                      dryRunResult.sandbox_result.total_count
                  "
                >
                  <AppIcon name="check" :size="15" />
                  公开示例用例全部通过
                </template>
                <template v-else>公开示例用例部分未通过</template>
              </div>
              <div class="verdict-sub">
                试运行仅校验公开用例 · 0 LLM Token 消耗 · 不产生提交版本记录
              </div>
            </div>
            <div v-if="dryRunResult.sandbox_result" class="verdict-score">
              <div class="num">
                {{ dryRunResult.sandbox_result.passed_count }}/{{
                  dryRunResult.sandbox_result.total_count
                }}
              </div>
              <div class="lbl">{{ dryRunResult.sandbox_result.duration_ms }} ms</div>
            </div>
          </div>

          <!-- 2. 人机协同正式评审状态横幅 -->
          <template v-if="feedbackMode === 'review' && activeReportStatus">
            <!-- 教师退回修改意见置顶高亮卡 -->
            <div
              v-if="activeReportStatus === 'returned' && activeTeacherReview"
              class="teacher-review-card returned"
            >
              <div class="tr-head">
                <strong class="tr-head-title">
                  <AppIcon name="undo" :size="14" />
                  任课教师退回修改意见（{{ activeTeacherReview.teacher_display_name || "任课教师" }}）
                </strong>
                <span>{{ formatShortDateTime(activeTeacherReview.reviewed_at) }}</span>
              </div>
              <div class="tr-comment">{{ activeTeacherReview.teacher_comment }}</div>
            </div>

            <!-- 教师终审通过成绩与评语卡 -->
            <div
              v-if="activeReportStatus === 'correct'"
              class="teacher-review-card correct"
            >
              <div class="tr-head">
                <strong class="tr-head-title">
                  <AppIcon name="check" :size="14" />
                  教师终审已通过
                  <template v-if="activeFinalScore != null">
                    · 核定终审成绩 {{ activeFinalScore }} 分
                  </template>
                </strong>
                <span v-if="activeTeacherReview">
                  {{ formatShortDateTime(activeTeacherReview.reviewed_at) }}
                </span>
              </div>
              <div class="tr-comment">
                {{
                  activeTeacherReview?.teacher_comment ||
                  "任课教师已核定通过并计入班级排行榜，本题代码已归档锁定。"
                }}
              </div>
            </div>

            <!-- 协同状态主横幅 -->
            <div
              class="verdict-banner"
              :class="{
                'v-blue':
                  activeReportStatus === 'ai_reviewing' ||
                  activeReportStatus === 'pending_teacher',
                'v-red':
                  activeReportStatus === 'ai_rejected' || activeReportStatus === 'failed',
                'v-amber': activeReportStatus === 'returned',
                'v-green': activeReportStatus === 'correct',
              }"
            >
              <div>
                <div class="verdict-title">
                  <template v-if="activeReportStatus === 'ai_reviewing'">
                    AI 初审正在执行...
                  </template>
                  <template v-else-if="activeShortCircuited">
                    语法/编译静态检查未通过（0 Token 秒退）
                  </template>
                  <template v-else-if="activeSignatureGated">
                    入口函数签名不符（0 Token 秒退）
                  </template>
                  <template v-else-if="activeReportStatus === 'ai_rejected'">
                    AI 初审未达门槛，请按引导修改后重交
                  </template>
                  <template v-else-if="activeReportStatus === 'pending_teacher'">
                    AI 初审已达门槛，已自动流转教师待审队列
                  </template>
                  <template v-else-if="activeReportStatus === 'returned'">
                    教师已退回，请结合退回意见修改后重新提交
                  </template>
                  <template v-else-if="activeReportStatus === 'correct'">
                    恭喜！本题已获教师终审通过并上榜
                  </template>
                  <template v-else-if="activeReportStatus === 'superseded'">
                    该历史待审版本已被你的后续新版提交自动覆盖
                  </template>
                  <template v-else>评审过程出现异常，可稍后重新提交</template>
                </div>

                <div class="verdict-sub">
                  <span v-if="activeVersionNo != null">版本 v{{ activeVersionNo }} · </span>
                  <span v-if="assignment">
                    初审门槛 {{ assignment.ai_pass_threshold }} 分
                  </span>
                  <span v-if="activeLatencyMs != null">
                    · 耗时 {{ (activeLatencyMs / 1000).toFixed(1) }}s
                  </span>
                </div>
              </div>

              <div
                v-if="activeFinalScore != null || activeAiScore != null"
                class="verdict-score"
              >
                <div class="num">
                  {{
                    activeReportStatus === "correct" && activeFinalScore != null
                      ? activeFinalScore
                      : (activeAiScore ?? "—")
                  }}
                </div>
                <div class="lbl">
                  {{ activeReportStatus === "correct" ? "终审核定分" : "AI 初审分" }}
                </div>
              </div>
            </div>

            <!-- Rubric 分项得分卡 -->
            <div v-if="activeRubricScores.length > 0" class="rubric-score-grid">
              <div
                v-for="rs in activeRubricScores"
                :key="rs.item_id"
                class="rc-box"
                :title="rs.rationale"
              >
                <div class="rc-name">{{ rs.title }}</div>
                <div class="rc-val">
                  {{ rs.awarded_score }}
                  <span v-if="rs.max_score != null" class="rc-max">/ {{ rs.max_score }}</span>
                </div>
              </div>
            </div>
          </template>

          <!-- 静态签名错误明细（若有） -->
          <div
            v-if="activeStaticResult?.signature_mismatch && activeStaticResult.signature_error"
            class="sig-err-box"
          >
            <strong>签名校验提示：</strong>{{ activeStaticResult.signature_error }}
          </div>

          <!-- 3. 测试执行结果面板（公开用例明细 + 粗粒度隐藏边界测试状态） -->
          <div
            v-if="
              displayedPublicCases.length > 0 ||
              displayedPublicSummary ||
              hiddenStatusMeta ||
              displayedSandboxStderr
            "
            class="fb-section"
          >
            <div class="fb-sec-title">
              <span>沙箱测试执行结果</span>
              <span v-if="displayedSandboxStatus || displayedPublicSummary" class="fb-sec-meta">
                <template v-if="displayedSandboxStatus">
                  状态 {{ displayedSandboxStatus }}
                </template>
                <template v-if="displayedPublicSummary">
                  · 公开用例通过 {{ displayedPublicSummary.passed }}/{{
                    displayedPublicSummary.total
                  }}
                </template>
              </span>
            </div>

            <div v-if="displayedSandboxStderr" class="stderr-box">
              <div class="stderr-lbl">编译 / 运行错误输出 (stderr)：</div>
              <pre>{{ displayedSandboxStderr }}</pre>
            </div>

            <!-- 公开用例明细 -->
            <div
              v-for="tc in displayedPublicCases"
              :key="`pub-${tc.case_id}`"
              class="case-card"
              :class="{ failed: !tc.passed }"
            >
              <div class="cc-head">
                <span>
                  <strong>公开用例 {{ tc.case_id }}</strong>
                </span>
                <span class="ec-badge" :class="tc.passed ? 'b-green' : 'b-red'">
                  <AppIcon :name="tc.passed ? 'check' : 'x'" :size="12" />
                  {{ tc.passed ? "通过" : "未通过" }}
                </span>
              </div>
              <div class="cc-io">
                <div><span class="k">输入：</span>{{ formatJsonValue(tc.input) }}</div>
                <div>
                  <span class="k">期望：</span>{{ formatJsonValue(tc.expected) }}
                  <span class="sep">|</span>
                  <span class="k">实际：</span>
                  <strong>{{ formatJsonValue(tc.actual ?? null) }}</strong>
                </div>
                <div v-if="tc.error" class="cc-err">异常：{{ tc.error }}</div>
              </div>
            </div>

            <!-- 粗粒度隐藏测试状态（零隐藏 case_id、零逐条状态、零精确计数） -->
            <div v-if="hiddenStatusMeta" class="hidden-summary-strip">
              <span class="ec-badge" :class="hiddenStatusMeta.badgeClass">
                <AppIcon :name="hiddenStatusMeta.icon" :size="12" />
                {{ hiddenStatusMeta.label }}
              </span>
            </div>
          </div>

          <!-- 4. 可点击行级批注卡片列表（点击联动 Monaco revealLine） -->
          <div v-if="activeAnnotations.length > 0" class="fb-section">
            <div class="fb-sec-title">
              <span>逐行诊断与苏格拉底引导（{{ activeAnnotations.length }}）</span>
              <span class="fb-sec-meta">点击卡片跳转对应代码行</span>
            </div>

            <div
              v-for="ann in activeAnnotations"
              :key="ann.annotation_id"
              class="ann-card"
              :class="`sev-${ann.severity}`"
              @click="handleAnnotationCardClick(ann)"
            >
              <div class="ann-head">
                <div class="ann-title-group">
                  <span
                    class="ec-badge"
                    :class="
                      ann.severity === 'error'
                        ? 'b-red'
                        : ann.severity === 'warning'
                          ? 'b-amber'
                          : 'b-blue'
                    "
                  >
                    {{
                      ann.severity === "error"
                        ? "错误"
                        : ann.severity === "warning"
                          ? "警告"
                          : ann.severity === "hint"
                            ? "启发"
                            : "提示"
                    }}
                  </span>
                  <strong>{{ ann.title }}</strong>
                </div>
                <span class="jump-pill">
                  第
                  {{
                    ann.line_end > ann.line_start
                      ? `${ann.line_start}~${ann.line_end}`
                      : ann.line_start
                  }}
                  行 →
                </span>
              </div>

              <div class="ann-diag"><strong>客观诊断：</strong>{{ ann.diagnosis }}</div>
              <div class="ann-hint">
                <strong class="ann-hint-label">
                  <AppIcon name="lightbulb" :size="13" />
                  启发引导：
                </strong>{{ ann.socratic_hint }}
              </div>

              <div
                v-if="ann.minimal_fix && ann.minimal_fix.suggested_snippet"
                class="ann-fix"
              >
                <div class="fix-lbl">微修示意（≤3 行）：{{ ann.minimal_fix.rationale }}</div>
                <pre class="fix-code">{{ ann.minimal_fix.suggested_snippet }}</pre>
              </div>
            </div>
          </div>

          <!-- 5. AI 总结报告区（安全 Markdown 渲染） -->
          <div v-if="activeSummaryMarkdown" class="fb-section">
            <div class="fb-sec-title">
              <span>AI 综合评审总结</span>
            </div>
            <div
              class="summary-prose-card ec-markdown-prose"
              v-html="renderSafeMarkdown(activeSummaryMarkdown)"
            ></div>
          </div>

          <!-- 6. 历史提交切换列表 + 版本 Diff 触发 -->
          <div class="fb-section">
            <div class="fb-sec-title">
              <span>本题历史提交记录（{{ historyList.length }}）</span>
              <button
                v-if="historyList.length >= 2"
                type="button"
                class="ec-btn ec-btn-sm"
                @click="openHistoryDiff()"
              >
                任选两版 Diff 对比
              </button>
            </div>

            <div v-if="historyList.length === 0" class="hist-empty">
              暂无正式提交版本记录
            </div>

            <div v-else class="hist-table-wrap">
              <table class="hist-table">
                <thead>
                  <tr>
                    <th>版本</th>
                    <th>状态</th>
                    <th>得分</th>
                    <th>时间</th>
                    <th style="text-align: right">回看</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="(h, idx) in historyList"
                    :key="h.id"
                    :class="{ 'active-hist': viewingSubmissionId === h.id }"
                  >
                    <td class="ec-mono">
                      <strong>v{{ h.version_no }}</strong>
                      <span v-if="idx === 0" class="latest-dot">最新</span>
                    </td>
                    <td>
                      <span
                        class="ec-badge"
                        :class="getStudentStatusBadge(h.status).badgeClass"
                      >
                        <AppIcon
                          v-if="!h.short_circuited && !h.signature_gated"
                          :name="getStudentStatusBadge(h.status).icon"
                          :size="12"
                        />
                        <AppIcon v-else name="zap" :size="12" />
                        {{
                          h.short_circuited
                            ? "语法秒退"
                            : h.signature_gated
                              ? "签名秒退"
                              : getStudentStatusBadge(h.status).label
                        }}
                      </span>
                    </td>
                    <td class="num-cell">
                      <strong v-if="h.status === 'correct' && h.final_score != null">
                        {{ h.final_score }} 分
                      </strong>
                      <span v-else-if="h.ai_score != null">{{ h.ai_score }} 分</span>
                      <span v-else>—</span>
                    </td>
                    <td class="muted-time">{{ formatShortDateTime(h.created_at) }}</td>
                    <td style="text-align: right">
                      <button
                        v-if="h.status !== 'failed' && h.status !== 'ai_reviewing'"
                        type="button"
                        class="ec-btn ec-btn-ghost ec-btn-sm link-primary"
                        @click="handleInspectHistoryVersion(h)"
                      >
                        {{ viewingSubmissionId === h.id ? "当前查看" : "查看报告" }}
                      </button>
                      <span v-else class="muted-time">无报告</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </section>
    </main>

    <!-- 历史版本双栏 Monaco Diff 弹窗（严格释放模型防泄漏） -->
    <VersionDiffModal
      v-model="diffModalOpen"
      :title="assignment ? `${assignment.title} · 历史版本差异对比` : '历史版本差异对比'"
      :language="assignment?.language ?? 'python'"
      :base-submission-id="diffBaseId"
      :target-submission-id="diffTargetId"
      :versions="historyList"
      :theme="editorTheme"
    />

    <!-- 班级脱敏排行榜抽屉 -->
    <LeaderboardDrawer
      v-model="leaderboardOpen"
      :assignment-id="assignment?.id ?? null"
      :assignment-title="assignment?.title"
    />

    <!-- 题目题解区抽屉 -->
    <SolutionForumDrawer
      v-if="assignment"
      v-model="solutionDrawerOpen"
      :assignment-id="assignment.id"
      :assignment-title="assignment.title"
      :language="assignment.language"
      :default-code="editorCode"
    />

    <!-- 题目通过 / 未通过趣味贴纸互动弹窗 -->
    <MascotFeedbackPopup
      :visible="mascotPopup.visible"
      :kind="mascotPopup.kind"
      :title="mascotPopup.title"
      :subtitle="mascotPopup.subtitle"
      :score-badge="mascotPopup.scoreBadge"
      @close="mascotPopup.visible = false"
    />
  </div>
</template>

<style scoped>
.wb-shell {
  height: 100vh;
  display: flex;
  flex-direction: column;
  background-color: var(--bg-deep);
  background-image:
    linear-gradient(to right, rgba(108, 97, 138, 0.045) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(108, 97, 138, 0.045) 1px, transparent 1px);
  background-size: 32px 32px;
  overflow: hidden;
}

.wb-topbar {
  height: 50px;
  background: var(--topbar-bg);
  backdrop-filter: saturate(180%) blur(12px);
  border-bottom: 1.5px solid var(--border);
  padding: 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-shrink: 0;
  z-index: 20;
}

.wb-top-l {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.prob-switcher {
  width: 228px;
}

.nav-arrow {
  width: 29px;
  height: 29px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  border-radius: 7px;
  cursor: pointer;
  color: var(--text-2);
  display: grid;
  place-items: center;
  font-size: 13px;
  box-shadow: var(--shadow-xs);
  transition: background-color 0.14s, color 0.14s, border-color 0.14s;
}

.nav-arrow:hover:not(:disabled) {
  background: var(--subtle);
  border-color: #94a3b8;
  color: var(--text);
}

.nav-arrow:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.wb-top-c {
  display: flex;
  align-items: center;
  gap: 8px;
}

.kbd-hint {
  font-family: var(--mono);
  font-size: 10.8px;
  opacity: 0.78;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(15, 23, 42, 0.06);
}

.wb-top-r {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12.8px;
}

.draft-tip {
  font-size: 11.8px;
  color: var(--muted);
  white-space: nowrap;
  padding-right: 4px;
}

.wb-error-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 9px 16px;
  background: var(--red-soft);
  border-bottom: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 13px;
}

.wb-main {
  flex: 1;
  min-height: 0;
  padding: 10px;
  display: grid;
  grid-template-columns: minmax(290px, 29%) minmax(360px, 39%) minmax(330px, 32%);
  gap: 10px;
}

.wb-main.collapsed-left {
  grid-template-columns: minmax(420px, 56%) minmax(360px, 44%);
}

.wb-main.collapsed-right {
  grid-template-columns: minmax(340px, 38%) minmax(460px, 62%);
}

.wb-main.collapsed-both {
  grid-template-columns: 1fr;
}

/* 左栏：题面 */
.pane-problem {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: 13px;
  padding: 18px 18px 28px;
  overflow-y: auto;
  min-height: 0;
  box-shadow: var(--shadow-sm);
}

.prob-pane-head {
  padding-bottom: 13px;
  border-bottom: 1px solid var(--border-subtle);
  margin-bottom: 14px;
}

.prob-pane-head h2 {
  margin: 0 0 9px;
  font-size: 17.5px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.015em;
  line-height: 1.35;
}

.prob-tags {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.dl-inline {
  font-size: 12px;
  color: var(--muted);
}

.dl-inline.urgent {
  color: var(--amber-text);
  font-weight: 600;
}

.mode-spec-card {
  background: linear-gradient(180deg, var(--subtle-2) 0%, var(--primary-soft) 100%);
  border: 1px solid var(--primary-border);
  border-left: 3px solid var(--primary);
  border-radius: 9px;
  padding: 10px 13px;
  margin-bottom: 14px;
  font-size: 12.6px;
}

.ms-title {
  font-weight: 700;
  color: var(--text);
  margin-bottom: 4px;
}

.ms-body {
  color: var(--text-2);
  line-height: 1.62;
}

.sec-heading {
  font-size: 13px;
  font-weight: 700;
  color: var(--text);
  margin: 18px 0 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.sec-sub-note {
  font-size: 11.6px;
  font-weight: 500;
  color: var(--muted);
}

.example-card {
  background: var(--subtle-2);
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 10px 12px;
  margin-bottom: 9px;
}

.example-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12.4px;
  font-weight: 600;
  margin-bottom: 6px;
  color: var(--text);
}

.muted-id {
  font-size: 11.4px;
  color: var(--muted);
  font-weight: 400;
}

.example-io {
  font-family: var(--mono);
  font-size: 12.2px;
  line-height: 1.65;
  color: #1e293b;
  word-break: break-all;
}

.io-k {
  font-family: var(--sans);
  color: var(--muted);
  font-weight: 500;
}

.example-desc {
  font-family: var(--sans);
  font-size: 12px;
  color: var(--text-2);
  margin-top: 4px;
}

.rubric-spec-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.rubric-spec-item {
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 9px 12px;
  background: var(--subtle-2);
}

.rs-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12.8px;
  margin-bottom: 3px;
}

.rs-desc {
  font-size: 12px;
  color: var(--text-2);
  line-height: 1.55;
}

/* 中栏：暗色代码编辑器 */
.pane-editor {
  background: var(--ed-bg);
  border: 1px solid var(--ed-border);
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
  box-shadow: 0 4px 16px -4px rgba(15, 23, 42, 0.18);
}

.editor-toolbar {
  height: 40px;
  padding: 0 13px;
  background: var(--ed-bar);
  border-bottom: 1px solid var(--ed-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ed-text);
  font-size: 12.4px;
  flex-shrink: 0;
}

.ed-file-info {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  overflow: hidden;
}

.lang-tag {
  font-family: var(--mono);
  font-weight: 700;
  color: #c4b5e8;
  white-space: nowrap;
}

.file-tag {
  font-family: var(--mono);
  opacity: 0.92;
  white-space: nowrap;
}

.mode-mini {
  font-size: 11.4px;
  color: var(--ed-ln);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ed-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.ed-tool-btn {
  border: 1px solid transparent;
  background: rgba(148, 163, 184, 0.08);
  color: var(--ed-text);
  opacity: 0.86;
  height: 26px;
  padding: 0 8.5px;
  border-radius: 6px;
  font-size: 11.8px;
  cursor: pointer;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  transition: background-color 0.14s, opacity 0.14s;
}

.ed-tool-btn:hover:not(:disabled) {
  background: rgba(148, 163, 184, 0.22);
  opacity: 1;
}

.ed-tool-btn:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.lock-banner {
  padding: 7px 13px;
  font-size: 12.2px;
  font-weight: 500;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-shrink: 0;
}

.lock-banner.lb-correct {
  background: var(--green-soft);
  color: var(--green-text);
  border-bottom: 1px solid var(--green-border);
}

.lock-banner.lb-expired {
  background: var(--red-soft);
  color: var(--red-text);
  border-bottom: 1px solid var(--red-border);
}

.lock-banner.lb-snapshot {
  background: var(--amber-soft);
  color: var(--amber-text);
  border-bottom: 1px solid var(--amber-border);
}

.monaco-viewport {
  flex: 1;
  min-height: 0;
  position: relative;
}

.monaco-host {
  width: 100%;
  height: 100%;
}

/* 右栏：反馈面板 */
.pane-feedback {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: 13px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
  box-shadow: var(--shadow-sm);
}

.pipeline-box {
  padding: 12px 14px;
  background: var(--subtle-2);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}

.pipe-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 9px;
  flex-wrap: wrap;
}

.pipe-title {
  font-size: 12.6px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.01em;
}

.pipe-header-r {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.pipe-badges {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}

.pipe-collapse-btn {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  height: 24px;
  padding: 0 7px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface);
  color: var(--muted);
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.14s, color 0.14s, border-color 0.14s;
}

.pipe-collapse-btn:hover {
  background: var(--subtle);
  border-color: var(--border-strong);
  color: var(--text);
}

.pipe-steps-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 6px;
}

.pstep {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 5.5px 7px;
  border-radius: 7px;
  background: var(--surface);
  border: 1px solid var(--border);
  font-size: 11.6px;
  color: var(--muted);
  transition: all 0.2s ease;
}

.pstep .ps-dot {
  width: 17px;
  height: 17px;
  border-radius: 50%;
  background: var(--subtle);
  display: grid;
  place-items: center;
  font-size: 10.5px;
  font-weight: 700;
  flex-shrink: 0;
}

.pstep.ps-active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.pstep.ps-active .ps-dot {
  background: var(--primary);
  color: #ffffff;
  animation: ec-pulse-ring 1.6s cubic-bezier(0.24, 0, 0.38, 1) infinite;
}

.pstep.ps-done {
  border-color: rgba(16, 185, 129, 0.32);
  background: #fbfffe;
  color: var(--text);
}

.pstep.ps-done .ps-dot {
  background: var(--green-soft);
  color: var(--green-text);
}

.pstep.ps-error {
  border-color: var(--red-border);
  background: #fffafa;
  color: var(--red-text);
}

.pstep.ps-error .ps-dot {
  background: var(--red-soft);
  color: var(--red-text);
}

.pstep.ps-skipped {
  opacity: 0.55;
}

.ps-lbl {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pipe-msg {
  margin-top: 8px;
  font-size: 12px;
  color: var(--primary);
  font-weight: 500;
}

.feedback-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.empty-feedback {
  padding: 34px 18px;
  text-align: center;
  background: #fafbfd;
  border: 1px dashed var(--border-strong);
  border-radius: 11px;
  color: var(--muted);
  font-size: 13px;
  line-height: 1.65;
}

.ef-title {
  font-size: 14.5px;
  font-weight: 700;
  color: var(--text);
  margin-bottom: 6px;
}

.teacher-review-card {
  padding: 12px 14px;
  border-radius: 10px;
  font-size: 13px;
}

.teacher-review-card.returned {
  background: #fffdf5;
  border: 1px solid var(--amber-border);
  border-left: 4px solid var(--amber);
}

.teacher-review-card.correct {
  background: #f4fdf8;
  border: 1px solid var(--green-border);
  border-left: 4px solid var(--green);
}

.tr-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 5px;
  font-size: 12.5px;
  color: var(--text);
}

.tr-head span {
  color: var(--muted);
  font-size: 11.6px;
}

.tr-comment {
  color: var(--text);
  line-height: 1.62;
  white-space: pre-wrap;
}

.verdict-banner {
  padding: 13px 15px;
  border-radius: 11px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.verdict-banner.v-red {
  background: linear-gradient(135deg, #fef2f2 0%, #fff7f7 100%);
  border: 1px solid var(--red-border);
}

.verdict-banner.v-green {
  background: linear-gradient(135deg, #ecfdf5 0%, #f4fdf9 100%);
  border: 1px solid var(--green-border);
}

.verdict-banner.v-blue {
  background: linear-gradient(135deg, var(--primary-soft) 0%, var(--subtle-2) 100%);
  border: 1px solid var(--primary-border);
}

.verdict-banner.v-amber {
  background: linear-gradient(135deg, #fffbeb 0%, #fffdf4 100%);
  border: 1px solid var(--amber-border);
}

.verdict-title {
  font-size: 14.5px;
  font-weight: 700;
  margin-bottom: 3px;
}

.verdict-banner.v-red .verdict-title {
  color: var(--red-text);
}

.verdict-banner.v-green .verdict-title {
  color: var(--green-text);
}

.verdict-banner.v-blue .verdict-title {
  color: var(--primary);
}

.verdict-banner.v-amber .verdict-title {
  color: var(--amber-text);
}

.verdict-sub {
  font-size: 12.2px;
  color: var(--text-2);
}

.verdict-score {
  text-align: right;
  flex-shrink: 0;
}

.verdict-score .num {
  font-size: 26px;
  font-weight: 800;
  line-height: 1;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}

.verdict-score .lbl {
  font-size: 11.4px;
  color: var(--text-2);
  margin-top: 3px;
}

.rubric-score-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(92px, 1fr));
  gap: 8px;
}

.rc-box {
  background: #fafbfd;
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 8px 10px;
  text-align: center;
  transition: border-color 0.14s ease;
}

.rc-box:hover {
  border-color: var(--border-strong);
}

.rc-name {
  font-size: 11.6px;
  color: var(--muted);
  margin-bottom: 3px;
}

.rc-val {
  font-size: 14.5px;
  font-weight: 700;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.rc-max {
  font-size: 11.6px;
  font-weight: 400;
  color: var(--muted);
}

.sig-err-box {
  padding: 10px 12px;
  border-radius: 9px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.5px;
}

.fb-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.fb-sec-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.8px;
  font-weight: 700;
  color: var(--text);
}

.fb-sec-meta {
  font-size: 11.6px;
  font-weight: 500;
  color: var(--muted);
}

.stderr-box {
  background: #181c24;
  color: #fecaca;
  padding: 10px 12px;
  border-radius: 9px;
  font-size: 12px;
}

.stderr-lbl {
  font-weight: 600;
  color: #fca5a5;
  margin-bottom: 4px;
}

.stderr-box pre {
  margin: 0;
  font-family: var(--mono);
  white-space: pre-wrap;
  word-break: break-all;
}

.case-card {
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 10px 12px;
  background: var(--surface);
  font-size: 12.4px;
}

.case-card.failed {
  border-color: var(--red-border);
  background: #fffbfb;
}

.cc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}

.cc-io {
  font-family: var(--mono);
  font-size: 11.8px;
  background: #f8fafc;
  border: 1px solid var(--border-subtle);
  padding: 7px 10px;
  border-radius: 7px;
  line-height: 1.58;
  word-break: break-all;
}

.cc-io .k {
  font-family: var(--sans);
  color: var(--muted);
}

.cc-io .sep {
  margin: 0 6px;
  color: var(--border-strong);
}

.cc-err {
  color: var(--red-text);
  margin-top: 4px;
}

.hidden-case-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 11px;
  background: #fafbfd;
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: 12.2px;
}

.hc-left {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.redacted-pill {
  font-family: var(--mono);
  font-size: 11px;
  color: var(--muted);
  background: var(--subtle);
  padding: 1px 6px;
  border-radius: 4px;
}

.hc-err {
  color: var(--red-text);
  font-size: 12px;
}

.hidden-summary-strip {
  padding: 9px 12px;
  background: #fafbfd;
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: 12.4px;
  color: var(--text-2);
}

.ann-card {
  border: 1px solid var(--border);
  border-left: 3.5px solid var(--primary);
  border-radius: 10px;
  padding: 11px 13px;
  background: var(--surface);
  cursor: pointer;
  transition:
    border-color 0.15s ease,
    box-shadow 0.15s ease,
    transform 0.12s ease;
}

.ann-card.sev-error {
  border-left-color: var(--red);
}

.ann-card.sev-warning {
  border-left-color: var(--amber);
}

.ann-card:hover {
  border-color: var(--primary);
  box-shadow: 0 4px 12px -2px rgba(108, 97, 138, 0.16);
  transform: translateY(-1px);
}

.ann-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 13px;
}

.ann-title-group {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.jump-pill {
  font-size: 11.4px;
  font-weight: 600;
  color: var(--primary);
  background: var(--primary-soft);
  border: 1px solid rgba(37, 99, 235, 0.16);
  padding: 2px 8px;
  border-radius: 99px;
  white-space: nowrap;
  flex-shrink: 0;
}

.ann-diag {
  font-size: 12.6px;
  color: var(--text-2);
  line-height: 1.6;
  margin-bottom: 7px;
}

.ann-hint {
  font-size: 12.5px;
  color: #493f63;
  background: linear-gradient(180deg, #faf7fd 0%, #f3eff9 100%);
  border: 1px solid var(--primary-border);
  padding: 8px 11px;
  border-radius: 8px;
  line-height: 1.6;
}

.ann-fix {
  margin-top: 7px;
  background: #f8fafc;
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 8px 10px;
}

.fix-lbl {
  font-size: 11.6px;
  color: var(--muted);
  margin-bottom: 4px;
}

.fix-code {
  margin: 0;
  font-family: var(--mono);
  font-size: 12px;
  color: #0f172a;
  white-space: pre-wrap;
}

.summary-prose-card {
  padding: 12px 14px;
  background: #fafbfd;
  border: 1px solid var(--border);
  border-radius: 10px;
  font-size: 13px;
}

.hist-empty {
  padding: 18px;
  text-align: center;
  color: var(--muted);
  font-size: 12.4px;
  background: #fafbfd;
  border-radius: 8px;
}

.hist-table-wrap {
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
}

.hist-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.4px;
}

.hist-table th {
  text-align: left;
  padding: 8px 10px;
  background: #fafbfd;
  color: var(--muted);
  font-weight: 600;
  border-bottom: 1px solid var(--border);
}

.hist-table td {
  padding: 8.5px 10px;
  border-bottom: 1px solid var(--border-subtle);
}

.hist-table tr:last-child td {
  border-bottom: none;
}

.hist-table tr.active-hist td {
  background: var(--primary-soft);
}

.latest-dot {
  margin-left: 4px;
  font-family: var(--sans);
  font-size: 10.5px;
  color: var(--primary);
  font-weight: 600;
}

.muted-time {
  color: var(--muted);
  font-size: 11.6px;
}

.link-primary {
  color: var(--primary);
  font-weight: 600;
}

.left-pane-tabs {
  margin-top: 12px;
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  border-radius: 9px;
  background: var(--subtle);
  border: 1px solid var(--border-subtle);
}

.lp-tab {
  border: none;
  background: transparent;
  color: var(--text-2);
  border-radius: 7px;
  padding: 5px 11px;
  font-size: 12.4px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: all 0.14s ease;
}

.lp-tab:hover {
  color: var(--text);
}

.lp-tab.active {
  background: var(--surface);
  color: var(--primary);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.std-state-card {
  margin-top: 16px;
  padding: 26px 18px;
  border-radius: 11px;
  border: 1px dashed var(--border-strong);
  background: #fafbfd;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  color: var(--text-2);
  font-size: 13px;
}

.std-state-card p {
  margin: 0;
  color: var(--muted);
  line-height: 1.6;
}

.std-code-wrap {
  margin-top: 12px;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--ed-border);
  background: var(--ed-bg);
}

.std-code-head {
  padding: 8px 12px;
  background: var(--ed-bar);
  color: #cbd5e1;
  font-size: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.std-copy-btn {
  border: 1px solid rgba(148, 163, 184, 0.35);
  background: transparent;
  color: #e2e8f0;
  border-radius: 5px;
  padding: 2px 9px;
  font-size: 11.4px;
  cursor: pointer;
  transition: background-color 0.14s;
}

.std-copy-btn:hover {
  background: rgba(148, 163, 184, 0.2);
}

.std-code-pre {
  margin: 0;
  padding: 13px;
  color: #e5e7eb;
  font-family: var(--mono);
  font-size: 12.5px;
  line-height: 1.6;
  overflow-x: auto;
}

@media (max-width: 1140px) {
  .wb-shell {
    height: auto;
    overflow: visible;
  }
  .wb-main,
  .wb-main.collapsed-left,
  .wb-main.collapsed-right,
  .wb-main.collapsed-both {
    grid-template-columns: 1fr;
  }
  .pane-editor {
    height: 460px;
  }
}
</style>
