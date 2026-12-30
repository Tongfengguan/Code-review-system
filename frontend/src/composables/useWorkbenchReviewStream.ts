import { computed, onBeforeUnmount, ref, shallowRef, type ComputedRef, type Ref } from "vue";
import { ElMessage } from "element-plus";
import type {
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
  SubmissionStatus,
  TeacherReviewSummaryDTO,
} from "@/types/api";
import type { AppIconName } from "@/components/AppIcon.vue";
import type { MascotPopupKind } from "@/components/MascotFeedbackPopup.vue";
import { dryRunAssignmentApi, getStudentSubmissionReportApi } from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { isAbortError, streamSubmissionReview } from "@/api/sseClient";
import { getApiErrorMessage } from "@/utils/browser";
import { isStaticAnalysisResult, isStudentSandboxSummary } from "@/utils/evidence";

export type StepVisualState = "pending" | "active" | "done" | "skipped" | "error";

export interface PipelineStepUI {
  key: Exclude<PipelineStepName, "done">;
  label: string;
  state: StepVisualState;
}

export interface UseWorkbenchReviewStreamOptions {
  assignment: Ref<StudentAssignmentDetailResponse | null>;
  currentFilename: ComputedRef<string>;
  getSourceCode: () => string;
  syncAnnotations: (anns: CodeAnnotation[]) => void;
  clearAnnotations: () => void;
  onExpandFeedback: () => void;
  onTriggerMascot: (
    kind: MascotPopupKind,
    title: string,
    subtitle: string,
    scoreBadge?: string
  ) => void;
  onRefreshHistory: (assignmentId: string) => Promise<void>;
  onConflictReload: () => void;
}

const STEP_ORDER: Array<Exclude<PipelineStepName, "done">> = [
  "pre_check",
  "sandbox_test",
  "ai_review",
  "guardrail",
];

const STEP_LABELS: Record<Exclude<PipelineStepName, "done">, string> = {
  pre_check: "1. 静态取证",
  sandbox_test: "2. 沙箱实测",
  ai_review: "3. AI 评审",
  guardrail: "4. 防泄露校验",
};

