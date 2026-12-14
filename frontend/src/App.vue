<script setup lang="ts">
import type { AssignmentLanguage, UserRole } from "@/types/api";

const supportedLanguages: readonly AssignmentLanguage[] = ["python", "c", "cpp"];
const supportedRoles: readonly UserRole[] = ["student", "teacher"];
</script>

<template>
  <div class="educode-app-shell">
    <main class="educode-bootstrap-card">
      <h1>EduCode 课程作业 AI 代码评审系统</h1>
      <p>
        工程底座与前后端契约已就绪（支持角色：{{ supportedRoles.join(" / ") }}；支持语言：{{
          supportedLanguages.join(" / ").toUpperCase()
        }}）。
      </p>
    </main>
  </div>
</template>

<style>
:root {
  --el-color-primary: #2563eb;
  --el-border-radius-base: 6px;
  --educode-bg: #f8fafc;
  --educode-surface: #ffffff;
  --educode-border: #e2e8f0;
  --educode-text: #0f172a;
  --educode-text-secondary: #475569;
  --educode-editor-bg: #1e1e1e;
  --educode-editor-bar: #252526;
}

* {
  box-sizing: border-box;
}

html,
body,
#app {
  margin: 0;
  padding: 0;
  width: 100%;
  height: 100%;
  background: var(--educode-bg);
  color: var(--educode-text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei",
    sans-serif;
}
</style>

<style scoped>
.educode-app-shell {
  min-height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}

.educode-bootstrap-card {
  max-width: 560px;
  padding: 24px 28px;
  background: var(--educode-surface);
  border: 1px solid var(--educode-border);
  border-radius: 8px;
}

.educode-bootstrap-card h1 {
  margin: 0 0 8px;
  font-size: 18px;
  font-weight: 600;
}

.educode-bootstrap-card p {
  margin: 0;
  font-size: 13.5px;
  color: var(--educode-text-secondary);
  line-height: 1.6;
}
</style>
