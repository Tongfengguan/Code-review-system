<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type {
  AssignmentLanguage,
  SolutionListResponse,
  SolutionPostItemResponse,
} from "@/types/api";
import {
  createAssignmentSolutionApi,
  deleteAssignmentSolutionApi,
  listAssignmentSolutionsApi,
  updateAssignmentSolutionApi,
} from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { formatLanguageLabel, formatShortDateTime } from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";
import AppIcon from "@/components/AppIcon.vue";

const props = defineProps<{
  modelValue: boolean;
  assignmentId: string;
  assignmentTitle: string;
  language: AssignmentLanguage;
  defaultCode?: string;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", val: boolean): void;
}>();

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (v) => emit("update:modelValue", v),
});

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const data = ref<SolutionListResponse | null>(null);

// 发布 / 编辑表单状态
const editorVisible = ref<boolean>(false);
const editingPostId = ref<string | null>(null);
const formTitle = ref<string>("");
const formContentMd = ref<string>("");
const formCode = ref<string>("");
const previewMd = ref<boolean>(false);
const submitting = ref<boolean>(false);

const safePreviewHtml = computed<string>(() => renderSafeMarkdown(formContentMd.value));

async function fetchSolutions(): Promise<void> {
  if (!props.assignmentId) return;
  loading.value = true;
  errorMsg.value = "";
  try {
    data.value = await listAssignmentSolutionsApi(props.assignmentId);
  } catch (err: unknown) {
    errorMsg.value = err instanceof ApiHttpError ? err.detail : "加载题解区失败，请稍后重试";
  } finally {
    loading.value = false;
  }
}

watch(
  () => [props.modelValue, props.assignmentId] as const,
  ([isOpen, asgId]) => {
    if (isOpen && asgId) {
      editorVisible.value = false;
      editingPostId.value = null;
      void fetchSolutions();
    }
  }
);

function openCreateForm(): void {
  editingPostId.value = null;
  formTitle.value = "";
  formContentMd.value =
    "### 解题思路\n简述你的核心算法思路与边界处理方式。\n\n### 复杂度分析\n- 时间复杂度：`O(...)`\n- 空间复杂度：`O(...)`";
  formCode.value = props.defaultCode?.trim() ? props.defaultCode : "";
  previewMd.value = false;
  editorVisible.value = true;
}

function openEditForm(post: SolutionPostItemResponse): void {
  editingPostId.value = post.id;
  formTitle.value = post.title;
  formContentMd.value = post.content_md;
  formCode.value = post.code;
  previewMd.value = false;
  editorVisible.value = true;
}

function cancelEditor(): void {
  editorVisible.value = false;
  editingPostId.value = null;
}

function fillFromWorkbench(): void {
  if (!props.defaultCode?.trim()) {
    ElMessage.info("当前编辑器暂无可填入的代码");
    return;
  }
  formCode.value = props.defaultCode;
  ElMessage.success("已填入当前编辑器代码");
}

async function handleSubmitPost(): Promise<void> {
  if (submitting.value) return;
  const title = formTitle.value.trim();
  const contentMd = formContentMd.value.trim();
  const code = formCode.value;

  if (!title || !contentMd || !code.trim()) {
    ElMessage.warning("请完整填写题解标题、解题思路与分享代码");
    return;
  }

  submitting.value = true;
  try {
    if (editingPostId.value) {
      await updateAssignmentSolutionApi(props.assignmentId, editingPostId.value, {
        title,
        content_md: contentMd,
        code,
      });
      ElMessage.success("题解已更新");
    } else {
      await createAssignmentSolutionApi(props.assignmentId, {
        title,
        content_md: contentMd,
        code,
      });
      ElMessage.success("题解发布成功");
    }
    editorVisible.value = false;
    editingPostId.value = null;
    await fetchSolutions();
  } catch (err: unknown) {
    ElMessage.error(err instanceof ApiHttpError ? err.detail : "保存题解失败，请稍后重试");
  } finally {
    submitting.value = false;
  }
}

