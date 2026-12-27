<script setup lang="ts">
import { ref } from "vue";
import type { AssignmentLanguage } from "@/types/api";

type ToolbarAction =
  | "codeblock"
  | "bold"
  | "italic"
  | "underline"
  | "quote"
  | "ul"
  | "ol"
  | "table"
  | "sub"
  | "sup"
  | "formula"
  | "clear";

const props = defineProps<{
  modelValue: string;
  language: AssignmentLanguage;
  preview: boolean;
  previewHtml: string;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", val: string): void;
  (e: "update:preview", val: boolean): void;
}>();

const textareaRef = ref<HTMLTextAreaElement | null>(null);

function applyToolbarAction(action: ToolbarAction): void {
  if (props.preview) {
    emit("update:preview", false);
  }
  const el = textareaRef.value;
  const text = props.modelValue;
  const start = el ? el.selectionStart : text.length;
  const end = el ? el.selectionEnd : text.length;
  const selected = text.slice(start, end);

  let replacement = "";
  switch (action) {
    case "codeblock": {
      const langTag = props.language === "cpp" ? "cpp" : props.language;
      replacement = `\n\`\`\`${langTag}\n${selected || "// 在此输入示例代码"}\n\`\`\`\n`;
      break;
    }
    case "bold":
      replacement = `**${selected || "加粗文本"}**`;
      break;
    case "italic":
      replacement = `*${selected || "斜体文本"}*`;
      break;
    case "underline":
      replacement = `\`${selected || "强调内容"}\``;
      break;
    case "quote":
      replacement = `${(selected || "引用内容").split("\n").map((l) => `> ${l}`).join("\n")}\n`;
      break;
    case "ul":
      replacement = `${(selected || "列表项 1\n列表项 2").split("\n").map((l) => `- ${l}`).join("\n")}\n`;
      break;
    case "ol":
      replacement = `${(selected || "步骤 1\n步骤 2")
        .split("\n")
        .map((l, idx) => `${idx + 1}. ${l}`)
        .join("\n")}\n`;
      break;
    case "table":
      replacement =
        "\n| 参数 | 说明 | 范围 |\n| --- | --- | --- |\n| N | 数据规模 | 1 <= N <= 10000 |\n";
      break;
    case "sub":
      replacement = `_${selected || "i"}`;
      break;
    case "sup":
      replacement = `^${selected || "2"}`;
      break;
    case "formula":
      replacement = `$${selected || "O(n \\log n)"}$`;
      break;
    case "clear":
      replacement = selected
        .replace(/^#{1,6}\s+/gm, "")
        .replace(/^>\s?/gm, "")
        .replace(/^[-*+]\s+/gm, "")
        .replace(/^\d+\.\s+/gm, "")
        .replace(/(\*\*|\*|`|~~)/g, "");
      break;
  }

  emit("update:modelValue", text.slice(0, start) + replacement + text.slice(end));

  if (el) {
    const pos = start + replacement.length;
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(pos, pos);
    });
  }
}
</script>

<template>
  <div class="rich-editor-shell">
    <div class="rich-toolbar">
      <button
        type="button"
        class="tb-btn tb-code-btn"
        title="插入代码块"
        @click="applyToolbarAction('codeblock')"
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <polyline points="16 18 22 12 16 6" />
          <polyline points="8 6 2 12 8 18" />
          <line x1="14" y1="4" x2="10" y2="20" />
        </svg>
        <span>插入代码</span>
      </button>

      <span class="tb-sep"></span>

      <button type="button" class="tb-btn" title="加粗" @click="applyToolbarAction('bold')">
        <strong class="tb-glyph">B</strong>
      </button>
      <button type="button" class="tb-btn" title="斜体" @click="applyToolbarAction('italic')">
        <em class="tb-glyph tb-italic">I</em>
      </button>
      <button type="button" class="tb-btn" title="行内代码/强调" @click="applyToolbarAction('underline')">
        <span class="tb-glyph tb-underline">U</span>
      </button>

      <span class="tb-sep"></span>

      <button type="button" class="tb-btn" title="引用块" @click="applyToolbarAction('quote')">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M3 21c3 0 7-1 7-8V5c0-1.25-.756-2.017-2-2H4c-1.25 0-2 .75-2 1.972V11c0 1.25.75 2 2 2 1 0 1 0 1 1v1c0 1-1 2-2 2s-1 .008-1 1.031V20c0 1 0 1 1 1z" />
          <path d="M15 21c3 0 7-1 7-8V5c0-1.25-.757-2.017-2-2h-4c-1.25 0-2 .75-2 1.972V11c0 1.25.75 2 2 2h.75c0 2.25.25 4-2.75 4v3c0 1 0 1 1 1z" />
        </svg>
      </button>
      <button type="button" class="tb-btn" title="无序列表" @click="applyToolbarAction('ul')">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <line x1="8" y1="6" x2="21" y2="6" />
          <line x1="8" y1="12" x2="21" y2="12" />
          <line x1="8" y1="18" x2="21" y2="18" />
          <circle cx="3.5" cy="6" r="1" fill="currentColor" stroke="none" />
          <circle cx="3.5" cy="12" r="1" fill="currentColor" stroke="none" />
          <circle cx="3.5" cy="18" r="1" fill="currentColor" stroke="none" />
        </svg>
      </button>
      <button type="button" class="tb-btn" title="有序列表" @click="applyToolbarAction('ol')">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <line x1="10" y1="6" x2="21" y2="6" />
          <line x1="10" y1="12" x2="21" y2="12" />
          <line x1="10" y1="18" x2="21" y2="18" />
          <path d="M4 6h1v4" />
          <path d="M4 10h2" />
          <path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1" />
        </svg>
      </button>

      <span class="tb-sep"></span>

      <button type="button" class="tb-btn" title="插入数据范围表格" @click="applyToolbarAction('table')">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect width="18" height="18" x="3" y="3" rx="2" />
          <path d="M3 9h18" />
          <path d="M3 15h18" />
          <path d="M9 3v18" />
          <path d="M15 3v18" />
        </svg>
      </button>
      <button type="button" class="tb-btn" title="下标" @click="applyToolbarAction('sub')">
        <span class="tb-glyph tb-script">x<sub>2</sub></span>
      </button>
      <button type="button" class="tb-btn" title="上标" @click="applyToolbarAction('sup')">
        <span class="tb-glyph tb-script">x<sup>2</sup></span>
      </button>
      <button type="button" class="tb-btn" title="插入公式/复杂度表达" @click="applyToolbarAction('formula')">
        <span class="tb-glyph">Σ</span>
      </button>

      <span class="tb-sep"></span>

      <button type="button" class="tb-btn" title="清除选中文本的 Markdown 格式" @click="applyToolbarAction('clear')">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M4 7V4h16v3" />
          <path d="M9 20h6" />
          <path d="M12 4v16" />
          <path d="m17 15 4 4" />
          <path d="m21 15-4 4" />
        </svg>
      </button>
    </div>

    <div
      v-if="preview"
      class="rich-preview-body ec-markdown-prose"
      v-html="previewHtml"
    ></div>
    <textarea
      v-else
      ref="textareaRef"
      :value="modelValue"
      class="rich-textarea"
      rows="8"
      placeholder="请在此输入题干"
      @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
    ></textarea>
  </div>
</template>

<style scoped>
.rich-editor-shell {
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  background: var(--surface);
  overflow: hidden;
  transition: border-color 0.14s, box-shadow 0.14s;
}

.rich-editor-shell:focus-within {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.rich-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px;
  padding: 6px 10px;
  background: #f6f8fb;
  border-bottom: 1px solid var(--border);
}

.tb-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  height: 26px;
  min-width: 28px;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 5px;
  background: transparent;
  color: var(--text-2);
  font-size: 12.4px;
  cursor: pointer;
  transition: background-color 0.12s, color 0.12s, border-color 0.12s;
}

.tb-btn:hover {
  background: var(--hover);
  color: var(--text);
}

.tb-code-btn {
  background: var(--surface);
  border-color: var(--border-strong);
  padding: 0 8px;
  color: var(--text-2);
  font-weight: 500;
}

.tb-code-btn:hover {
  background: #f8fafc;
  border-color: #94a3b8;
}

.tb-sep {
  width: 1px;
  height: 14px;
  background: var(--border-strong);
  margin: 0 4px;
}

.tb-glyph {
  font-family: Georgia, "Times New Roman", serif;
  font-size: 13.5px;
  line-height: 1;
}

.tb-italic {
  font-style: italic;
}

.tb-underline {
  text-decoration: underline;
}

.tb-script {
  font-family: var(--sans);
  font-size: 12px;
}

.rich-textarea {
  width: 100%;
  min-height: 196px;
  border: none !important;
  border-radius: 0 !important;
  box-shadow: none !important;
  padding: 12px 14px !important;
  font-size: 13.5px !important;
  line-height: 1.65;
  resize: vertical;
  display: block;
}

.rich-preview-body {
  min-height: 196px;
  max-height: 360px;
  overflow-y: auto;
  padding: 14px 16px;
  background: var(--surface);
}
</style>
