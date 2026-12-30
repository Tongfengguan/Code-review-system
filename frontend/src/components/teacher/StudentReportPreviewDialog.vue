<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import type {
  CaseExecutionResult,
  StudentAssignmentStatRowDTO,
  TeacherReviewReportDetailResponse,
} from "@/types/api";
import { getTeacherSubmissionReportApi } from "@/api/endpoints";
import { useMonacoBridge } from "@/composables/useMonacoBridge";
import { getApiErrorMessage } from "@/utils/browser";
import { extractSandboxRunResult } from "@/utils/evidence";
import { formatLanguageLabel, getStudentStatusBadge } from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";
import AppIcon from "@/components/AppIcon.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AnnotationCard from "@/components/review/AnnotationCard.vue";
import SandboxCaseCard from "@/components/review/SandboxCaseCard.vue";

const props = defineProps<{
  modelValue: boolean;
  studentRow: StudentAssignmentStatRowDTO | null;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", val: boolean): void;
  (e: "jump-queue", row: StudentAssignmentStatRowDTO): void;
}>();

const dialogOpen = computed<boolean>({
  get: () => props.modelValue,
  set: (v) => emit("update:modelValue", v),
});

const reportLoading = ref<boolean>(false);
const reportError = ref<string>("");
const activeReport = ref<TeacherReviewReportDetailResponse | null>(null);
const previewEditorHostRef = ref<HTMLElement | null>(null);
const monaco = useMonacoBridge(previewEditorHostRef, {
  readOnly: true,
  initialTheme: "vs-dark",
  initialFontSize: 13,
});
let loadSeq = 0;

const previewCases = computed<CaseExecutionResult[]>(
  () => extractSandboxRunResult(activeReport.value?.tool_evidence)?.case_results ?? []
);

const safeReportSummaryHtml = computed<string>(() =>
  renderSafeMarkdown(activeReport.value?.summary_markdown ?? "")
);

async function loadReport(row: StudentAssignmentStatRowDTO): Promise<void> {
  if (!row.latest_submission_id) return;
  const seq = ++loadSeq;
  reportLoading.value = true;
  reportError.value = "";
  activeReport.value = null;
  monaco.dispose();

  try {
    const rep = await getTeacherSubmissionReportApi(row.latest_submission_id);
    if (seq !== loadSeq || !dialogOpen.value) return;
    activeReport.value = rep;
    await nextTick();
    if (seq !== loadSeq || !dialogOpen.value) return;
    await monaco.mountOrLoad(rep.source_code, rep.language, rep.annotations, true);
  } catch (err: unknown) {
    if (seq !== loadSeq) return;
    reportError.value = getApiErrorMessage(err, "读取该学生的评审报告失败，请重试");
  } finally {
    if (seq === loadSeq) {
      reportLoading.value = false;
    }
  }
}

watch(
  () => [props.modelValue, props.studentRow?.latest_submission_id] as const,
  ([isOpen, subId]) => {
    if (isOpen && subId && props.studentRow) {
      void loadReport(props.studentRow);
    }
  }
);

function handleClosed(): void {
  loadSeq += 1;
  activeReport.value = null;
  reportError.value = "";
  monaco.dispose();
}

function handleJumpQueue(): void {
  if (!props.studentRow) return;
  dialogOpen.value = false;
  emit("jump-queue", props.studentRow);
}
</script>

