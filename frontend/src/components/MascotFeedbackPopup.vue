<script setup lang="ts">
import { computed, onBeforeUnmount, watch } from "vue";
import mascotPassImg from "@/assets/mascot/mascot-pass.png";
import mascotRejectImg from "@/assets/mascot/mascot-reject.png";

export type MascotPopupKind = "pass" | "reject";

const props = withDefaults(
  defineProps<{
    visible: boolean;
    kind: MascotPopupKind;
    title: string;
    subtitle?: string;
    scoreBadge?: string;
    durationMs?: number;
  }>(),
  {
    subtitle: "",
    scoreBadge: "",
    durationMs: 3800,
  }
);

const emit = defineEmits<{
  (e: "close"): void;
}>();

let autoCloseTimer: ReturnType<typeof setTimeout> | null = null;

const imageSrc = computed<string>(() =>
  props.kind === "pass" ? mascotPassImg : mascotRejectImg
);

const imageAlt = computed<string>(() =>
  props.kind === "pass" ? "通过点赞" : "达咩拒绝"
);

function clearTimer(): void {
  if (autoCloseTimer) {
    clearTimeout(autoCloseTimer);
    autoCloseTimer = null;
  }
}

function scheduleClose(): void {
  clearTimer();
  if (props.visible && props.durationMs > 0) {
    autoCloseTimer = setTimeout(() => {
      emit("close");
    }, props.durationMs);
  }
}

watch(
  () => [props.visible, props.kind, props.title, props.subtitle] as const,
  ([isVisible]) => {
    if (isVisible) {
      scheduleClose();
    } else {
      clearTimer();
    }
  },
  { immediate: true }
);

function handleClose(): void {
  clearTimer();
  emit("close");
}

onBeforeUnmount(() => {
  clearTimer();
});
</script>

<template>
  <Teleport to="body">
    <Transition name="mascot-pop">
      <div
        v-if="visible"
        class="mascot-overlay"
        role="status"
        aria-live="polite"
      >
        <div
          class="mascot-card"
          :class="kind === 'pass' ? 'is-pass' : 'is-reject'"
          @click="handleClose"
        >
          <button
            type="button"
            class="mascot-close"
            aria-label="关闭提示"
            @click.stop="handleClose"
          >
            ×
          </button>

          <div class="mascot-stage">
            <img
              :src="imageSrc"
              :alt="imageAlt"
              class="mascot-img"
              :class="kind === 'pass' ? 'anim-pass' : 'anim-reject'"
            />
          </div>

          <div class="mascot-copy">
            <div class="mascot-tag-row">
              <span class="mascot-pill" :class="kind === 'pass' ? 'p-pass' : 'p-reject'">
                {{ kind === "pass" ? "PASSED · 干得漂亮" : "DAME · 再检查一下" }}
              </span>
              <span v-if="scoreBadge" class="mascot-score ec-mono">
                {{ scoreBadge }}
              </span>
            </div>
            <div class="mascot-title">{{ title }}</div>
            <div v-if="subtitle" class="mascot-sub">{{ subtitle }}</div>
          </div>

          <div
            class="mascot-progress"
            :style="{ animationDuration: `${durationMs}ms` }"
          ></div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.mascot-overlay {
  position: fixed;
  left: 20px;
  bottom: 20px;
  z-index: 2600;
  pointer-events: none;
  display: flex;
  align-items: flex-end;
  justify-content: flex-start;
}

.mascot-card {
  pointer-events: auto;
  position: relative;
  width: 318px;
  max-width: calc(100vw - 32px);
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 16px 14px 12px;
  border-radius: 18px;
  background: rgba(255, 253, 249, 0.97);
  backdrop-filter: blur(12px);
  border: 2px solid var(--ink-ribbon);
  box-shadow:
    0 18px 40px -12px rgba(43, 40, 50, 0.24),
    0 4px 12px rgba(43, 40, 50, 0.08);
  cursor: pointer;
  overflow: hidden;
  user-select: none;
}