async function handleDeletePost(post: SolutionPostItemResponse): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除题解《${post.title}》吗？删除后不可恢复。`,
      "删除题解确认",
      {
        type: "warning",
        confirmButtonText: "确认删除",
        cancelButtonText: "取消",
      }
    );
  } catch {
    return;
  }

  try {
    await deleteAssignmentSolutionApi(props.assignmentId, post.id);
    ElMessage.success("题解已删除");
    await fetchSolutions();
  } catch (err: unknown) {
    ElMessage.error(err instanceof ApiHttpError ? err.detail : "删除题解失败");
  }
}

async function handleCopyCode(code: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(code);
    ElMessage.success("代码已复制到剪贴板");
  } catch {
    ElMessage.warning("浏览器不支持一键复制，请手动选中复制");
  }
}
</script>

<template>
  <el-drawer
    v-model="visible"
    size="700px"
    append-to-body
    :title="`题解区 · ${assignmentTitle}`"
  >
    <div v-loading="loading" class="sol-shell">
      <div v-if="errorMsg" class="sol-error-bar">
        <span>{{ errorMsg }}</span>
        <button type="button" class="ec-btn ec-btn-sm" @click="fetchSolutions">重试</button>
      </div>

      <!-- 未解锁锁态提示 -->
      <div v-else-if="data && !data.can_access" class="sol-locked-card">
        <div class="locked-icon-wrap">
          <AppIcon name="lock" :size="24" />
        </div>
        <h3>题解区暂未解锁</h3>
        <p>{{ data.access_reason }}</p>
      </div>

      <!-- 已解锁内容区 -->
      <template v-else-if="data">
        <div class="sol-toolbar">
          <div class="sol-meta">
            <span class="ec-badge b-blue ec-mono">{{ formatLanguageLabel(language) }}</span>
            <span class="sol-count">共 {{ data.total }} 篇题解分享</span>
          </div>

          <div class="sol-actions">
            <button
              type="button"
              class="ec-btn ec-btn-ghost ec-btn-sm"
              :disabled="loading"
              @click="fetchSolutions"
            >
              刷新
            </button>
            <button
              v-if="data.can_post && !editorVisible"
              type="button"
              class="ec-btn ec-btn-primary ec-btn-sm"
              @click="openCreateForm"
            >
              + 发布题解
            </button>
          </div>
        </div>

        <!-- 发布 / 编辑题解表单 -->
        <div v-if="editorVisible" class="sol-editor-card">
          <div class="editor-head">
            <strong>{{ editingPostId ? "编辑我的题解" : "分享我的做法与代码" }}</strong>
            <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="cancelEditor">
              取消
            </button>
          </div>

          <div class="fg">
            <label><span>题解标题 *</span></label>
            <input
              v-model="formTitle"
              type="text"
              maxlength="128"
              placeholder="例如：双指针 O(n) 一次遍历解法"
            />
          </div>

          <div class="fg">
            <label>
              <span>解题思路与做法说明 (Markdown) *</span>
              <button
                type="button"
                class="ec-btn ec-btn-ghost ec-btn-sm"
                @click="previewMd = !previewMd"
              >
                {{ previewMd ? "返回编辑" : "预览" }}
              </button>
            </label>
            <div
              v-if="previewMd"
              class="md-preview ec-markdown-prose"
              v-html="safePreviewHtml"
            ></div>
            <textarea
              v-else
              v-model="formContentMd"
              rows="5"
              placeholder="分享你的算法思路、踩坑点与复杂度分析（支持 Markdown）..."
            ></textarea>
          </div>

          <div class="fg">
            <label>
              <span>完整代码 ({{ formatLanguageLabel(language) }}) *</span>
              <button
                v-if="defaultCode"
                type="button"
                class="ec-btn ec-btn-ghost ec-btn-sm"
                @click="fillFromWorkbench"
              >
                填入当前工作台代码
              </button>
            </label>
            <textarea
              v-model="formCode"
              class="code-inp"
              rows="8"
              placeholder="粘贴你的完整通过代码..."
            ></textarea>
          </div>

          <div class="editor-foot">
            <button
              type="button"
              class="ec-btn ec-btn-primary"
              :disabled="submitting"
              @click="handleSubmitPost"
            >
              {{ submitting ? "保存中..." : editingPostId ? "保存修改" : "发布题解" }}
            </button>
          </div>
        </div>

        <!-- 题解列表 -->
        <div v-if="data.items.length === 0 && !editorVisible" class="sol-empty">
          <p>暂无同学发布题解，快来抢沙发分享你的解题思路与代码吧！</p>
        </div>

        <div v-else class="sol-list">
          <article v-for="post in data.items" :key="post.id" class="sol-card">
            <header class="sol-card-head">
              <div class="sol-title-row">
                <h4>{{ post.title }}</h4>
                <div class="sol-card-ops">
                  <button
                    v-if="post.can_edit"
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm"
                    @click="openEditForm(post)"
                  >
                    编辑
                  </button>
                  <button
                    v-if="post.can_delete"
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm danger-text"
                    @click="handleDeletePost(post)"
                  >
                    删除
                  </button>
                </div>
              </div>

              <div class="sol-author-row">
                <span class="author-name">{{ post.author_display_name }}</span>
                <span
                  class="ec-badge"
                  :class="post.author_role === 'teacher' ? 'b-blue' : 'b-gray'"
                >
                  {{ post.author_role === "teacher" ? "教师" : post.author_student_no || "学生" }}
                </span>
                <span class="post-time">
                  发布于 {{ formatShortDateTime(post.created_at) }}
                </span>
              </div>
            </header>

            <div
              class="sol-md ec-markdown-prose"
              v-html="renderSafeMarkdown(post.content_md)"
            ></div>

            <div class="sol-code-box">
              <div class="sol-code-bar">
                <span class="ec-mono">{{ formatLanguageLabel(post.language) }}</span>
                <button
                  type="button"
                  class="copy-btn"
                  @click="handleCopyCode(post.code)"
                >
                  复制代码
                </button>
              </div>
              <pre class="sol-pre"><code>{{ post.code }}</code></pre>
            </div>
          </article>
        </div>
      </template>
    </div>
  </el-drawer>
</template>

<style scoped>
.sol-shell {
  padding: 4px 2px 24px;
  display: flex;
  flex-direction: column;
  gap: 15px;
  min-height: 260px;
}

.sol-error-bar {
  padding: 10px 14px;
  border-radius: 10px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
}

.sol-locked-card {
  margin-top: 28px;
  padding: 32px 22px;
  border-radius: 14px;
  border: 1px dashed var(--border-strong);
  background: #fafbfd;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.locked-icon-wrap {
  width: 50px;
  height: 50px;
  border-radius: 14px;
  background: linear-gradient(135deg, var(--primary-soft) 0%, var(--blush-soft) 100%);
  border: 1.5px solid var(--primary-border);
  color: var(--primary-hover);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.sol-locked-card h3 {
  margin: 0;
  font-size: 16.5px;
  color: var(--text);
}

.sol-locked-card p {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
  max-width: 420px;
  line-height: 1.65;
}

.sol-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border-subtle);
}

.sol-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}

.sol-count {
  font-size: 13px;
  color: var(--text-2);
  font-weight: 600;
}

.sol-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.sol-editor-card {
  border: 1px solid var(--primary-border);
  background: var(--subtle-2);
  border-radius: 12px;
  padding: 15px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.editor-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 14px;
  color: var(--text);
}

.fg {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.fg label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
}

.fg input,
.fg textarea {
  width: 100%;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 8px 11px;
  font-size: 13px;
  background: var(--surface);
  color: var(--text);
  outline: none;
  transition: border-color 0.14s, box-shadow 0.14s;
}

.fg input:focus,
.fg textarea:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.code-inp {
  font-family: var(--mono);
  font-size: 12.4px !important;
  line-height: 1.55;
  background: var(--ed-bg) !important;
  color: var(--ed-text) !important;
  border-color: var(--ed-border) !important;
}

.md-preview {
  min-height: 110px;
  padding: 11px 13px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
}

.editor-foot {
  display: flex;
  justify-content: flex-end;
}

.sol-empty {
  padding: 40px 18px;
  text-align: center;
  color: var(--muted);
  font-size: 13.2px;
  border: 1px dashed var(--border-strong);
  background: #fafbfd;
  border-radius: 12px;
}

.sol-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sol-card {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 15px 16px;
  background: var(--surface);
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.sol-title-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.sol-title-row h4 {
  margin: 0;
  font-size: 15.2px;
  color: var(--text);
  letter-spacing: -0.01em;
}

.sol-card-ops {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.danger-text {
  color: var(--red-text);
}

.sol-author-row {
  margin-top: 5px;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--muted);
}

.author-name {
  font-weight: 600;
  color: var(--text-2);
}

.sol-md {
  font-size: 13.2px;
}

.sol-code-box {
  border-radius: 9px;
  overflow: hidden;
  border: 1px solid var(--ed-border);
  background: var(--ed-bg);
}

.sol-code-bar {
  padding: 7px 11px;
  background: var(--ed-bar);
  color: #cbd5e1;
  font-size: 11.6px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.copy-btn {
  border: 1px solid rgba(148, 163, 184, 0.35);
  background: transparent;
  color: #e2e8f0;
  border-radius: 5px;
  padding: 2px 9px;
  font-size: 11.4px;
  cursor: pointer;
  transition: background-color 0.14s;
}

.copy-btn:hover {
  background: rgba(148, 163, 184, 0.2);
}

.sol-pre {
  margin: 0;
  padding: 11px 13px;
  color: var(--ed-text);
  font-family: var(--mono);
  font-size: 12.4px;
  line-height: 1.58;
  overflow-x: auto;
  max-height: 360px;
}
</style>
