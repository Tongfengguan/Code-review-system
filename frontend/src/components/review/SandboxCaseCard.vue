<script setup lang="ts">
import type { CaseExecutionResult, PublicCaseExecutionResult } from "@/types/api";
import { formatJsonValue } from "@/utils/format";
import { formatTeacherCaseActual } from "@/utils/evidence";
import AppIcon from "@/components/AppIcon.vue";

withDefaults(
  defineProps<{
    caseResult: CaseExecutionResult | PublicCaseExecutionResult;
    viewerRole?: "student" | "teacher";
    compact?: boolean;
  }>(),
  {
    viewerRole: "student",
    compact: false,
  }
);

const emit = defineEmits<{
  (e: "jump-line", lineNo: number): void;
}>();
</script>

<template>
  <!-- Compact Teacher Case Card (Stats Preview Dialog) -->
  <div
    v-if="compact"
    class="ec-case-compact"
    :class="{ failed: !caseResult.passed }"
  >
    <div class="ec-cc-head">
      <span>
        <strong>{{ caseResult.case_id }}</strong>
        <span
          class="ec-badge ec-cc-vis"
          :class="caseResult.is_public ? 'b-gray' : 'b-blue'"
        >
          {{ caseResult.is_public ? "公开" : "隐藏" }}
        </span>
      </span>
      <span class="ec-badge" :class="caseResult.passed ? 'b-green' : 'b-red'">
        {{ caseResult.passed ? "通过" : "失败" }}
      </span>
    </div>
    <div class="ec-cc-io-compact">
      <div>输入: {{ formatJsonValue(caseResult.input) }}</div>
      <div>
        期望: {{ formatJsonValue(caseResult.expected) }} · 实际:
        {{ formatTeacherCaseActual(caseResult as CaseExecutionResult, true) }}
      </div>
    </div>
  </div>

  <!-- Teacher Case Card (ReviewWorkspacePanel) -->
  <div
    v-else-if="viewerRole === 'teacher'"
    class="ec-case-teacher"
    :class="{ failed: !caseResult.passed }"
  >
    <div class="ec-case-t-head">
      <div class="ec-case-t-left">
        <strong class="ec-mono">{{ caseResult.case_id }}</strong>
        <span class="ec-badge" :class="caseResult.is_public ? 'b-gray' : 'b-blue'">
          {{ caseResult.is_public ? "公开用例" : "隐藏用例" }}
        </span>
      </div>
      <span class="ec-badge" :class="caseResult.passed ? 'b-green' : 'b-red'">
        {{ caseResult.passed ? "通过" : "未通过" }}
      </span>
    </div>

    <div class="ec-case-t-io">
      <div>
        <span class="io-lbl">输入：</span>{{ formatJsonValue(caseResult.input) }}
      </div>
      <div>
        <span class="io-lbl">期望：</span>{{ formatJsonValue(caseResult.expected) }}
        <span class="io-sep">·</span>
        <span class="io-lbl">实际：</span>
        {{ formatTeacherCaseActual(caseResult as CaseExecutionResult, false) }}
      </div>
      <div v-if="caseResult.error" class="ec-case-err-line">
        <span>错误：{{ caseResult.error }}</span>
        <button
          v-if="caseResult.error_line"
          type="button"
          class="ec-inline-line-btn"
          @click="emit('jump-line', caseResult.error_line)"
        >
          定位第 {{ caseResult.error_line }} 行 →
        </button>
      </div>
    </div>
  </div>

  <!-- Student Public Case Card (StudentWorkbenchView) -->
  <div
    v-else
    class="ec-case-student"
    :class="{ failed: !caseResult.passed }"
  >
    <div class="ec-case-s-head">
      <span>
        <strong>公开用例 {{ caseResult.case_id }}</strong>
      </span>
      <span class="ec-badge" :class="caseResult.passed ? 'b-green' : 'b-red'">
        <AppIcon :name="caseResult.passed ? 'check' : 'x'" :size="12" />
        {{ caseResult.passed ? "通过" : "未通过" }}
      </span>
    </div>
    <div class="ec-case-s-io">
      <div><span class="k">输入：</span>{{ formatJsonValue(caseResult.input) }}</div>
      <div>
        <span class="k">期望：</span>{{ formatJsonValue(caseResult.expected) }}
        <span class="sep">|</span>
        <span class="k">实际：</span>
        <strong>{{ formatJsonValue(caseResult.actual ?? null) }}</strong>
      </div>
      <div v-if="caseResult.error" class="ec-case-s-err">
        异常：{{ caseResult.error }}
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Student Variant */
.ec-case-student {
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 10px 12px;
  background: var(--surface);
  font-size: 12.4px;
}

.ec-case-student.failed {
  border-color: var(--red-border);
  background: #fffbfb;
}

.ec-case-s-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}

.ec-case-s-io {
  font-family: var(--mono);
  font-size: 11.8px;
  background: #f8fafc;
  border: 1px solid var(--border-subtle);
  padding: 7px 10px;
  border-radius: 7px;
  line-height: 1.58;
  word-break: break-all;
}

.ec-case-s-io .k {
  font-family: var(--sans);
  color: var(--muted);
}

.ec-case-s-io .sep {
  margin: 0 6px;
  color: var(--border-strong);
}

.ec-case-s-err {
  color: var(--red-text);
  margin-top: 4px;
}

/* Teacher Variant */
.ec-case-teacher {
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 9px;
  font-size: 12.5px;
  background: var(--surface);
}

.ec-case-teacher.failed {
  border-color: var(--red-border);
  background: #fffbfb;
}

.ec-case-t-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}

.ec-case-t-left {
  display: flex;
  align-items: center;
  gap: 6px;
}

.ec-case-t-io {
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

.ec-case-teacher.failed .ec-case-t-io {
  background: #fef2f2;
  border-color: rgba(239, 68, 68, 0.16);
  color: var(--red-text);
}

.io-lbl {
  font-size: 11.4px;
  font-weight: 600;
  color: var(--text-2);
  opacity: 0.78;
}

.ec-case-teacher.failed .io-lbl {
  color: var(--red-text);
}

.io-sep {
  margin: 0 6px;
  opacity: 0.45;
}

.ec-case-err-line {
  margin-top: 4px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.ec-inline-line-btn {
  border: none;
  background: transparent;
  color: var(--primary);
  font-weight: 600;
  font-size: 11.8px;
  cursor: pointer;
  padding: 0;
}

/* Compact Variant */
.ec-case-compact {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--surface);
  font-size: 12.2px;
}

.ec-case-compact.failed {
  border-color: var(--red-border);
  background: #fffbfb;
}

.ec-cc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 5px;
}

.ec-cc-vis {
  margin-left: 6px;
}

.ec-cc-io-compact {
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--text-2);
  line-height: 1.5;
  word-break: break-all;
}
</style>
