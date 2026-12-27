<script setup lang="ts">
import { computed } from "vue";
import type { CodeAnnotation } from "@/types/api";
import { ANNOTATION_CATEGORY_LABELS, getAnnotationSeverityBadge } from "@/utils/evidence";
import AppIcon from "@/components/AppIcon.vue";

const props = withDefaults(
  defineProps<{
    annotation: CodeAnnotation;
    variant?: "student" | "teacher" | "compact";
  }>(),
  {
    variant: "student",
  }
);

const emit = defineEmits<{
  (e: "select", lineStart: number): void;
}>();

const badge = computed(() =>
  getAnnotationSeverityBadge(
    props.annotation.severity,
    props.variant === "teacher" ? "b-gray" : "b-blue"
  )
);

const lineRangeText = computed(() =>
  props.annotation.line_end > props.annotation.line_start
    ? `第 ${props.annotation.line_start}~${props.annotation.line_end} 行`
    : `第 ${props.annotation.line_start} 行`
);
</script>

<template>
  <!-- Compact variant (TeacherAssignmentStatsView report preview dialog) -->
  <div
    v-if="variant === 'compact'"
    class="ec-ann-compact"
    @click="emit('select', annotation.line_start)"
  >
    <div class="ec-ann-compact-head">
      <strong>{{ annotation.title }}</strong>
      <span class="ec-ann-jump-link">L{{ annotation.line_start }} →</span>
    </div>
    <div class="ec-ann-compact-diag">{{ annotation.diagnosis }}</div>
  </div>

  <!-- Teacher variant (ReviewWorkspacePanel) -->
  <div
    v-else-if="variant === 'teacher'"
    class="ec-ann-teacher"
    :class="`sev-${annotation.severity}`"
    @click="emit('select', annotation.line_start)"
  >
    <div class="ec-ann-t-head">
      <div class="ec-ann-t-left">
        <span class="ec-badge" :class="badge.cls">{{ badge.label }}</span>
        <strong>{{ annotation.title }}</strong>
      </div>
      <span class="ec-ann-jump-link">
        <template v-if="annotation.line_start === annotation.line_end">
          第 {{ annotation.line_start }} 行 →
        </template>
        <template v-else>
          第 {{ annotation.line_start }}-{{ annotation.line_end }} 行 →
        </template>
      </span>
    </div>

    <div class="ec-ann-t-meta">
      <span>维度：{{ ANNOTATION_CATEGORY_LABELS[annotation.category] }}</span>
      <span class="ec-mono">证据：{{ annotation.evidence_source }}</span>
      <span class="ec-mono">评分项：{{ annotation.rubric_item_id }}</span>
    </div>

    <div class="ec-ann-t-text"><strong>客观诊断：</strong>{{ annotation.diagnosis }}</div>
    <div class="ec-ann-t-text"><strong>AI 引导语：</strong>{{ annotation.socratic_hint }}</div>

    <div v-if="annotation.minimal_fix" class="ec-ann-t-fix">
      <div class="ec-ann-t-fix-r">
        极简修复建议（{{ annotation.minimal_fix.rationale }}）：
      </div>
      <pre class="ec-ann-fix-pre">{{ annotation.minimal_fix.suggested_snippet }}</pre>
    </div>
  </div>

  <!-- Student variant (StudentWorkbenchView) -->
  <div
    v-else
    class="ec-ann-student"
    :class="`sev-${annotation.severity}`"
    @click="emit('select', annotation.line_start)"
  >
    <div class="ec-ann-s-head">
      <div class="ec-ann-s-left">
        <span class="ec-badge" :class="badge.cls">{{ badge.label }}</span>
        <strong>{{ annotation.title }}</strong>
      </div>
      <span class="ec-ann-jump-pill">{{ lineRangeText }} →</span>
    </div>

    <div class="ec-ann-s-diag"><strong>客观诊断：</strong>{{ annotation.diagnosis }}</div>
    <div class="ec-ann-s-hint">
      <strong class="ann-hint-label">
        <AppIcon name="lightbulb" :size="13" />
        启发引导：
      </strong>{{ annotation.socratic_hint }}
    </div>

    <div
      v-if="annotation.minimal_fix && annotation.minimal_fix.suggested_snippet"
      class="ec-ann-s-fix"
    >
      <div class="ec-ann-s-fix-lbl">
        微修示意（≤3 行）：{{ annotation.minimal_fix.rationale }}
      </div>
      <pre class="ec-ann-fix-pre">{{ annotation.minimal_fix.suggested_snippet }}</pre>
    </div>
  </div>
