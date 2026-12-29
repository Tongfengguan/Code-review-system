<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import type { AssignmentListItemResponse } from "@/types/api";
import { listAssignmentsApi } from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import AssignmentFormDrawer from "@/components/teacher/AssignmentFormDrawer.vue";
import SolutionForumDrawer from "@/components/SolutionForumDrawer.vue";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";
import {
  formatEntryModeHint,
  formatLanguageLabel,
  formatShortDateTime,
  getDeadlineCountdown,
} from "@/utils/format";

type ManageFilterKey = "all" | "published" | "draft" | "has_pending";

const router = useRouter();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const assignments = ref<AssignmentListItemResponse[]>([]);
const activeFilter = ref<ManageFilterKey>("all");
const searchKeyword = ref<string>("");

const drawerOpen = ref<boolean>(false);
const editingAssignmentId = ref<string | null>(null);
const solutionDrawerOpen = ref<boolean>(false);
const activeSolutionAssignment = ref<AssignmentListItemResponse | null>(null);

const publishedCount = computed<number>(
  () => assignments.value.filter((a) => a.is_published).length
);

const draftCount = computed<number>(
  () => assignments.value.filter((a) => !a.is_published).length
);

const withPendingCount = computed<number>(
  () => assignments.value.filter((a) => a.pending_teacher_count > 0).length
);

const filterTabs = computed(() => [
  { key: "all" as const, label: `全部作业 (${assignments.value.length})` },
  { key: "published" as const, label: `已发布 (${publishedCount.value})` },
  { key: "draft" as const, label: `草稿 (${draftCount.value})` },
  { key: "has_pending" as const, label: `有待终审 (${withPendingCount.value})` },
]);

const filteredAssignments = computed<AssignmentListItemResponse[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase();
  return assignments.value.filter((item) => {
    if (activeFilter.value === "published" && !item.is_published) return false;
    if (activeFilter.value === "draft" && item.is_published) return false;
    if (activeFilter.value === "has_pending" && item.pending_teacher_count <= 0) {
      return false;
    }
    if (kw) {
      const langLabel = formatLanguageLabel(item.language).toLowerCase();
      if (
        !item.title.toLowerCase().includes(kw) &&
        !langLabel.includes(kw) &&
        !item.language.toLowerCase().includes(kw)
      ) {
        return false;
      }
    }
    return true;
  });
});

async function fetchAssignments(): Promise<void> {
  loading.value = true;
  errorMsg.value = "";
  try {
    assignments.value = await listAssignmentsApi();
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载教师作业列表失败，请检查后端连接");
  } finally {
    loading.value = false;
  }
}

function openCreateDrawer(): void {
  editingAssignmentId.value = null;
  drawerOpen.value = true;
}

function openEditDrawer(assignmentId: string): void {
  editingAssignmentId.value = assignmentId;
  drawerOpen.value = true;
}

function openSolutionDrawer(item: AssignmentListItemResponse): void {
  activeSolutionAssignment.value = item;
  solutionDrawerOpen.value = true;
}

function goStats(assignmentId: string): void {
  void router.push(`/teacher/assignments/${encodeURIComponent(assignmentId)}/stats`);
}

function goReviewQueue(assignmentId: string): void {
  void router.push({
    path: "/teacher/queue",
    query: { assignment_id: assignmentId },
  });
}

function handleDrawerSaved(): void {
  void fetchAssignments();
}

onMounted(() => {
  void fetchAssignments();
});
</script>

