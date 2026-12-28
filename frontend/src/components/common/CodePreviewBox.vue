<script setup lang="ts">
import { copyTextToClipboard } from "@/utils/browser";

const props = withDefaults(
  defineProps<{
    headerText: string;
    code: string;
    copySuccessMsg?: string;
    maxHeight?: string;
  }>(),
  {
    copySuccessMsg: "已复制到剪贴板",
    maxHeight: "",
  }
);

async function handleCopy(): Promise<void> {
  await copyTextToClipboard(props.code, props.copySuccessMsg);
}
</script>

<template>
  <div class="code-preview-box">
    <div class="code-preview-bar">
      <span class="ec-mono">{{ headerText }}</span>
      <button type="button" class="code-copy-btn" @click="handleCopy">
        复制代码
      </button>
    </div>
    <pre
      class="code-preview-pre"
      :style="maxHeight ? { maxHeight } : undefined"
    ><code>{{ code }}</code></pre>
  </div>
</template>

<style scoped>
.code-preview-box {
  border-radius: 9px;
  overflow: hidden;
  border: 1px solid var(--ed-border);
  background: var(--ed-bg);
}

.code-preview-bar {
  padding: 7px 11px;
  background: var(--ed-bar);
  color: #cbd5e1;
  font-size: 11.6px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.code-copy-btn {
  border: 1px solid rgba(148, 163, 184, 0.35);
  background: transparent;
  color: #e2e8f0;
  border-radius: 5px;
  padding: 2px 9px;
  font-size: 11.4px;
  cursor: pointer;
  transition: background-color 0.14s;
}

.code-copy-btn:hover {
  background: rgba(148, 163, 184, 0.2);
}

.code-preview-pre {
  margin: 0;
  padding: 11px 13px;
  color: var(--ed-text);
  font-family: var(--mono);
  font-size: 12.4px;
  line-height: 1.58;
  overflow-x: auto;
}

.code-preview-pre code {
  display: block;
  background: transparent;
  border: none;
  padding: 0;
  border-radius: 0;
  color: inherit;
  font-size: inherit;
}
</style>
