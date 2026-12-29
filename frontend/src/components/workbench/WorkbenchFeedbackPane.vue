<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type {
  CodeAnnotation,
  DryRunResponse,
  GuardrailAudit,
  PublicCaseExecutionResult,
  RubricItemScore,
  SSEGuardrailPayload,
  StaticAnalysisResult,
  StudentAssignmentDetailResponse,
  SubmissionHistoryItemResponse,
  SubmissionStatus,
  TeacherReviewSummaryDTO,
} from "@/types/api";
import type { PipelineStepUI } from "@/composables/useWorkbenchReviewStream";
import AppIcon, { type AppIconName } from "@/components/AppIcon.vue";
import AnnotationCard from "@/components/review/AnnotationCard.vue";
import SandboxCaseCard from "@/components/review/SandboxCaseCard.vue";
import { formatShortDateTime, getStudentStatusBadge } from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";

type FeedbackTabKey = "diag" | "tests" | "hist";

const props = defineProps<{
  loadingReport: boolean;
  assignment: StudentAssignmentDetailResponse | null;
  historyList: SubmissionHistoryItemResponse[];
  viewingSubmissionId: string | null;
  feedbackMode: "none" | "dry_run" | "review";
  isStreaming: boolean;
  streamProgressMsg: string;
  streamGuardrailNotice: SSEGuardrailPayload | null;
  dryRunResult: DryRunResponse | null;
  activeReportStatus: SubmissionStatus | null;
  activeVersionNo: number | null;
  activeAiScore: number | null;
  activeFinalScore: number | null;
  activeRubricScores: RubricItemScore[];
  activeAnnotations: CodeAnnotation[];
  activeSummaryMarkdown: string;
  activeStaticResult: StaticAnalysisResult | null;
  activeShortCircuited: boolean;
  activeSignatureGated: boolean;
  activeIsDegraded: boolean;
  activeGuardrailAudit: GuardrailAudit | null;
  activeTeacherReview: TeacherReviewSummaryDTO | null;
  activeLatencyMs: number | null;
  pipelineSteps: PipelineStepUI[];
  displayedPublicCases: PublicCaseExecutionResult[];
  hiddenStatusMeta: { label: string; icon: AppIconName; badgeClass: string } | null;
  displayedSandboxStatus: string | null;
  displayedSandboxStderr: string;
  displayedPublicSummary: { passed: number; total: number } | null;
}>();

const emit = defineEmits<{
  (e: "collapse"): void;
  (e: "jump-line", lineNo: number): void;
  (e: "inspect-history", item: SubmissionHistoryItemResponse): void;
  (e: "open-diff"): void;
}>();

const activeTab = ref<FeedbackTabKey>("diag");
const pipelineExpanded = ref<boolean>(false);

const isPublicTraining = computed<boolean>(() => Boolean(props.assignment?.is_public_training));

// 试运行时自动切到「测试点」直达用例结果，正式评审开始/切回时回到「AI 诊断」
watch(
  () => props.feedbackMode,
  (mode) => {
    if (mode === "dry_run") {
      activeTab.value = "tests";
    } else if (mode === "review") {
      activeTab.value = "diag";
    }
  }
);

watch(
  () => props.isStreaming,
  (streaming) => {
    if (streaming) {
      pipelineExpanded.value = true;
    }
  }
);

const visiblePipelineSteps = computed<PipelineStepUI[]>(() => {
  if (!isPublicTraining.value) {
    return props.pipelineSteps.map((s) => ({
      ...s,
      label:
        s.key === "pre_check"
          ? "1.静态"
          : s.key === "sandbox_test"
            ? "2.沙箱"
            : s.key === "ai_review"
              ? "3.评审"
              : "4.防泄露",
    }));
  }
  return props.pipelineSteps
    .filter((s) => s.key === "pre_check" || s.key === "sandbox_test")
    .map((s) => ({
      ...s,
      label: s.key === "pre_check" ? "1. 静态检查" : "2. 样例判定 (AC/WA)",
    }));
});

