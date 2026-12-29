<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import type {
  AssignmentLanguage,
  CaseExecutionResult,
  SandboxTestCaseSpec,
  StaticAnalysisResult,
  SubmissionStatus,
  TeacherAssignmentDetailResponse,
  TeacherQueueItemDTO,
  TeacherReviewDecisionRequest,
  TeacherReviewReportDetailResponse,
} from "@/types/api";
import { useMonacoBridge } from "@/composables/useMonacoBridge";
import { extractSandboxRunResult, isStaticAnalysisResult } from "@/utils/evidence";
import {
  formatEntryModeHint,
  formatLanguageLabel,
  formatPercent,
  getStudentStatusBadge,
} from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";
import AppIcon from "@/components/AppIcon.vue";
import AnnotationCard from "@/components/review/AnnotationCard.vue";
import EditorToolbar from "@/components/review/EditorToolbar.vue";
import SandboxCaseCard from "@/components/review/SandboxCaseCard.vue";
import TeacherCustomRunnerDock from "@/components/teacher/TeacherCustomRunnerDock.vue";
import TeacherGradingBar from "@/components/teacher/TeacherGradingBar.vue";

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
    hideGradingBar?: boolean;
  }>(),
  {
    assignmentDetail: null,
    loadingReport: false,
    reportError: "",
    submittingDecision: false,
    canPrev: false,
    canNext: false,
    hideGradingBar: false,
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
      theme: "vs-dark" | "vs";
    }
  ): void;
  (e: "theme-change", theme: "vs-dark" | "vs"): void;
  (e: "submit-decision", payload: TeacherReviewDecisionRequest): void;
  (e: "retry-report"): void;
}>();

const editorHostRef = ref<HTMLDivElement | null>(null);
const monaco = useMonacoBridge(editorHostRef, {
  readOnly: true,
  initialTheme: "vs-dark",
  initialFontSize: 13.5,
});
const editorTheme = monaco.editorTheme;

const problemBriefOpen = ref<boolean>(false);
const activeRightTab = ref<"diag" | "cases">("diag");
const showGuardrailDetails = ref<boolean>(false);

const activeSubmissionId = computed<string | null>(
  () => props.report?.submission_id ?? props.queueItem?.submission_id ?? null
);

const presetTestCases = computed<SandboxTestCaseSpec[]>(
  () => props.assignmentDetail?.test_cases_config ?? []
);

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
  return isStaticAnalysisResult(raw) ? raw : null;
});

const allCaseResults = computed<CaseExecutionResult[]>(
  () => extractSandboxRunResult(props.report?.tool_evidence)?.case_results ?? []
);

const safeSummaryHtml = computed<string>(() =>
  renderSafeMarkdown(props.report?.summary_markdown ?? "")
);

const safeProblemDescHtml = computed<string>(() =>
  renderSafeMarkdown(props.assignmentDetail?.description_md ?? "")
);

watch(
  () => props.queueItem?.submission_id,
  () => {
    showGuardrailDetails.value = false;
  },
  { immediate: true }
);

watch(
  [() => props.report, editorHostRef] as const,
  async ([nextReport, host]) => {
    if (!host) {
      monaco.dispose();
      return;
    }
    if (!nextReport) {
      monaco.clearAnnotations();
      monaco.setValue("", true);
      return;
    }
    await nextTick();
    await monaco.mountOrLoad(nextReport.source_code, nextReport.language, nextReport.annotations, true);
  },
  { immediate: true, flush: "post" }
);

function jumpToCodeLine(lineNo: number | null | undefined): void {
  if (lineNo && lineNo > 0) {
    monaco.revealLine(lineNo);
  }
}

function handleToggleTheme(): void {
  const nextTheme = monaco.toggleTheme();
  emit("theme-change", nextTheme);
}

