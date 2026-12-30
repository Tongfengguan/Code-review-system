<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  RubricItemScore,
  SubmissionStatus,
  TeacherReviewDecisionRequest,
} from "@/types/api";
import { formatDateTime, getStudentStatusBadge } from "@/utils/format";
import AppIcon from "@/components/AppIcon.vue";

const props = defineProps<{
  submissionId: string | null;
  status: SubmissionStatus | null;
  aiScore: number;
  maxScore: number;
  rubricScores?: RubricItemScore[];
  finalScore?: number | null;
  teacherComment?: string | null;
  reviewedAt?: string | null;
  submitting?: boolean;
  disabled?: boolean;
}>();

const emit = defineEmits<{
  (e: "submit-decision", payload: TeacherReviewDecisionRequest): void;
}>();

const QUICK_COMMENTS: readonly { label: string; text: string }[] = [
  { label: "+ 逻辑清晰通过", text: "算法逻辑清晰，公开与隐藏边界用例覆盖完整，准予通过。" },
  {
    label: "+ 补充边界重交",
    text: "部分隐藏边界测试点未通过，请结合测试诊断检查极端输入边界后重新提交。",
  },
  {
    label: "+ 优化时空效率",
    text: "当前实现在大规模测试点下耗时偏高，请优化算法时间复杂度后重交。",
  },
  {
    label: "+ 规范代码结构",
    text: "核心功能已实现，建议精简冗余分支并消除静态检查警告。",
  },
];

const finalScoreInput = ref<number | string>(0);
const teacherCommentInput = ref<string>("");
const commentValidationErr = ref<boolean>(false);
const rubricPanelOpen = ref<boolean>(false);
const rubricDraftScores = ref<Record<string, number>>({});

const hasRubrics = computed<boolean>(() => (props.rubricScores?.length ?? 0) > 0);

function initRubricDrafts(): void {
  const map: Record<string, number> = {};
  for (const r of props.rubricScores ?? []) {
    map[r.item_id] = Number(r.awarded_score ?? 0);
  }
  rubricDraftScores.value = map;
}

function handleRubricScoreChange(itemId: string, maxVal: number | null | undefined, val: number): void {
  const cap = maxVal ?? props.maxScore;
  const clamped = Math.min(cap, Math.max(0, Number.isFinite(val) ? Math.round(val * 10) / 10 : 0));
  rubricDraftScores.value = { ...rubricDraftScores.value, [itemId]: clamped };
  const total = Object.values(rubricDraftScores.value).reduce((acc, n) => acc + n, 0);
  finalScoreInput.value = normalizeScore(total, props.maxScore);
}

function normalizeScore(rawScore: number, maxVal: number): number {
  return Math.min(maxVal, Math.max(0, Math.round(rawScore * 10) / 10));
}

function syncDefaults(): void {
  rubricPanelOpen.value = false;
  initRubricDrafts();
  if (props.status === "pending_teacher") {
    finalScoreInput.value = normalizeScore(props.aiScore, props.maxScore);
    teacherCommentInput.value = "";
    commentValidationErr.value = false;
  } else {
    finalScoreInput.value = props.finalScore ?? normalizeScore(props.aiScore, props.maxScore);
    teacherCommentInput.value = props.teacherComment ?? "";
    commentValidationErr.value = false;
  }
}

watch(
  () => [props.submissionId, props.status, props.aiScore, props.rubricScores] as const,
  ([newSubId], oldVal) => {
    if (newSubId !== oldVal?.[0]) {
      syncDefaults();
    } else if (props.status === "pending_teacher") {
      initRubricDrafts();
      finalScoreInput.value = normalizeScore(props.aiScore, props.maxScore);
    }
  },
  { immediate: true }
);

function fillAiSuggestedScore(): void {
  finalScoreInput.value = normalizeScore(props.aiScore, props.maxScore);
  ElMessage.info(`已填入 AI 建议分：${finalScoreInput.value} 分`);
}

function adjustFinalScore(delta: number): void {
  const raw = finalScoreInput.value;
  const current = raw === "" || !Number.isFinite(Number(raw)) ? 0 : Number(raw);
  finalScoreInput.value = normalizeScore(current + delta, props.maxScore);
}

function applyQuickComment(text: string): void {
  teacherCommentInput.value = text;
  commentValidationErr.value = false;
}

