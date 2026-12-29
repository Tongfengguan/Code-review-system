<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { AssignmentLanguage, BankProblemListItemResponse } from "@/types/api";
import {
  cloneTeacherBankProblemApi,
  deleteTeacherBankProblemApi,
  listTeacherBankProblemsApi,
  publishTeacherBankProblemToPublicApi,
} from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import {
  formatEntryModeHint,
  formatLanguageLabel,
  formatShortDateTime,
} from "@/utils/format";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import AssignmentFormDrawer from "@/components/teacher/AssignmentFormDrawer.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";

type BankFilterKey = "all" | "ready" | "draft";

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const problems = ref<BankProblemListItemResponse[]>([]);
const activeFilter = ref<BankFilterKey>("all");
const langFilter = ref<"" | AssignmentLanguage>("");
const searchKeyword = ref<string>("");

const drawerOpen = ref<boolean>(false);
const editingProblemId = ref<string | null>(null);

const readyCount = computed<number>(
  () => problems.value.filter((p) => p.bank_status === "ready").length
);
const draftCount = computed<number>(
  () => problems.value.filter((p) => p.bank_status === "draft").length
);

const filterTabs = computed(() => [
  { key: "all" as const, label: `全部题目 (${problems.value.length})` },
  { key: "ready" as const, label: `已完成 · 可组卷 (${readyCount.value})` },
  { key: "draft" as const, label: `编辑中 · 草稿 (${draftCount.value})` },
]);

const filteredProblems = computed<BankProblemListItemResponse[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase();
  return problems.value.filter((p) => {
    if (activeFilter.value !== "all" && p.bank_status !== activeFilter.value) return false;
    if (langFilter.value && p.language !== langFilter.value) return false;
    if (kw) {
      const langLabel = formatLanguageLabel(p.language).toLowerCase();
      if (!p.title.toLowerCase().includes(kw) && !langLabel.includes(kw)) return false;
    }
    return true;
  });
});

async function fetchBankProblems(): Promise<void> {
  loading.value = true;
  errorMsg.value = "";
  try {
    problems.value = await listTeacherBankProblemsApi();
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载教师私有题库失败");
  } finally {
    loading.value = false;
  }
}

function openCreateDrawer(): void {
  editingProblemId.value = null;
  drawerOpen.value = true;
}

function openEditDrawer(problemId: string): void {
  editingProblemId.value = problemId;
  drawerOpen.value = true;
}

async function handleClone(item: BankProblemListItemResponse): Promise<void> {
  try {
    const cloned = await cloneTeacherBankProblemApi(item.id);
    ElMessage.success(`已复制为草稿「${cloned.title}」`);
    await fetchBankProblems();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "复制题目失败"));
  }
}

async function handlePublishToPublic(item: BankProblemListItemResponse): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定将「${item.title}」生成一份独立快照并发布至「公开题库」（日常训练模式：仅判 AC/WA、免教师核验）吗？不会影响你的私有题库原题。`,
      "发布至公开日常训练题库",
      { confirmButtonText: "确认发布", cancelButtonText: "取消", type: "info" }
    );
    const pub = await publishTeacherBankProblemToPublicApi(item.id);
    ElMessage.success(`已成功发布至公开日常训练题库：「${pub.title}」`);
  } catch (err: unknown) {
    if (err !== "cancel") {
      ElMessage.error(getApiErrorMessage(err, "发布至公开题库失败"));
    }
  }
}

async function handleDelete(item: BankProblemListItemResponse): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定从私有题库删除「${item.title}」吗？${
        item.used_in_sets_count > 0
          ? `（该题曾被 ${item.used_in_sets_count} 套作业快照拉取，删除原题不会影响已发布的套题）`
          : ""
      }`,
      "删除题库题目",
      { confirmButtonText: "确认删除", cancelButtonText: "取消", type: "warning" }
    );
    await deleteTeacherBankProblemApi(item.id);
    ElMessage.success("已从私有题库删除");
    await fetchBankProblems();
  } catch (err: unknown) {
    if (err !== "cancel") {
      ElMessage.error(getApiErrorMessage(err, "删除失败"));
    }
  }
}

onMounted(() => {
  void fetchBankProblems();
});
</script>