</template>

<style scoped>
/* Student Variant */
.ec-ann-student {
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

.ec-ann-student.sev-error {
  border-left-color: var(--red);
}

.ec-ann-student.sev-warning {
  border-left-color: var(--amber);
}

.ec-ann-student:hover {
  border-color: var(--primary);
  box-shadow: 0 4px 12px -2px rgba(108, 97, 138, 0.16);
  transform: translateY(-1px);
}

.ec-ann-s-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 13px;
}

.ec-ann-s-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.ec-ann-jump-pill {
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

.ec-ann-s-diag {
  font-size: 12.6px;
  color: var(--text-2);
  line-height: 1.6;
  margin-bottom: 7px;
}

.ec-ann-s-hint {
  font-size: 12.5px;
  color: #493f63;
  background: linear-gradient(180deg, #faf7fd 0%, #f3eff9 100%);
  border: 1px solid var(--primary-border);
  padding: 8px 11px;
  border-radius: 8px;
  line-height: 1.6;
}

.ec-ann-s-fix {
  margin-top: 7px;
  background: #f8fafc;
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 8px 10px;
}

.ec-ann-s-fix-lbl {
  font-size: 11.6px;
  color: var(--muted);
  margin-bottom: 4px;
}

/* Teacher Variant */
.ec-ann-teacher {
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

.ec-ann-teacher.sev-error {
  border-left-color: var(--red);
}

.ec-ann-teacher.sev-warning {
  border-left-color: var(--amber);
}

.ec-ann-teacher.sev-info,
.ec-ann-teacher.sev-hint {
  border-left-color: var(--primary);
}

.ec-ann-teacher:hover {
  border-color: var(--primary);
  background: #fafcff;
  box-shadow: 0 3px 10px -2px rgba(37, 99, 235, 0.1);
  transform: translateY(-1px);
}

.ec-ann-t-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.ec-ann-t-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.ec-ann-jump-link {
  color: var(--primary);
  font-size: 11.8px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
}

.ec-ann-t-meta {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 11.4px;
  color: var(--muted);
}

.ec-ann-t-text {
  color: var(--text-2);
  line-height: 1.58;
}

.ec-ann-t-fix {
  margin-top: 3px;
  background: #f4f7fb;
  border: 1px solid var(--border-subtle);
  border-radius: 7px;
  padding: 8px 10px;
}

.ec-ann-t-fix-r {
  font-size: 11.6px;
  color: var(--text-2);
  margin-bottom: 4px;
}

.ec-ann-fix-pre {
  margin: 0;
  font-family: var(--mono);
  font-size: 12px;
  color: #0f172a;
  white-space: pre-wrap;
}

/* Compact Variant */
.ec-ann-compact {
  border: 1px solid var(--border);
  border-left: 3px solid var(--primary);
  border-radius: 8px;
  padding: 9px 11px;
  cursor: pointer;
  background: var(--surface);
  transition: border-color 0.14s, background-color 0.14s;
}

.ec-ann-compact:hover {
  border-color: var(--primary);
  background: #fafcff;
}

.ec-ann-compact-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 12.6px;
  margin-bottom: 4px;
}

.ec-ann-compact-diag {
  font-size: 12.2px;
  color: var(--text-2);
  line-height: 1.55;
}
</style>