function triggerDecision(decision: "correct" | "returned"): void {
  if (props.submitting || props.disabled || props.status !== "pending_teacher") return;

  const trimmedComment = teacherCommentInput.value.trim();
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

  const rawScore = finalScoreInput.value;
  const scoreNum = typeof rawScore === "string" && rawScore.trim() === "" ? Number.NaN : Number(rawScore);
  if (!Number.isFinite(scoreNum) || scoreNum < 0 || scoreNum > props.maxScore) {
    ElMessage.warning(`请输入有效的终审得分（范围 0 ~ ${props.maxScore} 分）`);
    return;
  }
  emit("submit-decision", {
    decision: "correct",
    final_score: scoreNum,
    teacher_comment: trimmedComment || "审核通过",
  });
}

function handleGlobalKeydown(e: KeyboardEvent): void {
  if (
    (e.ctrlKey || e.metaKey) &&
    e.key === "Enter" &&
    props.status === "pending_teacher" &&
    !props.submitting &&
    !props.disabled
  ) {
    // 若当前存在打开的模态弹窗/确认框，或焦点位于外部代码自测输入区，不误触快速通过（H-10）
    if (document.querySelector(".el-overlay:not([style*='display: none'])")) {
      return;
    }
    const activeEl = document.activeElement as HTMLElement | null;
    if (
      activeEl &&
      (activeEl.tagName === "TEXTAREA" || activeEl.tagName === "INPUT") &&
      !activeEl.closest(".grade-card")
    ) {
      return;
    }
    e.preventDefault();
    triggerDecision("correct");
  }
}

