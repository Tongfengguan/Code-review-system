<script setup lang="ts">
import { computed } from "vue";

const props = withDefaults(
  defineProps<{
    page: number;
    pageSize: number;
    total: number;
    unitLabel?: string;
  }>(),
  {
    unitLabel: "条",
  }
);

const emit = defineEmits<{
  (e: "update:page", nextPage: number): void;
}>();

const totalPages = computed<number>(() => Math.max(1, Math.ceil(props.total / props.pageSize)));
</script>

<template>
  <div v-if="total > pageSize" class="ec-pager-bar">
    <span class="ec-pager-info">
      第 {{ page }} / {{ totalPages }} 页（共 {{ total }} {{ unitLabel }}）
    </span>
    <div class="ec-pager-btns">
      <button
        type="button"
        class="ec-btn ec-btn-sm"
        :disabled="page <= 1"
        @click="emit('update:page', page - 1)"
      >
        上一页
      </button>
      <button
        type="button"
        class="ec-btn ec-btn-sm"
        :disabled="page >= totalPages"
        @click="emit('update:page', page + 1)"
      >
        下一页
      </button>
    </div>
  </div>
</template>

<style scoped>
.ec-pager-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-top: 1px solid var(--border);
  background: var(--subtle-2);
}

.ec-pager-info {
  font-size: 12.5px;
  color: var(--muted);
}

.ec-pager-btns {
  display: flex;
  align-items: center;
  gap: 8px;
}
</style>