function handleOpenVersionDiff(): void {
  const item = props.queueItem;
  if (!item || !item.prev_submission_id) return;
  emit("open-diff", {
    baseId: item.prev_submission_id,
    targetId: item.submission_id,
    language: item.language,
    title: `${item.student_display_name} · 上一版本 vs 当前 v${item.version_no}`,
    theme: editorTheme.value,
  });
}
</script>

<template>
  <div class="workspace-split" :class="{ 'ed-theme-light': editorTheme === 'vs' }">
    <!-- ==================== 中栏：只读 Monaco 源码与行级批注区 ==================== -->
    <section class="col-code" :class="{ 'is-empty': !queueItem && !report }">
      <template v-if="!queueItem && !report">
        <div class="code-head empty-head">
          <span>当前未选中任何提交记录</span>
        </div>
        <div class="empty-code-stage">
          <div class="empty-title">当前筛选下的提交记录为空</div>
          <div class="empty-sub">
            可在左侧切换「待终审 / 已通过 / 已退回」查阅记录，或前往「公开题管理」查看全班提交统计。
          </div>
        </div>
      </template>

      <template v-else>
        <EditorToolbar
          variant="teacher"
          :theme="editorTheme"
          @adjust-font="(delta) => monaco.adjustFontSize(delta)"
          @toggle-theme="handleToggleTheme"
        >
          <template #left>
            <span class="ed-lang-pill ec-mono">
              {{ formatLanguageLabel(effectiveLanguage) }}
            </span>
            <span
              class="asg-title"
              :title="`${queueItem?.assignment_title || assignmentDetail?.title || '课程作业'} · ${queueItem?.student_display_name || ''}`"
            >
              {{ queueItem?.assignment_title || assignmentDetail?.title || "课程作业" }}
            </span>
            <span class="meta-sep">·</span>
            <span class="ver-mini ec-mono">
              v{{ report?.version_no ?? queueItem?.version_no ?? 1 }}
            </span>
            <span class="meta-sep">·</span>
            <strong class="stu-name">
              {{ queueItem?.student_display_name || "学生快照" }}
            </strong>
          </template>

          <template #actions-before>
            <button
              v-if="assignmentDetail"
              type="button"
              class="ec-ed-tool-btn"
              :class="{ active: problemBriefOpen }"
              @click="problemBriefOpen = !problemBriefOpen"
            >
              <AppIcon name="book-open" :size="13" />
              {{ problemBriefOpen ? "收起" : "原题" }}
            </button>

            <button
              v-if="queueItem?.prev_submission_id"
              type="button"
              class="ec-ed-tool-btn diff-btn"
              title="查看与该生上一版提交的代码差异"
              @click="handleOpenVersionDiff"
            >
              <AppIcon name="diff" :size="13" />
              Diff
            </button>
          </template>
        </EditorToolbar>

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

        <TeacherCustomRunnerDock
          :submission-id="activeSubmissionId"
          :assignment-id="assignmentDetail?.id"
          :language="effectiveLanguage"
          :test-cases="presetTestCases"
          @jump-line="jumpToCodeLine"
        />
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
              AI 诊断
              <span v-if="report" class="tab-pill">{{ report.annotations.length }}</span>
            </button>
            <button
              type="button"
              class="rtab"
              :class="{ active: activeRightTab === 'cases' }"
              @click="activeRightTab = 'cases'"
            >
              测试点 ({{ totalTestCounts.passed }}/{{ totalTestCounts.total }})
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

                <AnnotationCard
                  v-for="ann in report.annotations"
                  :key="ann.annotation_id"
                  :annotation="ann"
                  variant="teacher"
                  @select="jumpToCodeLine"
                />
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

                <SandboxCaseCard
                  v-for="c in allCaseResults"
                  :key="c.case_id"
                  :case-result="c"
                  viewer-role="teacher"
                  @jump-line="jumpToCodeLine"
                />
              </div>
            </template>
          </template>
        </div>

        <TeacherGradingBar
          v-if="!hideGradingBar"
          :submission-id="activeSubmissionId"
          :status="effectiveStatus"
          :ai-score="report?.ai_score ?? queueItem?.ai_score ?? 0"
          :max-score="assignmentMaxScore"
          :rubric-scores="report?.rubric_scores ?? []"
          :final-score="report?.teacher_review?.final_score ?? queueItem?.final_score"
          :teacher-comment="
            report?.teacher_review?.teacher_comment ?? queueItem?.teacher_comment
          "
          :reviewed-at="report?.teacher_review?.reviewed_at ?? queueItem?.reviewed_at"
          :submitting="submittingDecision"
          :disabled="loadingReport"
          @submit-decision="emit('submit-decision', $event)"
        />
      </template>
    </aside>
  </div>