const pipelineSummaryText = computed<string>(() => {
  if (props.isStreaming) {
    return props.streamProgressMsg || "正在执行 4 步确定性评审流水线...";
  }
  if (props.feedbackMode === "dry_run") {
    return "0 Token 公开用例试运行已完成";
  }
  if (props.activeShortCircuited || props.activeSignatureGated) {
    return "前置静态/签名拦截（0 Token 秒退）";
  }
  if (props.activeIsDegraded) {
    return "已触发确定性降级报告";
  }
  if (props.feedbackMode === "review") {
    const latency =
      props.activeLatencyMs != null ? ` · ${(props.activeLatencyMs / 1000).toFixed(1)}s` : "";
    const guardText =
      props.streamGuardrailNotice?.action === "safe_template_fallback" ||
      props.activeGuardrailAudit?.fallback_applied
        ? " · 安全引导模板"
        : props.streamGuardrailNotice?.action === "retry_once" ||
            props.activeGuardrailAudit?.retried_once
          ? " · 护栏启发校准"
          : " · 护栏通过";
    return isPublicTraining.value
      ? `沙箱全量判题完成${latency}`
      : `4 步评审已完成${latency}${guardText}`;
  }
  return isPublicTraining.value ? "公开训练 · 沙箱判题 (AC/WA)" : "4 步确定性评审流水线";
});

interface GateCheckItem {
  key: string;
  label: string;
  ok: boolean;
  detail: string;
}

const aiGateChecklist = computed<GateCheckItem[]>(() => {
  if (
    isPublicTraining.value ||
    props.feedbackMode !== "review" ||
    !props.activeReportStatus ||
    props.activeReportStatus === "ai_reviewing" ||
    !props.assignment
  ) {
    return [];
  }
  const staticOk = !props.activeShortCircuited && !props.activeSignatureGated;
  const pubSum = props.displayedPublicSummary;
  const pubOk = pubSum ? pubSum.total > 0 && pubSum.passed === pubSum.total : staticOk;
  const hidMeta = props.hiddenStatusMeta;
  const hidOk = !hidMeta || hidMeta.badgeClass === "b-green";
  const threshold = props.assignment.ai_pass_threshold;
  const scoreVal = props.activeAiScore;
  const scoreOk = scoreVal !== null && scoreVal >= threshold && !props.activeIsDegraded;

  const list: GateCheckItem[] = [
    { key: "static", label: "静态", ok: staticOk, detail: staticOk ? "通过" : "未过" },
    {
      key: "public",
      label: "公开",
      ok: pubOk,
      detail: pubSum ? `${pubSum.passed}/${pubSum.total}` : "未跑",
    },
  ];
  if (hidMeta) {
    list.push({
      key: "hidden",
      label: "隐藏",
      ok: hidOk,
      detail: hidOk ? "全过" : "未全过",
    });
  }
  list.push({
    key: "score",
    label: "AI",
    ok: scoreOk,
    detail: props.activeIsDegraded
      ? "降级"
      : scoreVal != null
        ? `${scoreVal}/${threshold}`
        : "—",
  });
  return list;
});

const aiRejectHeadline = computed<string>(() => {
  if (props.activeShortCircuited) return "语法/编译静态检查未通过（0 Token 秒退）";
  if (props.activeSignatureGated) return "入口函数签名不符（0 Token 秒退）";
  const pubSum = props.displayedPublicSummary;
  const pubFailed = Boolean(pubSum && pubSum.passed < pubSum.total);
  const hidFailed = Boolean(
    props.hiddenStatusMeta && props.hiddenStatusMeta.badgeClass !== "b-green"
  );
  const scoreReached =
    props.assignment &&
    props.activeAiScore != null &&
    props.activeAiScore >= props.assignment.ai_pass_threshold;

  if ((pubFailed || hidFailed) && scoreReached) {
    return "测试用例未全量通过（需 100% 通过方可过审）";
  }
  if (pubFailed || hidFailed) {
    return "测试用例未全量通过且 AI 建议分未达标";
  }
  return "AI 建议分未达初审门槛，请参考下方启发引导修改";
});