onMounted(() => window.addEventListener("keydown", handleGlobalKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", handleGlobalKeydown));
</script>

<template>
  <div v-if="status === 'pending_teacher'" class="grade-card">
    <div class="grade-row1">
      <div class="grade-title-group">
        <span class="grade-lbl">终审给分</span>
        <button
          type="button"
          class="ec-btn ec-btn-sm ai-fill-btn"
          @click="fillAiSuggestedScore"
        >
          采纳 AI ({{ aiScore }})
        </button>
        <button
          v-if="hasRubrics"
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm rubric-toggle-btn"
          @click="rubricPanelOpen = !rubricPanelOpen"
        >
          {{ rubricPanelOpen ? "收起分项" : "按 Rubric 微调" }}
        </button>
      </div>

      <div class="score-adjusters">
        <button type="button" class="adj-btn" @click="adjustFinalScore(-2)">-2</button>
        <input
          v-model.number="finalScoreInput"
          class="score-inp"
          type="number"
          min="0"
          :max="maxScore"
          step="0.5"
          aria-label="终审得分"
        />
        <button type="button" class="adj-btn" @click="adjustFinalScore(2)">+2</button>
        <button type="button" class="adj-btn" @click="finalScoreInput = maxScore">满分</button>
      </div>
    </div>

    <div v-if="rubricPanelOpen && hasRubrics" class="rubric-adjust-panel">
      <div
        v-for="r in rubricScores"
        :key="r.item_id"
        class="ra-row"
      >
        <span class="ra-title" :title="r.rationale">{{ r.title }}</span>
        <div class="ra-input-wrap">
          <input
            type="number"
            class="ra-inp ec-mono"
            min="0"
            :max="r.max_score ?? maxScore"
            step="0.5"
            :value="rubricDraftScores[r.item_id] ?? r.awarded_score"
            @input="
              handleRubricScoreChange(
                r.item_id,
                r.max_score,
                Number(($event.target as HTMLInputElement).value)
              )
            "
          />
          <span class="ra-max ec-mono">/ {{ r.max_score ?? maxScore }}</span>
        </div>
      </div>
    </div>

    <textarea
      v-model="teacherCommentInput"
      class="comment-area"
      :class="{ err: commentValidationErr }"
      rows="1"
      maxlength="2000"
      placeholder="终审评语 / 退回理由（选填，退回必填）..."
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
        :disabled="submitting || disabled"
        @click="triggerDecision('returned')"
      >
        <AppIcon name="undo" :size="14" />
        退回修改
      </button>
      <button
        type="button"
        class="ec-btn ec-btn-green btn-approve"
        :disabled="submitting || disabled"
        title="快捷键 Ctrl + Enter 快速审核通过"
        @click="triggerDecision('correct')"
      >
        <AppIcon v-if="!submitting" name="check" :size="14" />
        <span>{{ submitting ? "正在提交终审..." : "审核通过并归档" }}</span>
        <span class="kbd-tag">Ctrl+↵</span>
      </button>
    </div>
  </div>

  <div v-else class="grade-card archived-grade-card">
    <div class="archived-head">
      <span v-if="status === 'correct'" class="ec-badge b-green">
        <AppIcon name="check" :size="12" />
        已审核通过 · {{ finalScore ?? "—" }} 分（已计入排行榜）
      </span>
      <span v-else-if="status === 'returned'" class="ec-badge b-amber">
        <AppIcon name="undo" :size="12" />
        已退回学生修改
      </span>
      <span v-else-if="status" class="ec-badge b-gray">
        <AppIcon :name="getStudentStatusBadge(status).icon" :size="12" />
        {{ getStudentStatusBadge(status).label }}
      </span>
      <span class="archived-time">{{ formatDateTime(reviewedAt) }}</span>
    </div>

    <div class="archived-comment">
      <strong>教师评语：</strong>{{ teacherComment || "暂无人工终审评语" }}
    </div>
  </div>
</template>

<style scoped>
.grade-card {
  border-top: 1.5px solid var(--border);
  padding: 9px 12px;
  background: var(--subtle-2);
  box-shadow: 0 -4px 14px -4px rgba(43, 40, 50, 0.06);
  flex-shrink: 0;
}

.rubric-toggle-btn {
  height: 25px;
  padding: 0 7px;
  font-size: 11.4px;
  color: var(--text-2);
}

.rubric-adjust-panel {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 7px 9px;
  margin-bottom: 7px;
  border-radius: 8px;
  background: var(--surface);
  border: 1px solid var(--border);
}

.ra-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11.8px;
}

.ra-title {
  color: var(--text-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ra-input-wrap {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.ra-inp {
  width: 54px;
  height: 24px;
  text-align: center;
  border: 1px solid var(--border-strong);
  border-radius: 5px;
  font-size: 12px;
  font-weight: 700;
}

.ra-max {
  font-size: 11.2px;
  color: var(--muted);
}

.grade-row1 {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 7px;
  flex-wrap: wrap;
}

.grade-title-group {
  display: flex;
  align-items: center;
  gap: 5px;
}

.grade-lbl {
  font-weight: 700;
  font-size: 12.6px;
  color: var(--text);
}

.ai-fill-btn {
  font-size: 11.2px;
  height: 24px;
  padding: 0 7px;
  color: var(--primary-hover);
  border-color: var(--primary-border);
  background: var(--primary-soft);
}

.score-adjusters {
  display: flex;
  align-items: center;
  gap: 3px;
}

.adj-btn {
  height: 26px;
  padding: 0 6.5px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  border-radius: 6px;
  font-size: 11.4px;
  font-weight: 600;
  color: var(--text-2);
  cursor: pointer;
  transition: all 0.14s ease;
}

.adj-btn:hover {
  border-color: var(--primary);
  color: var(--primary-hover);
  background: var(--primary-soft);
}

.score-inp {
  width: 56px;
  height: 27px;
  text-align: center;
  font-size: 14px;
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
  box-shadow: 0 0 0 3px rgba(108, 97, 138, 0.16);
}

.comment-area {
  width: 100%;
  padding: 6px 9px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  font-size: 12.4px;
  line-height: 1.45;
  resize: none;
  background: var(--surface);
  color: var(--text);
  margin-bottom: 6px;
  transition: border-color 0.14s, box-shadow 0.14s;
}

.comment-area.err {
  border-color: var(--red);
  background: var(--red-soft);
}

.quick-tags {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
  margin-bottom: 7px;
}

.qtag {
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-2);
  border-radius: 999px;
  padding: 1.5px 7.5px;
  font-size: 11px;
  cursor: pointer;
  transition: all 0.14s ease;
}

.qtag:hover {
  border-color: var(--primary);
  color: var(--primary-hover);
  background: var(--primary-soft);
}

.grade-actions {
  display: grid;
  grid-template-columns: 1fr 1.5fr;
  gap: 6px;
}

.btn-return,
.btn-approve {
  min-height: 32px;
  height: 32px;
  padding: 0 8px;
  font-size: 12.5px;
  border-radius: 8px;
  min-width: 0;
}

.btn-return {
  flex: 1 1 155px;
}

.btn-approve {
  flex: 1.45 1 205px;
}

.kbd-tag {
  font-family: var(--mono);
  font-size: 10.8px;
  opacity: 0.88;
  background: rgba(255, 255, 255, 0.22);
  padding: 1px 5px;
  border-radius: 4px;
}

@media (max-width: 1360px) {
  .kbd-tag {
    display: none;
  }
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
</style>
