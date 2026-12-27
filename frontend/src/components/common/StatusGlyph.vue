<script setup lang="ts">
import AppIcon from "@/components/AppIcon.vue";
import type { StudentAssignmentViewStatus } from "@/types/api";

withDefaults(
  defineProps<{
    status: StudentAssignmentViewStatus;
    unsubmittedTitle?: string;
  }>(),
  {
    unsubmittedTitle: "未提交",
  }
);
</script>

<template>
  <span v-if="status === 'correct'" class="ec-glyph pass" title="已通过">
    <AppIcon name="check" :size="13" />
  </span>
  <span v-else-if="status !== 'unsubmitted'" class="ec-glyph attempted" title="尝试过 / 待通过">
    <AppIcon name="minus" :size="13" />
  </span>
  <span v-else class="ec-glyph none" :title="unsubmittedTitle">
    <AppIcon name="circle" :size="12" />
  </span>
</template>

<style scoped>
.ec-glyph {
  width: 24px;
  height: 24px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.ec-glyph.pass {
  color: #059669;
  background: #ecfdf5;
}

.ec-glyph.attempted {
  color: #d97706;
  background: #fffbeb;
}

.ec-glyph.none {
  color: #94a3b8;
}
</style>