const testsTabBadge = computed<string>(() => {
  if (props.displayedPublicSummary) {
    return `${props.displayedPublicSummary.passed}/${props.displayedPublicSummary.total}`;
  }
  return String(props.displayedPublicCases.length);
});
</script>

<template>
  <section v-loading="loadingReport" class="pane-feedback">
    <!-- 顶部 40px 统一 Tab 头（AI 诊断 / 测试点 / 历史） -->
    <div class="fb-pane-head">
      <div class="fb-tabs" role="tablist">
        <button
          type="button"
          class="fb-tab"
          :class="{ active: activeTab === 'diag' }"
          @click="activeTab = 'diag'"
        >
          <span>{{ isPublicTraining ? "判题结果" : "AI 诊断" }}</span>
          <span v-if="activeAnnotations.length > 0" class="fb-cnt">
            {{ activeAnnotations.length }}
          </span>
        </button>

        <button
          type="button"
          class="fb-tab"
          :class="{ active: activeTab === 'tests' }"
          @click="activeTab = 'tests'"
        >
          <span>测试点</span>
          <span
            v-if="displayedPublicSummary || displayedPublicCases.length > 0"
            class="fb-cnt"
          >
            {{ testsTabBadge }}
          </span>
        </button>

        <button
          type="button"
          class="fb-tab"
          :class="{ active: activeTab === 'hist' }"
          @click="activeTab = 'hist'"
        >
          <span>历史</span>
          <span v-if="historyList.length > 0" class="fb-cnt">{{ historyList.length }}</span>
        </button>
      </div>

      <button
        type="button"
        class="pane-collapse-btn"
        title="收起 AI 测评与反馈面板"
        @click="emit('collapse')"
      >
        <AppIcon name="chevron-right" :size="13" />
      </button>
    </div>

    <!-- 紧凑可折叠 4 步流水线状态条（minmax(0,1fr) 彻底杜绝右侧裁切） -->
    <div class="pipe-compact">
      <div
        class="pipe-summary-row"
        role="button"
        tabindex="0"
        @click="pipelineExpanded = !pipelineExpanded"
      >
        <span class="pipe-sum-text">
          <AppIcon
            :name="isStreaming ? 'ellipsis' : feedbackMode === 'none' ? 'dot' : 'check'"
            :size="12"
            :class="isStreaming ? 'ico-purple' : feedbackMode === 'none' ? 'ico-muted' : 'ico-green'"
          />
          <span>{{ pipelineSummaryText }}</span>
        </span>
        <span class="pipe-toggle-lbl">
          {{ pipelineExpanded ? "收起 ▴" : "步骤 ▾" }}
        </span>
      </div>

      <div
        v-if="pipelineExpanded || isStreaming"
        class="pipe-steps-grid"
        :class="{ 'two-steps': isPublicTraining }"
      >
        <div
          v-for="st in visiblePipelineSteps"
          :key="st.key"
          class="pstep"
          :class="`ps-${st.state}`"
          :title="st.label"
        >
          <span class="ps-dot">
            <AppIcon v-if="st.state === 'done'" name="check" :size="10" :stroke-width="2.6" />
            <AppIcon v-else-if="st.state === 'active'" name="ellipsis" :size="10" />
            <template v-else-if="st.state === 'skipped'">—</template>
            <template v-else-if="st.state === 'error'">!</template>
            <AppIcon v-else name="dot" :size="8" />
          </span>
          <span class="ps-lbl">{{ st.label }}</span>
        </div>
      </div>
    </div>

    <!-- 主内容滚动区 -->
    <div class="feedback-scroll">
      <!-- ==================== TAB 1: AI 诊断与批注（首屏直达核心） ==================== -->
      <template v-if="activeTab === 'diag'">
        <div v-if="feedbackMode === 'none' && !isStreaming" class="empty-feedback">
          <div class="ef-title">尚未运行或提交代码</div>
          <p>
            可先点击顶部 <strong>试运行</strong> 验证公开用例，确认无误后点击
            <strong>提交 AI 初审</strong> 获取行级诊断与苏格拉底启发引导。
          </p>
        </div>

        <div
          v-else-if="feedbackMode === 'dry_run' && dryRunResult"
          class="verdict-card"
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
          <div class="vc-top">
            <div>
              <div class="verdict-title">
                <template v-if="dryRunResult.short_circuited">静态语法/编译检查未通过</template>
                <template v-else-if="dryRunResult.signature_gated">入口函数签名不匹配</template>
                <template
                  v-else-if="
                    dryRunResult.sandbox_result &&
                    dryRunResult.sandbox_result.passed_count ===
                      dryRunResult.sandbox_result.total_count
                  "
                >
                  公开示例用例全部通过
                </template>
                <template v-else>公开示例用例部分未通过</template>
              </div>
              <div class="verdict-sub">0 AI Token 试运行 · 不产生提交记录</div>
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
          <button
            type="button"
            class="ec-btn ec-btn-sm"
            style="align-self: flex-start"
            @click="activeTab = 'tests'"
          >
            查看逐条公开测试点详情 →
          </button>
        </div>

        <!-- 正式评审 / 公开训练：将原 4 个堆叠盒子合并为 1 张清晰总览卡 -->
        <template v-else-if="feedbackMode === 'review' && activeReportStatus">
          <div
            v-if="isPublicTraining"
            class="verdict-card"
            :class="{
              'v-blue': activeReportStatus === 'ai_reviewing',
              'v-green': activeReportStatus === 'correct',
              'v-red': activeReportStatus !== 'ai_reviewing' && activeReportStatus !== 'correct',
            }"
          >
            <div class="vc-top">
              <div>
                <div class="verdict-title">
                  <template v-if="activeReportStatus === 'ai_reviewing'">
                    正在沙箱中运行全部样例...
                  </template>
                  <template v-else-if="activeReportStatus === 'correct'">
                    AC · 全部公开与隐藏样例通过！
                  </template>
                  <template v-else-if="activeReportStatus === 'failed'">
                    沙箱环境异常，本次未完成判题
                  </template>
                  <template v-else>WA · 未通过全部测试用例</template>
                </div>
                <div class="verdict-sub">
                  <span v-if="activeVersionNo != null">v{{ activeVersionNo }} · </span>
                  <span>公开日常训练 · 不计分</span>
                  <span v-if="activeLatencyMs != null">
                    · {{ (activeLatencyMs / 1000).toFixed(1) }}s
                  </span>
                </div>
              </div>
              <div v-if="activeReportStatus !== 'ai_reviewing'" class="verdict-score">
                <div class="num">{{ activeReportStatus === "correct" ? "AC" : "WA" }}</div>
                <div class="lbl">{{ activeReportStatus === "correct" ? "已通过" : "未通过" }}</div>
              </div>
            </div>
          </div>

          <div
            v-else
            class="verdict-card"
            :class="{
              'v-blue':
                activeReportStatus === 'ai_reviewing' ||
                activeReportStatus === 'pending_teacher',
              'v-red':
                activeReportStatus === 'ai_rejected' || activeReportStatus === 'failed',
              'v-amber': activeReportStatus === 'returned',
              'v-green':
                activeReportStatus === 'correct' || activeReportStatus === 'ai_passed',
            }"
          >
            <div class="vc-top">
              <div class="vc-head-l">
                <div class="verdict-title">
                  <template v-if="activeReportStatus === 'ai_reviewing'">
                    AI 初审正在执行...
                  </template>
                  <template v-else-if="activeReportStatus === 'ai_rejected'">
                    {{ aiRejectHeadline }}
                  </template>
                  <template v-else-if="activeShortCircuited">
                    语法/编译静态检查未通过（0 Token 秒退）
                  </template>
                  <template v-else-if="activeSignatureGated">
                    入口函数签名不符（0 Token 秒退）
                  </template>
                  <template v-else-if="activeReportStatus === 'ai_passed'">
                    AI 初审已达标（可返回套题页整组提交）
                  </template>
                  <template v-else-if="activeReportStatus === 'pending_teacher'">
                    AI 初审过关，已入教师待审队列
                  </template>
                  <template v-else-if="activeReportStatus === 'returned'">
                    教师已退回修改，请按意见优化重交
                  </template>
                  <template v-else-if="activeReportStatus === 'correct'">
                    教师终审通过并上榜
                  </template>
                  <template v-else-if="activeReportStatus === 'superseded'">
                    该历史待审版本已被后续新版覆盖
                  </template>
                  <template v-else>评审过程出现异常，请稍后重试</template>
                </div>

                <div class="verdict-sub">
                  <span v-if="activeVersionNo != null">v{{ activeVersionNo }} · </span>
                  <span v-if="assignment">门槛 {{ assignment.ai_pass_threshold }} 分</span>
                  <span v-if="activeTeacherReview">
                    · {{ formatShortDateTime(activeTeacherReview.reviewed_at) }}
                  </span>
                </div>
              </div>

              <div v-if="activeFinalScore != null || activeAiScore != null" class="verdict-score">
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

            <!-- 教师评语直接内嵌于总览卡，避免再叠第二张大卡 -->
            <div
              v-if="
                (activeReportStatus === 'returned' || activeReportStatus === 'correct') &&
                activeTeacherReview?.teacher_comment
              "
              class="vc-teacher-note"
            >
              <strong>{{ activeReportStatus === "returned" ? "退回意见：" : "教师评语：" }}</strong>
              <span>{{ activeTeacherReview.teacher_comment }}</span>
            </div>

            <!-- 内嵌紧凑单行门控胶囊 -->
            <div v-if="aiGateChecklist.length > 0" class="vc-gates">
              <span
                v-for="item in aiGateChecklist"
                :key="item.key"
                class="gate-chip"
                :class="item.ok ? 'g-ok' : 'g-fail'"
              >
                <AppIcon :name="item.ok ? 'check' : 'x'" :size="10" :stroke-width="2.6" />
                <span>{{ item.label }} {{ item.detail }}</span>
              </span>
            </div>
          </div>

          <div
            v-if="activeStaticResult?.signature_mismatch && activeStaticResult.signature_error"
            class="sig-err-box"
          >
            <strong>签名校验提示：</strong>{{ activeStaticResult.signature_error }}
          </div>

          <!-- 紧凑 3 列 Rubric 分项 -->
          <div v-if="!isPublicTraining && activeRubricScores.length > 0" class="rubric-score-grid">
            <div
              v-for="rs in activeRubricScores"
              :key="rs.item_id"
              class="rc-box"
              :title="rs.rationale"
            >
              <div class="rc-name">{{ rs.title }}</div>
              <div class="rc-val">
                {{ rs.awarded_score }}<span v-if="rs.max_score != null" class="rc-max">/{{ rs.max_score }}</span>
              </div>
            </div>
          </div>

          <!-- 逐行诊断与苏格拉底引导（首屏直达！） -->
          <div v-if="activeAnnotations.length > 0" class="fb-section">
            <div class="fb-sec-title">
              <span>逐行诊断与苏格拉底引导（{{ activeAnnotations.length }}）</span>
              <span class="fb-sec-meta">点击定位代码行</span>
            </div>

            <AnnotationCard
              v-for="ann in activeAnnotations"
              :key="ann.annotation_id"
              :annotation="ann"
              variant="student"
              @select="(lineNo) => emit('jump-line', lineNo)"
            />
          </div>

          <!-- AI 综合评审总结 -->
          <div v-if="activeSummaryMarkdown" class="fb-section">
            <div class="fb-sec-title">
              <span>AI 综合评审总结</span>
            </div>
            <div
              class="summary-prose-card ec-markdown-prose"
              v-html="renderSafeMarkdown(activeSummaryMarkdown)"
            ></div>
          </div>
        </template>
      </template>

      <!-- ==================== TAB 2: 沙箱测试点详情 ==================== -->
      <template v-else-if="activeTab === 'tests'">
        <div
          v-if="feedbackMode === 'dry_run' && dryRunResult"
          class="verdict-card"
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
          <div class="vc-top">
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
                  公开示例用例全部通过
                </template>
                <template v-else>公开示例用例部分未通过</template>
              </div>
              <div class="verdict-sub">试运行仅校验公开用例 · 0 AI Token</div>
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
        </div>

        <div
          v-if="
            displayedPublicCases.length === 0 &&
            !hiddenStatusMeta &&
            !displayedSandboxStderr
          "
          class="empty-feedback"
        >
          <div class="ef-title">暂无沙箱测试记录</div>
          <p>点击顶部「试运行」或「提交 AI 初审」后，将在此展示公开用例与隐藏边界状态。</p>
        </div>

        <div v-else class="fb-section">
          <div class="fb-sec-title">
            <span>沙箱测试执行结果</span>
            <span v-if="displayedSandboxStatus || displayedPublicSummary" class="fb-sec-meta">
              <template v-if="displayedSandboxStatus">{{ displayedSandboxStatus }}</template>
              <template v-if="displayedPublicSummary">
                · 公开 {{ displayedPublicSummary.passed }}/{{ displayedPublicSummary.total }}
              </template>
            </span>
          </div>

          <div v-if="displayedSandboxStderr" class="stderr-box">
            <div class="stderr-lbl">编译 / 运行错误输出 (stderr)：</div>
            <pre>{{ displayedSandboxStderr }}</pre>
          </div>

          <SandboxCaseCard
            v-for="tc in displayedPublicCases"
            :key="`pub-${tc.case_id}`"
            :case-result="tc"
            viewer-role="student"
          />

          <div v-if="hiddenStatusMeta" class="hidden-summary-strip">
            <span class="ec-badge" :class="hiddenStatusMeta.badgeClass">
              <AppIcon :name="hiddenStatusMeta.icon" :size="12" />
              {{ hiddenStatusMeta.label }}
            </span>
          </div>
        </div>
      </template>

      <!-- ==================== TAB 3: 历史版本卡片（消灭 5 列挤爆微型表） ==================== -->
      <template v-else>
        <div class="fb-section">
          <div class="fb-sec-title">
            <span>历史提交版本（{{ historyList.length }}）</span>
            <button
              v-if="historyList.length >= 2"
              type="button"
              class="ec-btn ec-btn-sm"
              @click="emit('open-diff')"
            >
              任选两版 Diff
            </button>
          </div>

          <div v-if="historyList.length === 0" class="hist-empty">暂无正式提交版本记录</div>

          <div v-else class="hist-card-list">
            <div
              v-for="(h, idx) in historyList"
              :key="h.id"
              class="hist-card"
              :class="{ active: viewingSubmissionId === h.id }"
            >
              <div class="hc-left">
                <div class="hc-top">
                  <strong class="ec-mono">v{{ h.version_no }}</strong>
                  <span v-if="idx === 0" class="ec-badge b-blue hc-latest">最新</span>
                  <span
                    v-if="isPublicTraining"
                    class="ec-badge"
                    :class="h.status === 'correct' ? 'b-green' : 'b-red'"
                  >
                    {{ h.status === "correct" ? "AC" : "WA" }}
                  </span>
                  <span
                    v-else
                    class="ec-badge"
                    :class="getStudentStatusBadge(h.status).badgeClass"
                  >
                    {{
                      h.short_circuited
                        ? "语法秒退"
                        : h.signature_gated
                          ? "签名秒退"
                          : getStudentStatusBadge(h.status).label
                    }}
                  </span>
                </div>

                <div class="hc-meta ec-mono">
                  <template v-if="!isPublicTraining">
                    <span v-if="h.status === 'correct' && h.final_score != null">
                      终审 {{ h.final_score }} 分
                    </span>
                    <span v-else-if="h.ai_score != null">AI {{ h.ai_score }} 分</span>
                    <span v-else>—</span>
                    <span> · </span>
                  </template>
                  <span>{{ formatShortDateTime(h.created_at) }}</span>
                </div>
              </div>

              <button
                v-if="h.status !== 'failed' && h.status !== 'ai_reviewing'"
                type="button"
                class="ec-btn ec-btn-sm"
                :class="viewingSubmissionId === h.id ? 'ec-btn-primary' : 'ec-btn-ghost'"
                @click="
                  emit('inspect-history', h);
                  activeTab = 'diag';
                "
              >
                {{ viewingSubmissionId === h.id ? "当前" : "查看" }}
              </button>
              <span v-else class="muted-time">无报告</span>
            </div>
          </div>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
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

