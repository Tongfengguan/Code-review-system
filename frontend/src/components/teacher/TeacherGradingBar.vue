<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type { SubmissionStatus, TeacherReviewDecisionRequest } from "@/types/api";
import { formatDateTime, getStudentStatusBadge } from "@/utils/format";
import AppIcon from "@/components/AppIcon.vue";

const props = defineProps<{
  submissionId: string | null;
  status: SubmissionStatus | null;
  aiScore: number;
  maxScore: number;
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

const finalScoreInput = ref<number>(0);
const teacherCommentInput = ref<string>("");
const commentValidationErr = ref<boolean>(false);

function normalizeScore(rawScore: number, maxVal: number): number {
  return Math.min(maxVal, Math.max(0, Math.round(rawScore * 10) / 10));
}

function syncDefaults(): void {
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
  () => [props.submissionId, props.status, props.aiScore] as const,
  ([newSubId], oldVal) => {
    if (newSubId !== oldVal?.[0]) {
      syncDefaults();
    } else if (props.status === "pending_teacher") {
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
  const current = Number.isFinite(finalScoreInput.value) ? finalScoreInput.value : 0;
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

  const scoreNum = Number(finalScoreInput.value);
  if (Number.isNaN(scoreNum) || scoreNum < 0 || scoreNum > props.maxScore) {
    ElMessage.warning(`终审得分需在 0 ~ ${props.maxScore} 分之间`);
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
          一键填入 AI 建议分 ({{ aiScore }})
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
          :max="maxScore"
          step="0.5"
          aria-label="终审得分"
        />
        <button type="button" class="adj-btn" @click="adjustFinalScore(2)">+2</button>
        <button type="button" class="adj-btn" @click="finalScoreInput = maxScore">满分</button>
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
        :disabled="submitting || disabled"
        @click="triggerDecision('returned')"
      >
        <AppIcon name="undo" :size="14" />
        退回修改 (标 returned)
      </button>
      <button
        type="button"
        class="ec-btn ec-btn-green btn-approve"
        :disabled="submitting || disabled"
        title="快捷键 Ctrl + Enter 快速审核通过"
        @click="triggerDecision('correct')"
      >
        <AppIcon v-if="!submitting" name="check" :size="14" />
        <span>{{ submitting ? "正在提交终审..." : "审核通过 (标 correct 并上榜)" }}</span>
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
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.btn-return,
.btn-approve {
  min-height: 35px;
  height: auto;
  padding: 6px 10px;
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