<template>
  <el-dialog
    v-model="dialogOpen"
    width="min(980px, 94vw)"
    top="5vh"
    append-to-body
    @closed="handleClosed"
  >
    <template #header>
      <div class="rep-dialog-head">
        <div class="rep-head-left">
          <strong>
            {{ studentRow?.display_name || "学生提交" }}
            <span v-if="studentRow?.student_no" class="stu-no">
              （{{ studentRow.student_no }}）
            </span>
          </strong>
          <span v-if="activeReport" class="ec-badge b-gray ec-mono">
            {{ formatLanguageLabel(activeReport.language) }} · v{{ activeReport.version_no }}
          </span>
          <span
            v-if="activeReport"
            class="ec-badge"
            :class="getStudentStatusBadge(activeReport.status).badgeClass"
          >
            <AppIcon :name="getStudentStatusBadge(activeReport.status).icon" :size="12" />
            {{ getStudentStatusBadge(activeReport.status).label }}
          </span>
        </div>

        <button
          v-if="
            studentRow?.latest_submission_id &&
            (studentRow.latest_status === 'pending_teacher' ||
              studentRow.latest_status === 'correct' ||
              studentRow.latest_status === 'returned')
          "
          type="button"
          class="ec-btn ec-btn-primary ec-btn-sm"
          @click="handleJumpQueue"
        >
          {{
            studentRow.latest_status === "pending_teacher"
              ? "前往核验台处理 →"
              : "核验台定位 →"
          }}
        </button>
      </div>
    </template>

    <div v-loading="reportLoading" class="rep-dialog-body">
      <ErrorBanner :message="reportError" />

      <div v-if="activeReport" class="rep-split">
        <div class="rep-code-box">
          <div ref="previewEditorHostRef" class="rep-monaco-host"></div>
        </div>

        <div class="rep-detail-box">
          <div class="rep-score-banner">
            <div>
              <div class="rs-lbl">AI 初审得分 / 终审核定分</div>
              <div class="rs-sub">
                公开 {{ activeReport.public_passed_count }}/{{ activeReport.public_total_count }}
                · 隐藏 {{ activeReport.hidden_passed_count }}/{{ activeReport.hidden_total_count }}
              </div>
            </div>
            <div class="rs-nums">
              <span class="ai-n">AI {{ activeReport.ai_score }}</span>
              <span v-if="activeReport.teacher_review?.final_score != null" class="fin-n">
                终审 {{ activeReport.teacher_review.final_score }}
              </span>
            </div>
          </div>

          <div v-if="activeReport.teacher_review" class="rep-teacher-comment">
            <strong>教师终审意见：</strong>{{
              activeReport.teacher_review.teacher_comment || "审核通过"
            }}
          </div>

          <div
            v-if="activeReport.summary_markdown"
            class="rep-summary ec-markdown-prose"
            v-html="safeReportSummaryHtml"
          ></div>

          <div v-if="activeReport.annotations.length > 0" class="rep-ann-list">
            <div class="mini-sec-title">AI 行级批注（点击定位左侧代码行）</div>
            <AnnotationCard
              v-for="ann in activeReport.annotations"
              :key="ann.annotation_id"
              :annotation="ann"
              variant="compact"
              @select="monaco.revealLine"
            />
          </div>

          <div v-if="previewCases.length > 0" class="rep-case-list">
            <div class="mini-sec-title">沙箱全量测试用例结果</div>
            <SandboxCaseCard
              v-for="c in previewCases"
              :key="c.case_id"
              :case-result="c"
              viewer-role="teacher"
              compact
            />
          </div>
        </div>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
.rep-dialog-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-right: 26px;
  flex-wrap: wrap;
}

.rep-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.stu-no {
  color: var(--muted);
  font-size: 12.2px;
  margin-left: 6px;
  font-family: var(--mono);
}

.rep-dialog-body {
  min-height: 440px;
}

.rep-split {
  display: grid;
  grid-template-columns: 1.25fr 1fr;
  gap: 14px;
  height: 64vh;
  min-height: 420px;
}

.rep-code-box {
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--ed-border);
  background: var(--ed-bg);
}

.rep-monaco-host {
  width: 100%;
  height: 100%;
}

.rep-detail-box {
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 11px;
  padding-right: 4px;
}

.rep-score-banner {
  background: linear-gradient(135deg, var(--subtle-2) 0%, var(--primary-soft) 100%);
  border: 1px solid var(--primary-border);
  border-radius: 10px;
  padding: 11px 13px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.rs-lbl {
  font-size: 12.8px;
  font-weight: 700;
}

.rs-sub {
  font-size: 11.8px;
  color: var(--muted);
}

.rs-nums {
  display: flex;
  align-items: center;
  gap: 9px;
  font-weight: 700;
}

.ai-n {
  color: var(--primary);
}

.fin-n {
  color: var(--green-text);
}

.rep-teacher-comment {
  background: var(--amber-soft);
  border: 1px solid var(--amber-border);
  border-radius: 9px;
  padding: 10px 12px;
  font-size: 12.6px;
  color: #78350f;
}

.rep-summary {
  background: #fafbfd;
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 11px 13px;
  font-size: 12.8px;
}

.mini-sec-title {
  font-size: 12.2px;
  font-weight: 700;
  color: var(--muted);
  margin-bottom: 4px;
}

.rep-ann-list,
.rep-case-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

@media (max-width: 980px) {
  .rep-split {
    grid-template-columns: 1fr;
    height: auto;
  }
  .rep-code-box {
    height: 300px;
  }
}
</style>