.fb-pane-head {
  height: 40px;
  padding: 0 12px;
  background: var(--subtle-2);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-shrink: 0;
}

.fb-tabs {
  display: flex;
  align-items: center;
  gap: 14px;
  height: 100%;
  min-width: 0;
}

.fb-tab {
  border: none;
  background: transparent;
  height: 100%;
  padding: 0 2px;
  font-size: 12.8px;
  font-weight: 500;
  color: var(--muted);
  border-bottom: 2px solid transparent;
  cursor: pointer;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: color 0.14s ease;
}

.fb-tab:hover {
  color: var(--text);
}

.fb-tab.active {
  color: var(--primary-hover);
  border-bottom-color: var(--primary);
  font-weight: 600;
}

.fb-cnt {
  font-size: 10.6px;
  font-family: var(--mono);
  padding: 0 5px;
  border-radius: 99px;
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-weight: 700;
}

.pane-collapse-btn {
  width: 26px;
  height: 26px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--muted);
  display: grid;
  place-items: center;
  cursor: pointer;
  flex-shrink: 0;
}

.pane-collapse-btn:hover {
  background: var(--subtle);
  color: var(--text);
}

.pipe-compact {
  padding: 8px 12px;
  background: var(--subtle-2);
  border-bottom: 1px solid var(--border-subtle);
  flex-shrink: 0;
}

