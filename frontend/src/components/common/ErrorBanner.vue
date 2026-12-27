<script setup lang="ts">
withDefaults(
  defineProps<{
    message: string;
    retryText?: string;
    variant?: "card" | "bar";
  }>(),
  {
    retryText: "",
    variant: "card",
  }
);

const emit = defineEmits<{
  (e: "retry"): void;
}>();
</script>

<template>
  <div
    v-if="message"
    class="ec-err-banner"
    :class="{ 'ec-err-banner--bar': variant === 'bar' }"
  >
    <span>{{ message }}</span>
    <button
      v-if="retryText"
      type="button"
      class="ec-btn ec-btn-sm"
      @click="emit('retry')"
    >
      {{ retryText }}
    </button>
  </div>
</template>