</template>

<style scoped>
.workspace-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) clamp(304px, 29vw, 390px);
  height: 100%;
  min-height: 0;
  background: var(--surface);
  overflow: hidden;
}

/* ==================== 中栏：代码阅读器（严禁溢出遮挡右栏） ==================== */
.col-code {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  overflow: hidden;
  background: var(--ed-bg);
  position: relative;
}

.col-code.is-empty {
  background: var(--subtle-2);
}

.col-code.is-empty .empty-head {
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  color: var(--muted);
}

.col-code.is-empty .empty-code-stage {
  color: var(--text-2);
}

.col-code.is-empty .empty-sub {
  color: var(--muted);
}

.empty-head {
  min-height: 48px;
  padding: 6px 15px;
  background: var(--ed-bar);
  border-bottom: 1px solid var(--ed-border);
  display: flex;
  align-items: center;
  color: var(--ed-ln);
  font-size: 13px;
  flex-shrink: 0;
}

.ed-lang-pill {
  padding: 1.5px 7px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 600;
  background: rgba(108, 97, 138, 0.34);
  color: #e4ddf7;
  white-space: nowrap;
  flex-shrink: 0;
}

.ed-theme-light .ed-lang-pill {
  background: var(--primary-soft);
  color: var(--primary-hover);
}

.stu-name {
  font-size: 12.6px;
  white-space: nowrap;
  flex-shrink: 0;
}

.ver-mini {
  font-size: 11.8px;
  opacity: 0.78;
  white-space: nowrap;
  flex-shrink: 0;
}

.meta-sep {
  opacity: 0.4;
  flex-shrink: 0;
}

.asg-title {
  font-weight: 600;
  color: var(--ed-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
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
  height: 40px;
  padding: 0 12px;
  border-bottom: 1px solid var(--border);
  background: var(--subtle-2);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
}

.rev-tab-group {
  display: flex;
  gap: 12px;
  height: 100%;
  min-width: 0;
}

.rtab {
  border: none;
  background: transparent;
  height: 100%;
  padding: 0 2px;
  font-size: 12.6px;
  font-weight: 500;
  color: var(--muted);
  border-bottom: 2px solid transparent;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
  transition: color 0.14s ease;
}

.rtab:hover {
  color: var(--text);
}

.rtab.active {
  color: var(--primary-hover);
  border-bottom-color: var(--primary);
  font-weight: 700;
}

.tab-pill {
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-size: 10.6px;
  font-family: var(--mono);
  font-weight: 700;
  padding: 0 5px;
  border-radius: 99px;
}

.step-btns {
  display: flex;
  gap: 3px;
  flex-shrink: 0;
}

.rev-body {
  flex: 1;
  overflow-y: auto;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.ai-score-card {
  background: linear-gradient(135deg, var(--primary-soft) 0%, var(--subtle-2) 100%);
  border: 1px solid var(--primary-border);
  border-radius: 10px;
  padding: 11px 13px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.score-left {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.score-label-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.score-lbl {
  font-size: 12.6px;
  font-weight: 700;
  color: var(--text);
  white-space: nowrap;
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

.jump-link {
  color: var(--primary);
  font-size: 11.8px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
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

@media (max-width: 960px) {
  .workspace-split {
    grid-template-columns: 1fr;
    height: auto;
    overflow: visible;
  }
  .col-code {
    height: 480px;
  }
}
</style>