.pipe-summary-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--text-2);
  cursor: pointer;
  user-select: none;
}

.pipe-sum-text {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}

.ico-green {
  color: var(--green-text);
  flex-shrink: 0;
}

.ico-purple {
  color: var(--primary);
  flex-shrink: 0;
}

.ico-muted {
  color: var(--muted);
  flex-shrink: 0;
}

.pipe-toggle-lbl {
  font-size: 11.2px;
  color: var(--muted);
  white-space: nowrap;
  flex-shrink: 0;
}

/* 关键修复：repeat(4, minmax(0, 1fr)) + min-width: 0 杜绝右侧裁切 */
.pipe-steps-grid {
  margin-top: 8px;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 5px;
}

.pipe-steps-grid.two-steps {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.pstep {
  min-width: 0;
  overflow: hidden;
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 4.5px 6px;
  border-radius: 6px;
  background: var(--surface);
  border: 1px solid var(--border);
  font-size: 11.2px;
  color: var(--muted);
  transition: all 0.2s ease;
}

.pstep .ps-dot {
  width: 15px;
  height: 15px;
  border-radius: 50%;
  background: var(--subtle);
  display: grid;
  place-items: center;
  font-size: 10px;
  font-weight: 700;
  flex-shrink: 0;
}

.pstep.ps-active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-weight: 600;
}