<template>
  <div class="bank-page">
    <TeacherTopbar active-tab="bank" />

    <main class="page-wrap">
      <div class="page-top">
        <div>
          <div class="title-row">
            <h1>教师私有题库</h1>
            <span class="ec-badge b-amber">
              <AppIcon name="lock" :size="12" />
              仅本人可见 · 学生端完全隔离
            </span>
          </div>
          <p class="page-subtitle">
            管理编辑中的草稿题与就绪题；可在「作业组卷」中按快照拉取「已完成」题目发布给班级
          </p>
        </div>

        <div class="top-acts">
          <button
            type="button"
            class="ec-btn ec-btn-ghost ec-btn-sm"
            :disabled="loading"
            @click="fetchBankProblems"
          >
            <AppIcon name="refresh" :size="13" />
            刷新
          </button>
          <button type="button" class="ec-btn ec-btn-primary" @click="openCreateDrawer">
            + 新建题库题目
          </button>
        </div>
      </div>

      <div class="ec-filter-bar">
        <div class="ec-pills">
          <button
            v-for="tab in filterTabs"
            :key="tab.key"
            type="button"
            class="ec-pill"
            :class="{ active: activeFilter === tab.key }"
            @click="activeFilter = tab.key"
          >
            {{ tab.label }}
          </button>
        </div>

        <div class="right-filters">
          <select v-model="langFilter" class="lang-select">
            <option value="">全部语言</option>
            <option value="python">Python 3</option>
            <option value="c">C 11</option>
            <option value="cpp">C++ 17</option>
          </select>

          <div class="ec-search-wrap">
            <AppIcon name="search" :size="14" class="ec-search-ico" />
            <input
              v-model="searchKeyword"
              class="ec-search-inp"
              type="text"
              placeholder="搜索题库题名或语言..."
            />
          </div>
        </div>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchBankProblems" />

      <!-- 8 列精简为 6 列，4 个操作按钮收口为 编辑 + ··· -->
      <div v-loading="loading" class="ec-table-card">
        <table class="ec-table">
          <thead>
            <tr>
              <th>题目名称与评测规格</th>
              <th style="width: 92px">语言</th>
              <th style="width: 90px">状态</th>
              <th style="width: 175px">用例 · AI 门槛</th>
              <th style="width: 146px">引用 · 最近编辑</th>
              <th style="width: 118px; text-align: right">操作</th>
            </tr>
          </thead>

          <tbody>
            <tr v-if="!loading && filteredProblems.length === 0">
              <td colspan="6" class="ec-empty-td">
                私有题库暂无匹配题目，点击右上角「+ 新建题库题目」开始出题（支持先存为编辑中草稿）
              </td>
            </tr>

            <tr v-for="item in filteredProblems" :key="item.id">
              <td>
                <div class="prob-title" @click="openEditDrawer(item.id)">
                  {{ item.title }}
                </div>
                <div class="prob-sub">
                  {{ formatEntryModeHint(item.language, item.entry_signature) }}
                </div>
              </td>
              <td>
                <span class="ec-badge b-gray ec-mono">{{ formatLanguageLabel(item.language) }}</span>
              </td>
              <td>
                <span
                  class="ec-badge"
                  :class="item.bank_status === 'ready' ? 'b-green' : 'b-amber'"
                >
                  {{ item.bank_status === "ready" ? "已完成" : "编辑中" }}
                </span>
              </td>
              <td class="ec-mono muted nowrap-cell">
                公开 {{ item.public_case_count }} / 隐藏 {{ item.hidden_case_count }} · ≥{{ item.ai_pass_threshold }}
              </td>
              <td>
                <div class="ref-cell">
                  <span
                    class="ec-badge"
                    :class="item.used_in_sets_count > 0 ? 'b-blue' : 'b-gray'"
                  >
                    {{ item.used_in_sets_count }} 套题
                  </span>
                  <span class="muted small-time ec-mono">{{ formatShortDateTime(item.updated_at) }}</span>
                </div>
              </td>
              <td style="text-align: right">
                <div class="row-actions">
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    @click="openEditDrawer(item.id)"
                  >
                    编辑
                  </button>
                  <el-dropdown trigger="click" placement="bottom-end">
                    <button type="button" class="ec-btn ec-btn-sm more-icon-btn" title="更多操作">
                      <AppIcon name="ellipsis" :size="14" />
                    </button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item @click="handleClone(item)">
                          复制草稿副本
                        </el-dropdown-item>
                        <el-dropdown-item
                          v-if="item.bank_status === 'ready'"
                          @click="handlePublishToPublic(item)"
                        >
                          发布至公开题库
                        </el-dropdown-item>
                        <el-dropdown-item divided @click="handleDelete(item)">
                          <span class="danger-text">删除题目</span>
                        </el-dropdown-item>
                      </el-dropdown-menu>
                    </template>
                  </el-dropdown>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </main>

    <AssignmentFormDrawer
      v-model="drawerOpen"
      :editing-assignment-id="editingProblemId"
      mode="bank"
      @saved="fetchBankProblems"
    />
  </div>
</template>

<style scoped>
.bank-page {
  min-height: 100vh;
  background: var(--bg);
}

.page-wrap {
  max-width: 1240px;
  margin: 0 auto;
  padding: 22px 24px 40px;
}

.page-top {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}

.title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 4px;
}

.title-row h1 {
  margin: 0;
  font-size: 21px;
  font-weight: 700;
  color: var(--text);
}

.page-subtitle {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}

.right-filters {
  display: flex;
  align-items: center;
  gap: 8px;
}

.lang-select {
  height: 34px;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0 10px;
  background: var(--surface);
  color: var(--text);
  font-size: 12.8px;
}

.prob-title {
  font-weight: 600;
  color: var(--text);
  cursor: pointer;
}

.prob-title:hover {
  color: var(--primary);
}

.prob-sub {
  margin-top: 2px;
  font-size: 12px;
  color: var(--muted);
}

.top-acts {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ref-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}

.small-time {
  font-size: 11.4px;
}

.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: nowrap;
  white-space: nowrap;
  gap: 5px;
}

.more-icon-btn {
  width: 29px;
  padding: 0;
}

.muted {
  color: var(--muted);
}

.nowrap-cell {
  white-space: nowrap;
  font-size: 12.4px;
}

.danger-text {
  color: var(--red-text);
}
</style>
