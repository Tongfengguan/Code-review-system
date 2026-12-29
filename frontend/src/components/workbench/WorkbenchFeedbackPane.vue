<script setup lang="ts">
import { computed } from "vue";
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

const isPublicTraining = computed<boolean>(() => Boolean(props.assignment?.is_public_training));

const visiblePipelineSteps = computed<PipelineStepUI[]>(() => {
  if (!isPublicTraining.value) return props.pipelineSteps;
  return props.pipelineSteps
    .filter((s) => s.key === "pre_check" || s.key === "sandbox_test")
    .map((s) => ({
      ...s,
      label: s.key === "pre_check" ? "1. 静态检查" : "2. 全量样例判定 (AC/WA)",
    }));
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
    {
      key: "static",
      label: "静态与签名",
      ok: staticOk,
      detail: staticOk ? "通过" : "存在语法或签名错误",
    },
    {
      key: "public",
      label: "公开用例",
      ok: pubOk,
      detail: pubSum ? `${pubSum.passed}/${pubSum.total} 通过` : "未执行",
    },
  ];
  if (hidMeta) {
    list.push({
      key: "hidden",
      label: "隐藏边界",
      ok: hidOk,
      detail: hidOk ? "全部通过" : "存在未通过用例",
    });
  }
  list.push({
    key: "score",
    label: "AI 建议分",
    ok: scoreOk,
    detail:
      props.activeIsDegraded
        ? "模型降级未评分"
        : scoreVal != null
          ? `${scoreVal} / 门槛 ${threshold}`
          : "—",
  });
  return list;
});

const aiRejectHeadline = computed<string>(() => {
  if (props.activeShortCircuited) return "语法/编译静态检查未通过（0 Token 秒退）";
  if (props.activeSignatureGated) return "入口函数签名不符（0 Token 秒退）";
  const pubSum = props.displayedPublicSummary;
  const pubFailed = Boolean(pubSum && pubSum.passed < pubSum.total);
  const hidFailed = Boolean(props.hiddenStatusMeta && props.hiddenStatusMeta.badgeClass !== "b-green");
  const scoreReached =
    props.assignment &&
    props.activeAiScore != null &&
    props.activeAiScore >= props.assignment.ai_pass_threshold;

  if ((pubFailed || hidFailed) && scoreReached) {
    return "沙箱测试用例未全部通过（分值已达线但须全量用例通过）";
  }
  if (pubFailed || hidFailed) {
    return "测试用例未全量通过且 AI 建议分未达标，请排查后重交";
  }
  return "AI 建议分未达初审门槛，请结合启发引导优化代码后重交";
});
</script>

