<script setup lang="ts">
import AppIcon from "@/components/AppIcon.vue";

withDefaults(
  defineProps<{
    theme: "vs-dark" | "vs";
    variant?: "student" | "teacher";
  }>(),
  {
    variant: "student",
  }
);

const emit = defineEmits<{
  (e: "adjust-font", delta: -1 | 1): void;
  (e: "toggle-theme"): void;
}>();
</script>

<template>
  <div class="ec-ed-bar" :class="`ec-ed-bar--${variant}`">
    <div class="ec-ed-bar-left">
      <slot name="left"></slot>
    </div>

    <div class="ec-ed-bar-actions">
      <slot name="actions-before"></slot>
      <button
        type="button"
        class="ec-ed-tool-btn"
        title="缩小代码字号"
        @click="emit('adjust-font', -1)"
      >
        A-
      </button>
      <button
        type="button"
        class="ec-ed-tool-btn"
        title="放大代码字号"
        @click="emit('adjust-font', 1)"
      >
        A+
      </button>
      <button
        type="button"
        class="ec-ed-tool-btn"
        @click="emit('toggle-theme')"
      >
        <AppIcon :name="theme === 'vs-dark' ? 'sun' : 'moon'" :size="13" />
        {{ theme === "vs-dark" ? "浅色" : "深色" }}
      </button>
      <slot name="actions-after"></slot>
    </div>
  </div>
</template>

<style scoped>
.ec-ed-bar {
  background: var(--ed-bar);
  border-bottom: 1px solid var(--ed-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ed-text);
  flex-shrink: 0;
}

.ec-ed-bar--student {
  height: 40px;
  padding: 0 13px;
  font-size: 12.4px;
}

.ec-ed-bar--teacher {
  height: 40px;
  padding: 0 12px;
  font-size: 12.6px;
  flex-wrap: nowrap;
}

.ec-ed-bar-left {
  display: flex;
  align-items: center;
  gap: 7px;
  flex: 1;
  min-width: 0;
  overflow: hidden;
}

.ec-ed-bar--teacher .ec-ed-bar-left {
  flex-wrap: nowrap;
  overflow: hidden;
}

.ec-ed-bar-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.ec-ed-bar--teacher .ec-ed-bar-actions {
  gap: 5px;
}

.ec-ed-tool-btn,
.ec-ed-bar-actions :deep(.ec-ed-tool-btn) {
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
  transition: background-color 0.14s, opacity 0.14s, border-color 0.14s;
}

.ec-ed-tool-btn:hover:not(:disabled),
.ec-ed-bar-actions :deep(.ec-ed-tool-btn:hover:not(:disabled)) {
  background: rgba(148, 163, 184, 0.22);
  opacity: 1;
}

.ec-ed-tool-btn:disabled,
.ec-ed-bar-actions :deep(.ec-ed-tool-btn:disabled) {
  opacity: 0.35;
  cursor: not-allowed;
}

.ec-ed-bar--teacher .ec-ed-tool-btn,
.ec-ed-bar--teacher .ec-ed-bar-actions :deep(.ec-ed-tool-btn) {
  background: rgba(148, 163, 184, 0.12);
  opacity: 1;
  height: 27px;
  padding: 0 9px;
  font-size: 12px;
}

.ec-ed-bar--teacher .ec-ed-tool-btn:hover:not(:disabled),
.ec-ed-bar--teacher .ec-ed-bar-actions :deep(.ec-ed-tool-btn:hover:not(:disabled)) {
  background: rgba(148, 163, 184, 0.24);
}

.ec-ed-bar--teacher .ec-ed-bar-actions :deep(.ec-ed-tool-btn.active),
.ec-ed-bar--teacher .ec-ed-bar-actions :deep(.ec-ed-tool-btn.diff-btn) {
  border-color: rgba(180, 169, 210, 0.55);
  background: rgba(108, 97, 138, 0.34);
}
</style>