export function useWorkbenchReviewStream(options: UseWorkbenchReviewStreamOptions) {
  const isDryRunning = ref<boolean>(false);
  const dryRunResult = shallowRef<DryRunResponse | null>(null);
  const feedbackMode = ref<"none" | "dry_run" | "review">("none");

  const isStreaming = ref<boolean>(false);
  let activeAbortController: AbortController | null = null;
  let dryRunAbortController: AbortController | null = null;
  let streamSeq = 0;
  let dryRunSeq = 0;
  let abortSyncTimers: number[] = [];
  const streamProgressMsg = ref<string>("");
  const currentPipelineStep = ref<PipelineStepName | null>(null);
  const streamGuardrailNotice = ref<SSEGuardrailPayload | null>(null);

  function clearAbortSyncTimers(): void {
    for (const tid of abortSyncTimers) {
      window.clearTimeout(tid);
    }
    abortSyncTimers = [];
  }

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

  const pipelineSteps = computed<PipelineStepUI[]>(() => {
    if (feedbackMode.value === "dry_run" && dryRunResult.value) {
      const sc = dryRunResult.value.short_circuited || dryRunResult.value.signature_gated;
      return [
        { key: "pre_check", label: STEP_LABELS.pre_check, state: sc ? "error" : "done" },
        { key: "sandbox_test", label: STEP_LABELS.sandbox_test, state: sc ? "skipped" : "done" },
        { key: "ai_review", label: STEP_LABELS.ai_review, state: "skipped" },
        { key: "guardrail", label: STEP_LABELS.guardrail, state: "skipped" },
      ];
    }

    if (isStreaming.value) {
      const activeIdx = currentPipelineStep.value
        ? currentPipelineStep.value === "done"
          ? 4
          : STEP_ORDER.indexOf(currentPipelineStep.value)
        : 0;
      return STEP_ORDER.map((key, idx) => ({
        key,
        label: STEP_LABELS[key],
        state: idx < activeIdx ? "done" : idx === activeIdx ? "active" : "pending",
      }));
    }

    if (feedbackMode.value === "review" && activeReportStatus.value) {
      if (activeShortCircuited.value || activeSignatureGated.value) {
        return STEP_ORDER.map((key, idx) => ({
          key,
          label: STEP_LABELS[key],
          state: idx === 0 ? "done" : "skipped",
        }));
      }
      return STEP_ORDER.map((key) => ({
        key,
        label: STEP_LABELS[key],
        state: activeReportStatus.value === "failed" ? "error" : "done",
      }));
    }

    return STEP_ORDER.map((key) => ({
      key,
      label: STEP_LABELS[key],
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

  const hiddenStatusMeta = computed<{
    label: string;
    icon: AppIconName;
    badgeClass: string;
  } | null>(() => {
    const st =
      activeHiddenTestStatus.value ?? activeSandboxSummary.value?.hidden_test_status ?? null;
    if (!st || st === "not_configured" || st === "not_evaluated") return null;
    if (st === "all_passed") {
      return { label: "隐藏边界测试：全部通过", icon: "check", badgeClass: "b-green" };
    }
    return {
      label: "隐藏边界测试：未全部通过（请继续排查极端边界条件）",
      icon: "x",
      badgeClass: "b-amber",
    };
  });

  const displayedSandboxStatus = computed<string | null>(() =>
    feedbackMode.value === "dry_run"
      ? (dryRunResult.value?.sandbox_result?.status ?? null)
      : (activeSandboxSummary.value?.status ?? null)
  );

  const displayedSandboxStderr = computed<string>(() =>
    feedbackMode.value === "dry_run"
      ? (dryRunResult.value?.sandbox_result?.stderr ?? "")
      : (activeSandboxSummary.value?.stderr ?? "")
  );

  const displayedPublicSummary = computed<{ passed: number; total: number } | null>(() => {
    if (feedbackMode.value === "dry_run" && dryRunResult.value?.sandbox_result) {
      return {
        passed: dryRunResult.value.sandbox_result.public_passed,
        total: dryRunResult.value.sandbox_result.public_total,
      };
    }
    if (activePublicCounts.value) return activePublicCounts.value;
    if (activeSandboxSummary.value) {
      return {
        passed: activeSandboxSummary.value.public_passed,
        total: activeSandboxSummary.value.public_total,
      };
    }
    return null;
  });

  function applyReportToFeedbackState(report: StudentReviewReportDetailResponse): void {
    feedbackMode.value = "review";
    streamProgressMsg.value = "";
    currentPipelineStep.value = null;
    streamGuardrailNotice.value = null;
    activeReportStatus.value = report.status;
    activeVersionNo.value = report.version_no;
    activeAiScore.value = report.ai_score;
    activeFinalScore.value =
      report.teacher_review?.final_score ?? options.assignment.value?.my_final_score ?? null;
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
    options.syncAnnotations(report.annotations);
  }

  function resetFeedbackState(): void {
    clearAbortSyncTimers();
    feedbackMode.value = "none";
    dryRunResult.value = null;
    streamProgressMsg.value = "";
    currentPipelineStep.value = null;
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
    options.clearAnnotations();
  }

  function abortPendingDryRun(): void {
    dryRunSeq += 1;
    if (dryRunAbortController) {
      dryRunAbortController.abort();
      dryRunAbortController = null;
    }
    isDryRunning.value = false;
  }

  async function handleDryRun(canDryRun: boolean): Promise<void> {
    const asg = options.assignment.value;
    if (!asg || !canDryRun) return;
    const source = options.getSourceCode();
    if (!source.trim()) {
      ElMessage.warning("请先编写代码后再试运行");
      return;
    }

    abortPendingDryRun();
    const myDrySeq = ++dryRunSeq;
    const startedAssignmentId = asg.id;
    const dryCtrl = new AbortController();
    dryRunAbortController = dryCtrl;

    isDryRunning.value = true;
    clearAbortSyncTimers();
    dryRunResult.value = null;
    streamProgressMsg.value = "";
    currentPipelineStep.value = null;
    streamGuardrailNotice.value = null;
    activeShortCircuited.value = false;
    activeSignatureGated.value = false;
    options.onExpandFeedback();
    try {
      const res = await dryRunAssignmentApi(
        startedAssignmentId,
        {
          filename: options.currentFilename.value,
          source_code: source,
        },
        dryCtrl.signal
      );
      if (myDrySeq !== dryRunSeq || options.assignment.value?.id !== startedAssignmentId) {
        return;
      }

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

      if (res.static_check.issues.length > 0) {
        const staticAnns: CodeAnnotation[] = res.static_check.issues.map((iss, idx) => {
          const isBlocking = iss.severity === "error" || res.short_circuited || res.signature_gated;
          return {
            annotation_id: `dryrun-static-${idx}`,
            line_start: Math.max(1, iss.line || 1),
            line_end: Math.max(1, iss.end_line || iss.line || 1),
            col_start: Math.max(1, iss.col || 1),
            col_end: iss.end_col || 0,
            severity:
              iss.severity === "error"
                ? "error"
                : iss.severity === "warning"
                  ? "warning"
                  : "info",
            category: isBlocking ? "runtime" : "style",
            rubric_item_id: "",
            evidence_source: iss.source,
            title: `${iss.source.toUpperCase()} ${iss.code}`,
            diagnosis: iss.message,
            socratic_hint: isBlocking
              ? "请先修复该处语法、类型或签名错误后再正式提交。"
              : "代码风格建议（不影响用例运行结果，建议按规范整理格式）。",
          };
        });
        activeAnnotations.value = staticAnns;
        options.syncAnnotations(staticAnns);
      } else {
        activeAnnotations.value = [];
        options.clearAnnotations();
      }

      if (res.short_circuited || res.signature_gated) {
        ElMessage.warning("静态检查检出语法或入口签名问题（0 AI 消耗）");
        options.onTriggerMascot(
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
        options.onTriggerMascot(
          "pass",
          "公开用例全部通过！",
          "太棒啦！快点击顶部提交 AI 初审冲刺高分吧~",
          `${res.sandbox_result.passed_count}/${res.sandbox_result.total_count} 通过`
        );
      } else {
        ElMessage.info("公开用例试运行完成，请查看右侧输出明细");
        options.onTriggerMascot(
          "reject",
          "达咩！公开用例还没全过",
          "看看右侧预期与实际输出差异，修好再来挑战~",
          res.sandbox_result
            ? `${res.sandbox_result.passed_count}/${res.sandbox_result.total_count} 通过`
            : "未通过"
        );
      }
    } catch (err: unknown) {
      if (isAbortError(err) || dryCtrl.signal.aborted || myDrySeq !== dryRunSeq) {
        return;
      }
      ElMessage.error(getApiErrorMessage(err, "试运行请求失败，请检查沙箱与后端状态"));
    } finally {
      if (dryRunAbortController === dryCtrl) {
        dryRunAbortController = null;
      }
      if (myDrySeq === dryRunSeq) {
        isDryRunning.value = false;
      }
    }
  }

  async function handleSubmitStreamReview(canSubmit: boolean): Promise<void> {
    const asg = options.assignment.value;
    if (!asg || !canSubmit) return;
    const source = options.getSourceCode();
    if (!source.trim()) {
      ElMessage.warning("提交代码不能为空");
      return;
    }

    abortPendingDryRun();
    const myStreamSeq = ++streamSeq;
    const startedAssignmentId = asg.id;

    options.onExpandFeedback();
    resetFeedbackState();
    isStreaming.value = true;
    feedbackMode.value = "review";
    currentPipelineStep.value = "pre_check";
    streamProgressMsg.value = "正在启动 4 步确定性代码初审流水线...";
    activeReportStatus.value = "ai_reviewing";

    const abortController = new AbortController();
    activeAbortController = abortController;
    let finishedSubmissionId: string | null = null;
    let streamHadError = false;
    let receivedTerminalEvent = false;
    const isStillCurrent = (): boolean =>
      myStreamSeq === streamSeq && options.assignment.value?.id === startedAssignmentId;

    try {
      await streamSubmissionReview(
        startedAssignmentId,
        { filename: options.currentFilename.value, source_code: source },
        {
          onStageProgress: (ev) => {
            if (!isStillCurrent()) return;
            currentPipelineStep.value = ev.step_name;
            streamProgressMsg.value = ev.payload.message;
            if (ev.payload.version_no != null) activeVersionNo.value = ev.payload.version_no;
            if (ev.payload.submission_id) finishedSubmissionId = ev.payload.submission_id;
          },
          onToolResult: (ev) => {
            if (!isStillCurrent()) return;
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
            if (!isStillCurrent()) return;
            currentPipelineStep.value = "guardrail";
            streamGuardrailNotice.value = ev.payload;
          },
          onAnnotation: (ev) => {
            if (!isStillCurrent()) return;
            if (currentPipelineStep.value !== "guardrail" && currentPipelineStep.value !== "done") {
              currentPipelineStep.value = "ai_review";
            }
            activeAnnotations.value = [...activeAnnotations.value, ev.payload.annotation];
            options.syncAnnotations(activeAnnotations.value);
          },
          onSummaryChunk: (ev) => {
            if (!isStillCurrent()) return;
            if (currentPipelineStep.value !== "guardrail" && currentPipelineStep.value !== "done") {
              currentPipelineStep.value = "ai_review";
            }
            activeSummaryMarkdown.value += ev.payload.chunk;
          },
          onDone: (ev) => {
            if (!isStillCurrent()) return;
            receivedTerminalEvent = true;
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

            if (options.assignment.value) {
              options.assignment.value = {
                ...options.assignment.value,
                my_latest_status: ev.payload.status,
                my_latest_ai_score: ev.payload.overall_score,
              };
            }

            const isPubTrain = Boolean(options.assignment.value?.is_public_training);
            if (isPubTrain) {
              if (ev.payload.status === "correct") {
                ElMessage.success("AC · 全部测试用例通过！本题已直接判定通过（免教师核验）");
                options.onTriggerMascot(
                  "pass",
                  "AC！全部样例通过！",
                  "公开日常训练直接通过，已自动解锁参考答案与题解区~",
                  "AC"
                );
              } else if (ev.payload.status === "failed") {
                ElMessage.error("沙箱评测暂时异常，请稍后重试");
              } else {
                ElMessage.warning("WA · 存在未通过的测试用例，请排查后重试");
                options.onTriggerMascot(
                  "reject",
                  "WA！未通过全部样例",
                  "查看右侧输出或展开下方「自定义输入自测」排查边界吧~",
                  "WA"
                );
              }
            } else if (ev.payload.passed_ai_gate) {
              if (ev.payload.status === "ai_passed") {
                ElMessage.success(
                  `本题 AI 初审达标（${ev.payload.overall_score} 分）！套题自动取本题历次最高分，完成全套后可整组提交`
                );
                options.onTriggerMascot(
                  "pass",
                  "本题 AI 达标啦！",
                  "已记录本题达标成绩（自动取历史最高分），完成套题所有题后即可整组提交~",
                  `${ev.payload.overall_score} 分`
                );
              } else {
                ElMessage.success(
                  `AI 初审达标（${ev.payload.overall_score} 分），已自动流转至教师终审队列`
                );
                options.onTriggerMascot(
                  "pass",
                  "AI 初审过关啦！",
                  "成绩达标，已自动流转至任课教师终审队列~",
                  `${ev.payload.overall_score} 分`
                );
              }
            } else if (ev.payload.short_circuited || ev.payload.signature_gated) {
              ElMessage.warning("命中语法或签名门控，0 Token 秒级返回诊断");
              options.onTriggerMascot(
                "reject",
                "达咩！静态门控未通过",
                "先修复右侧语法或入口函数签名问题再提交哦~",
                "0 Token 秒退"
              );
            } else {
              ElMessage.info("AI 初审完成，请根据行级启发引导修改后重新提交");
              options.onTriggerMascot(
                "reject",
                "达咩！这次还没过关",
                "参考右侧 AI 的启发提示改改代码，马上就能过~",
                `${ev.payload.overall_score} 分`
              );
            }
          },
          onError: (ev) => {
            if (!isStillCurrent()) return;
            receivedTerminalEvent = true;
            streamHadError = true;
            activeReportStatus.value = "failed";
            streamProgressMsg.value = ev.payload.message;
            if (options.assignment.value && !options.assignment.value.is_locked_correct) {
              options.assignment.value = {
                ...options.assignment.value,
                my_latest_status: "failed",
              };
            }
            ElMessage.error(`评审中断：${ev.payload.message}`);
            options.onTriggerMascot(
              "reject",
              "达咩！评审过程意外中断",
              ev.payload.message || "请检查代码或稍后重新提交~"
            );
          },
        },
        abortController.signal
      );

      if (!isStillCurrent()) {
        return;
      }

      if (!receivedTerminalEvent && !abortController.signal.aborted) {
        streamHadError = true;
        activeReportStatus.value = "failed";
        streamProgressMsg.value = "流式评审连接意外中断，未收到终态结果，请稍后刷新或重新提交";
        if (options.assignment.value && !options.assignment.value.is_locked_correct) {
          options.assignment.value = {
            ...options.assignment.value,
            my_latest_status: "failed",
          };
        }
        ElMessage.error(streamProgressMsg.value);
        options.onTriggerMascot(
          "reject",
          "连接意外中断",
          "未收到评审终态结果，已自动刷新提交记录，请稍后重试~"
        );
      }

      if (options.assignment.value && options.assignment.value.id === startedAssignmentId) {
        await options.onRefreshHistory(startedAssignmentId);
        if (!isStillCurrent()) return;
        if (finishedSubmissionId && !streamHadError) {
          try {
            const fullReport = await getStudentSubmissionReportApi(finishedSubmissionId);
            if (!isStillCurrent()) return;
            applyReportToFeedbackState(fullReport);
          } catch {
            // 保持已通过 SSE 收集的实时结果
          }
        }
      }
    } catch (err: unknown) {
      // 切题或已启动新提交时，旧请求中止绝对不可污染当前题目/新会话状态（C-02）
      if (options.assignment.value?.id !== startedAssignmentId || myStreamSeq !== streamSeq) {
        return;
      }
      if (isAbortError(err) || abortController.signal.aborted) {
        activeReportStatus.value = "failed";
        streamProgressMsg.value = "已手动中止本次 AI 初审";
        if (
          options.assignment.value &&
          !options.assignment.value.is_locked_correct &&
          options.assignment.value.my_latest_status === "ai_reviewing"
        ) {
          options.assignment.value = {
            ...options.assignment.value,
            my_latest_status: "failed",
          };
        }
        const targetId = startedAssignmentId;
        const syncAfterAbort = async (remainingDelays: number[]): Promise<void> => {
          if (options.assignment.value?.id !== targetId || isStreaming.value) return;
          try {
            await options.onRefreshHistory(targetId);
          } catch {
            // ignore
          }
          if (
            options.assignment.value?.id === targetId &&
            options.assignment.value.my_latest_status === "ai_reviewing" &&
            remainingDelays.length > 0
          ) {
            const [nextDelay, ...rest] = remainingDelays;
            const tid = window.setTimeout(() => {
              void syncAfterAbort(rest);
            }, nextDelay);
            abortSyncTimers.push(tid);
          }
        };
        const tid = window.setTimeout(() => {
          void syncAfterAbort([650, 1200]);
        }, 350);
        abortSyncTimers.push(tid);
        return;
      }

      activeReportStatus.value = "failed";
      if (err instanceof ApiHttpError) {
        if (err.status === 409) {
          ElMessage.warning(`提交冲突 (409)：${err.detail}`);
          options.onConflictReload();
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
      if (activeAbortController === abortController) {
        activeAbortController = null;
      }
      if (myStreamSeq === streamSeq) {
        isStreaming.value = false;
      }
    }
  }

  function handleAbortReview(silent = false): void {
    abortPendingDryRun();
    if (activeAbortController) {
      activeAbortController.abort();
      activeAbortController = null;
    }
    if (silent) {
      // 切题/卸载引起的静默中止递增 streamSeq，防止旧流式 catch 回写新题目状态
      streamSeq += 1;
    }
    isStreaming.value = false;
    if (!silent) {
      ElMessage.info("已中止本次 AI 初审连接");
    }
  }

  onBeforeUnmount(() => {
    clearAbortSyncTimers();
    handleAbortReview(true);
  });

  return {
    isDryRunning,
    dryRunResult,
    feedbackMode,
    isStreaming,
    streamProgressMsg,
    streamGuardrailNotice,
    activeReportStatus,
    activeVersionNo,
    activeAiScore,
    activeFinalScore,
    activeRubricScores,
    activeAnnotations,
    activeSummaryMarkdown,
    activeStaticResult,
    activeShortCircuited,
    activeSignatureGated,
    activeIsDegraded,
    activeGuardrailAudit,
    activeTeacherReview,
    activeLatencyMs,
    pipelineSteps,
    displayedPublicCases,
    hiddenStatusMeta,
    displayedSandboxStatus,
    displayedSandboxStderr,
    displayedPublicSummary,
    applyReportToFeedbackState,
    resetFeedbackState,
    handleDryRun,
    handleSubmitStreamReview,
    handleAbortReview,
  };
}