<template>
  <section v-loading="loadingReport" class="pane-feedback">
    <!-- 1. 4 步轻量流水线进度条 -->
    <div class="pipeline-box">
      <div class="pipe-header">
        <span class="pipe-title">
          {{ isPublicTraining ? "公开日常训练 · 沙箱判题 (AC / WA)" : "4 步确定性评审流水线" }}
        </span>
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
            @click="emit('collapse')"
          >
            <AppIcon name="chevron-right" :size="13" />
            收起
          </button>
        </div>
      </div>

      <div class="pipe-steps-grid" :class="{ 'two-steps': isPublicTraining }">
        <div
          v-for="st in visiblePipelineSteps"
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

      <!-- 2. 正式评审 / 公开训练判题状态横幅 -->
      <template v-if="feedbackMode === 'review' && activeReportStatus">
        <template v-if="isPublicTraining">
          <div
            class="verdict-banner"
            :class="{
              'v-blue': activeReportStatus === 'ai_reviewing',
              'v-green': activeReportStatus === 'correct',
              'v-red': activeReportStatus !== 'ai_reviewing' && activeReportStatus !== 'correct',
            }"
          >
            <div>
              <div class="verdict-title">
                <template v-if="activeReportStatus === 'ai_reviewing'">
                  正在加固沙箱中运行全部样例...
                </template>
                <template v-else-if="activeReportStatus === 'correct'">
                  AC · 全部公开与隐藏样例通过！
                </template>
                <template v-else-if="activeReportStatus === 'failed'">
                  沙箱环境异常，本次未完成判题
                </template>
                <template v-else>
                  WA · 未通过全部测试用例
                </template>
              </div>
              <div class="verdict-sub">
                <span v-if="activeVersionNo != null">提交 v{{ activeVersionNo }} · </span>
                <span>公开日常训练 · 不设分数 · 免教师核验</span>
                <span v-if="activeLatencyMs != null">
                  · 耗时 {{ (activeLatencyMs / 1000).toFixed(1) }}s
                </span>
              </div>
            </div>
            <div v-if="activeReportStatus !== 'ai_reviewing'" class="verdict-score">
              <div class="num">{{ activeReportStatus === "correct" ? "AC" : "WA" }}</div>
              <div class="lbl">{{ activeReportStatus === "correct" ? "已通过" : "未通过" }}</div>
            </div>
          </div>
        </template>

        <template v-else>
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

        <div v-if="activeReportStatus === 'correct'" class="teacher-review-card correct">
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

        <div
          class="verdict-banner"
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
          <div>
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
                AI 初审已达标！套题内全部题目达标后可返回套题页整组提交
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
              <span v-if="assignment">初审门槛 {{ assignment.ai_pass_threshold }} 分</span>
              <span v-if="activeLatencyMs != null">
                · 耗时 {{ (activeLatencyMs / 1000).toFixed(1) }}s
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

        <div v-if="aiGateChecklist.length > 0" class="gate-checklist">
          <div
            v-for="item in aiGateChecklist"
            :key="item.key"
            class="gate-chip"
            :class="item.ok ? 'g-ok' : 'g-fail'"
          >
            <AppIcon :name="item.ok ? 'check' : 'x'" :size="11" :stroke-width="2.6" />
            <span class="g-lbl">{{ item.label }}：</span>
            <span class="g-det">{{ item.detail }}</span>
          </div>
        </div>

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
      </template>

      <div
        v-if="activeStaticResult?.signature_mismatch && activeStaticResult.signature_error"
        class="sig-err-box"
      >
        <strong>签名校验提示：</strong>{{ activeStaticResult.signature_error }}
      </div>

      <!-- 3. 沙箱测试执行结果 -->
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

      <!-- 4. 可点击行级批注卡片列表 -->
      <div v-if="activeAnnotations.length > 0" class="fb-section">
        <div class="fb-sec-title">
          <span>逐行诊断与苏格拉底引导（{{ activeAnnotations.length }}）</span>
          <span class="fb-sec-meta">点击卡片跳转对应代码行</span>
        </div>

        <AnnotationCard
          v-for="ann in activeAnnotations"
          :key="ann.annotation_id"
          :annotation="ann"
          variant="student"
          @select="(lineNo) => emit('jump-line', lineNo)"
        />
      </div>

      <!-- 5. AI 总结报告区 -->
      <div v-if="activeSummaryMarkdown" class="fb-section">
        <div class="fb-sec-title">
          <span>AI 综合评审总结</span>
        </div>
        <div
          class="summary-prose-card ec-markdown-prose"
          v-html="renderSafeMarkdown(activeSummaryMarkdown)"
        ></div>
      </div>

      <!-- 6. 历史提交切换列表 -->
      <div class="fb-section">
        <div class="fb-sec-title">
          <span>本题历史提交记录（{{ historyList.length }}）</span>
          <button
            v-if="historyList.length >= 2"
            type="button"
            class="ec-btn ec-btn-sm"
            @click="emit('open-diff')"
          >
            任选两版 Diff 对比
          </button>
        </div>

        <div v-if="historyList.length === 0" class="hist-empty">暂无正式提交版本记录</div>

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
                  <template v-if="isPublicTraining">
                    <span class="muted">—</span>
                  </template>
                  <template v-else>
                    <strong v-if="h.status === 'correct' && h.final_score != null">
                      {{ h.final_score }} 分
                    </strong>
                    <span v-else-if="h.ai_score != null">{{ h.ai_score }} 分</span>
                    <span v-else>—</span>
                  </template>
                </td>
                <td class="muted-time">{{ formatShortDateTime(h.created_at) }}</td>
                <td style="text-align: right">
                  <button
                    v-if="h.status !== 'failed' && h.status !== 'ai_reviewing'"
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm link-primary"
                    @click="emit('inspect-history', h)"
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
  border-color: var(--green-border);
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

.hidden-summary-strip {
  padding: 9px 12px;
  background: #fafbfd;
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: 12.4px;
  color: var(--text-2);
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
.pipe-steps-grid.two-steps {
  grid-template-columns: repeat(2, 1fr);
}

.gate-checklist {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}

.gate-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3.5px 8px;
  border-radius: 7px;
  font-size: 11.6px;
  border: 1px solid var(--border);
  line-height: 1.35;
}

.gate-chip.g-ok {
  background: var(--green-soft);
  border-color: var(--green-border);
  color: var(--green-text);
}

.gate-chip.g-fail {
  background: var(--red-soft);
  border-color: var(--red-border);
  color: var(--red-text);
}

.g-lbl {
  font-weight: 600;
}

.g-det {
  font-family: var(--mono);
  font-size: 11.2px;
}
</style>