.pstep.ps-active .ps-dot {
  background: var(--primary);
  color: #ffffff;
  animation: ec-pulse-ring 1.6s cubic-bezier(0.24, 0, 0.38, 1) infinite;
}

.pstep.ps-done {
  border-color: var(--green-border);
  background: var(--surface);
  color: var(--green-text);
  font-weight: 600;
}

.pstep.ps-done .ps-dot {
  background: var(--green-soft);
  color: var(--green-text);
}

.pstep.ps-error {
  border-color: var(--red-border);
  background: var(--red-soft);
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

.feedback-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 13px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.empty-feedback {
  padding: 30px 18px;
  text-align: center;
  background: var(--subtle-2);
  border: 1px dashed var(--border-strong);
  border-radius: 11px;
  color: var(--muted);
  font-size: 12.8px;
  line-height: 1.65;
}

.ef-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--text);
  margin-bottom: 6px;
}

.verdict-card {
  padding: 12px 14px;
  border-radius: 11px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.verdict-card.v-red {
  background: linear-gradient(135deg, var(--red-soft) 0%, #fffaf9 100%);
  border: 1px solid var(--red-border);
}

.verdict-card.v-green {
  background: linear-gradient(135deg, var(--green-soft) 0%, #f8fdfb 100%);
  border: 1px solid var(--green-border);
}

.verdict-card.v-blue {
  background: linear-gradient(135deg, var(--primary-soft) 0%, var(--subtle-2) 100%);
  border: 1px solid var(--primary-border);
}

.verdict-card.v-amber {
  background: linear-gradient(135deg, var(--amber-soft) 0%, #fffdf5 100%);
  border: 1px solid var(--amber-border);
}

.vc-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.vc-head-l {
  min-width: 0;
}

.verdict-title {
  font-size: 14px;
  font-weight: 700;
  line-height: 1.38;
  margin-bottom: 2px;
}

.verdict-card.v-red .verdict-title {
  color: var(--red-text);
}

.verdict-card.v-green .verdict-title {
  color: var(--green-text);
}

.verdict-card.v-blue .verdict-title {
  color: var(--primary-hover);
}

.verdict-card.v-amber .verdict-title {
  color: var(--amber-text);
}

.verdict-sub {
  font-size: 11.8px;
  color: var(--text-2);
}

.verdict-score {
  text-align: right;
  flex-shrink: 0;
}

.verdict-score .num {
  font-size: 25px;
  font-weight: 800;
  line-height: 1;
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}

.verdict-card.v-green .verdict-score .num {
  color: var(--green-text);
}

.verdict-card.v-blue .verdict-score .num {
  color: var(--primary-hover);
}

.verdict-score .lbl {
  font-size: 11px;
  color: var(--muted);
  margin-top: 3px;
}

.vc-teacher-note {
  padding-top: 7px;
  border-top: 1px dashed rgba(43, 40, 50, 0.14);
  font-size: 12.4px;
  color: var(--text);
  line-height: 1.55;
  white-space: pre-wrap;
}

.vc-gates {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  padding-top: 7px;
  border-top: 1px dashed rgba(43, 40, 50, 0.12);
}

.gate-chip {
  display: inline-flex;
  align-items: center;
  gap: 3.5px;
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 11.2px;
  font-weight: 600;
  font-family: var(--mono);
}

.gate-chip.g-ok {
  background: rgba(255, 255, 255, 0.78);
  color: var(--green-text);
}

.gate-chip.g-fail {
  background: rgba(255, 255, 255, 0.82);
  color: var(--red-text);
}

.rubric-score-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(92px, 1fr));
  gap: 7px;
}

.rc-box {
  background: var(--subtle-2);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 7px 8px;
  text-align: center;
}

.rc-name {
  font-size: 11.2px;
  color: var(--muted);
  margin-bottom: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rc-val {
  font-size: 13.8px;
  font-weight: 700;
  color: var(--text);
  font-family: var(--mono);
}

.rc-max {
  font-size: 11.2px;
  font-weight: 400;
  color: var(--muted);
}

.sig-err-box {
  padding: 10px 12px;
  border-radius: 9px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.4px;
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
  font-size: 12.6px;
  font-weight: 700;
  color: var(--text);
}

.fb-sec-meta {
  font-size: 11.4px;
  font-weight: 500;
  color: var(--muted);
}

.stderr-box {
  background: #23212a;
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

.hidden-summary-strip {
  padding: 9px 12px;
  background: var(--subtle-2);
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: 12.4px;
}

.summary-prose-card {
  padding: 11px 13px;
  background: var(--subtle-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  font-size: 12.8px;
}

.hist-empty {
  padding: 20px;
  text-align: center;
  color: var(--muted);
  font-size: 12.4px;
  background: var(--subtle-2);
  border-radius: 9px;
}

.hist-card-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.hist-card {
  padding: 9px 11px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--surface);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.hist-card.active {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.hc-left {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.hc-top {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.hc-latest {
  font-size: 10.4px;
  padding: 1px 5px;
}

.hc-meta {
  font-size: 11.4px;
  color: var(--muted);
}

.muted-time {
  color: var(--muted);
  font-size: 11.4px;
}
</style>