<template>
  <div class="manage-page">
    <TeacherTopbar active-tab="assignments" />

    <main class="page-wrap">
      <div class="page-top">
        <div>
          <h1>公开题管理</h1>
          <p class="page-subtitle">
            管理面向全平台「公开题库」的开放训练题与独立课程题；分班套题请前往「私有题库」与「作业组卷」
          </p>
        </div>

        <div class="top-acts">
          <button
            type="button"
            class="ec-btn ec-btn-ghost ec-btn-sm"
            :disabled="loading"
            @click="fetchAssignments"
          >
            <AppIcon name="refresh" :size="13" />
            刷新
          </button>
          <button type="button" class="ec-btn ec-btn-primary create-btn" @click="openCreateDrawer">
            + 新建公开题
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

        <div class="ec-search-wrap manage-search-wrap">
          <AppIcon name="search" :size="14" class="ec-search-ico" />
          <input
            v-model="searchKeyword"
            class="ec-search-inp"
            type="text"
            placeholder="搜索题名或语言 (Python / C / C++)..."
          />
        </div>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchAssignments" />

      <!-- 8 列精简为 6 列，单行操作列（学情统计 + ··· 菜单，彻底消灭双行换行按钮） -->
      <div v-loading="loading" class="ec-table-card">
        <table class="ec-table manage-table">
          <thead>
            <tr>
              <th>题目名称与评测规格</th>
              <th style="width: 88px">语言</th>
              <th style="width: 140px">状态 · 门槛</th>
              <th style="width: 148px">通过 / 参与 · 待审</th>
              <th style="width: 122px">截止时间</th>
              <th style="width: 140px; text-align: right">操作</th>
            </tr>
          </thead>

          <tbody>
            <tr v-if="!loading && filteredAssignments.length === 0">
              <td colspan="6" class="ec-empty-td">
                暂无符合当前筛选条件的公开练习题，点击右上角「+ 新建公开题」开始发题
              </td>
            </tr>

            <tr v-for="item in filteredAssignments" :key="item.id">
              <td>
                <div class="tlink" @click="goStats(item.id)">
                  {{ item.title }}
                </div>
                <div class="spec-sub">
                  {{ formatEntryModeHint(item.language, item.entry_signature) }}
                </div>
              </td>

              <td>
                <span class="ec-badge b-gray ec-mono">
                  {{ formatLanguageLabel(item.language) }}
                </span>
              </td>

              <td>
                <div class="meta-stack">
                  <span
                    class="ec-badge"
                    :class="item.is_published ? 'b-green' : 'b-gray'"
                  >
                    {{ item.is_published ? "已发布" : "草稿" }}
                  </span>
                  <span v-if="item.is_public_training" class="ec-badge b-green">
                    AC/WA
                  </span>
                  <span v-else class="policy-sub ec-mono">
                    ≥{{ item.ai_pass_threshold }}/{{ item.max_score }}
                  </span>
                </div>
              </td>

              <td class="num-cell">
                <div class="meta-stack">
                  <span><strong>{{ item.passed_count }}</strong> / {{ item.participant_count }} 人</span>
                  <button
                    v-if="!item.is_public_training && item.pending_teacher_count > 0"
                    type="button"
                    class="ec-badge b-blue pending-jump-btn"
                    @click="goReviewQueue(item.id)"
                  >
                    待审 {{ item.pending_teacher_count }}
                  </button>
                </div>
              </td>

              <td>
                <template v-if="item.deadline">
                  <div class="dl-main ec-mono">{{ formatShortDateTime(item.deadline) }}</div>
                  <div
                    class="dl-sub"
                    :class="{ urgent: getDeadlineCountdown(item.deadline).urgent }"
                  >
                    {{ getDeadlineCountdown(item.deadline).text }}
                  </div>
                </template>
                <template v-else>
                  <div class="dl-main">长期开放</div>
                  <div class="dl-sub">日常训练</div>
                </template>
              </td>

              <td class="action-td">
                <div class="manage-row-actions">
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    :class="item.pending_teacher_count > 0 ? 'ec-btn-primary' : ''"
                    @click="item.pending_teacher_count > 0 ? goReviewQueue(item.id) : goStats(item.id)"
                  >
                    {{ item.pending_teacher_count > 0 ? "去核验" : "学情统计" }}
                  </button>
                  <el-dropdown trigger="click" placement="bottom-end">
                    <button type="button" class="ec-btn ec-btn-sm more-icon-btn" title="更多操作">
                      <AppIcon name="ellipsis" :size="14" />
                    </button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item @click="goStats(item.id)">
                          提交统计与学情
                        </el-dropdown-item>
                        <el-dropdown-item
                          v-if="!item.is_public_training"
                          @click="goReviewQueue(item.id)"
                        >
                          进入核验台
                        </el-dropdown-item>
                        <el-dropdown-item @click="openSolutionDrawer(item)">
                          题解讨论区
                        </el-dropdown-item>
                        <el-dropdown-item @click="openEditDrawer(item.id)">
                          编辑题目配置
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
      :editing-assignment-id="editingAssignmentId"
      @saved="handleDrawerSaved"
    />

    <SolutionForumDrawer
      v-if="activeSolutionAssignment"
      v-model="solutionDrawerOpen"
      :assignment-id="activeSolutionAssignment.id"
      :assignment-title="activeSolutionAssignment.title"
      :language="activeSolutionAssignment.language"
    />
  </div>
</template>

<style scoped>
.manage-page {
  min-height: 100vh;
  background: transparent;
}

.page-wrap {
  max-width: 1240px;
  margin: 0 auto;
  padding: 24px 20px 64px;
}

.manage-search-wrap {
  --ec-search-w: 280px;
}

.manage-table {
  --ec-tbl-fs: 13px;
  --ec-th-px: 10px;
  --ec-td-px: 10px;
  --ec-td-py: 12px;
}

.page-top {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
  flex-wrap: wrap;
}

.page-top h1 {
  margin: 0 0 6px;
  font-size: 23px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.02em;
}

.page-subtitle {
  margin: 0;
  font-size: 13.2px;
  color: var(--muted);
}

.create-btn {
  height: 36px;
  padding: 0 16px;
  border-radius: 9px;
}

.tlink {
  font-weight: 600;
  font-size: 14.2px;
  color: var(--text);
  cursor: pointer;
  margin-bottom: 3px;
  transition: color 0.12s ease;
}

.tlink:hover {
  color: var(--primary);
}

.spec-sub {
  font-size: 11.8px;
  color: var(--muted);
  font-family: var(--mono);
}

.num-cell {
  font-variant-numeric: tabular-nums;
}

.threshold-line {
  font-size: 13px;
  color: var(--text);
}

.policy-sub {
  font-size: 11.4px;
  color: var(--muted);
  margin-top: 2px;
}

.pending-jump-btn {
  cursor: pointer;
  transition: transform 0.12s ease, box-shadow 0.12s ease;
}

.pending-jump-btn:hover {
  transform: translateX(1.5px);
  box-shadow: var(--shadow-xs);
}

.zero-muted {
  color: var(--muted);
}

.dl-main {
  font-size: 13px;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.dl-sub {
  font-size: 11.6px;
  color: var(--muted);
  margin-top: 2px;
}

.dl-sub.urgent {
  color: var(--amber-text);
  font-weight: 600;
}

.top-acts {
  display: flex;
  align-items: center;
  gap: 8px;
}

.meta-stack {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.manage-row-actions {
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

.action-td {
  text-align: right;
}
</style>