.mascot-card.is-pass {
  background: linear-gradient(135deg, #fffdf9 0%, #fefaf0 58%, #f3faf6 100%);
}

.mascot-card.is-reject {
  background: linear-gradient(135deg, #fffdf9 0%, #fef4f2 62%, #f7f3fa 100%);
}

.mascot-close {
  position: absolute;
  top: 8px;
  right: 10px;
  width: 24px;
  height: 24px;
  border-radius: 999px;
  border: none;
  background: transparent;
  color: var(--muted);
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  display: grid;
  place-items: center;
  transition: background-color 0.14s, color 0.14s;
}

.mascot-close:hover {
  background: var(--subtle);
  color: var(--text);
}

.mascot-stage {
  width: 108px;
  height: 108px;
  flex-shrink: 0;
  border-radius: 16px;
  background: #ffffff;
  border: 1.5px solid var(--border);
  display: grid;
  place-items: center;
  padding: 4px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.9), 0 3px 10px -4px rgba(43, 40, 50, 0.12);
}

.mascot-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.anim-pass {
  animation: mascot-bounce 0.65s cubic-bezier(0.34, 1.56, 0.64, 1);
}

.anim-reject {
  animation: mascot-shake 0.55s ease-in-out;
}

@keyframes mascot-bounce {
  0% {
    transform: scale(0.76) translateY(8px);
  }
  55% {
    transform: scale(1.06) translateY(-4px);
  }
  100% {
    transform: scale(1) translateY(0);
  }
}

@keyframes mascot-shake {
  0%, 100% {
    transform: translateX(0) rotate(0deg);
  }
  20% {
    transform: translateX(-5px) rotate(-3deg);
  }
  40% {
    transform: translateX(5px) rotate(3deg);
  }
  60% {
    transform: translateX(-4px) rotate(-2deg);
  }
  80% {
    transform: translateX(3px) rotate(1.5deg);
  }
}

.mascot-copy {
  flex: 1;
  min-width: 0;
  padding-right: 14px;
}

.mascot-tag-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 5px;
}

.mascot-pill {
  font-size: 10.6px;
  font-weight: 700;
  letter-spacing: 0.03em;
  padding: 2px 7px;
  border-radius: 999px;
}

.mascot-pill.p-pass {
  background: var(--gold-soft);
  color: var(--gold-text);
  border: 1px solid #f2d586;
}

.mascot-pill.p-reject {
  background: var(--red-soft);
  color: var(--red-text);
  border: 1px solid var(--red-border);
}

.mascot-score {
  font-size: 11.4px;
  font-weight: 700;
  color: var(--primary-hover);
  background: var(--primary-soft);
  padding: 1px 7px;
  border-radius: 6px;
}

.mascot-title {
  font-size: 15.5px;
  font-weight: 800;
  color: var(--text);
  line-height: 1.3;
  margin-bottom: 4px;
}

.mascot-sub {
  font-size: 12.3px;
  color: var(--text-2);
  line-height: 1.5;
}

.mascot-progress {
  position: absolute;
  left: 0;
  bottom: 0;
  height: 3.5px;
  width: 100%;
  transform-origin: left center;
  animation-name: mascot-shrink;
  animation-timing-function: linear;
  animation-fill-mode: forwards;
}

.is-pass .mascot-progress {
  background: linear-gradient(90deg, #e5b443 0%, #3ea078 100%);
}

.is-reject .mascot-progress {
  background: linear-gradient(90deg, #e89a92 0%, #de5b50 100%);
}

@keyframes mascot-shrink {
  from {
    transform: scaleX(1);
  }
  to {
    transform: scaleX(0);
  }
}

/* 弹入 / 淡出过渡 */
.mascot-pop-enter-active {
  transition:
    opacity 0.24s ease,
    transform 0.34s cubic-bezier(0.34, 1.56, 0.64, 1);
}

.mascot-pop-leave-active {
  transition:
    opacity 0.2s ease,
    transform 0.22s ease;
}

.mascot-pop-enter-from {
  opacity: 0;
  transform: translateY(20px) scale(0.92);
}

.mascot-pop-leave-to {
  opacity: 0;
  transform: translateY(12px) scale(0.96);
}
</style>
