<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import type { AssignmentListItemResponse } from "@/types/api";
import { listAssignmentsApi } from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import AssignmentFormDrawer from "@/components/teacher/AssignmentFormDrawer.vue";
import SolutionForumDrawer from "@/components/SolutionForumDrawer.vue";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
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

const totalPendingCount = computed<number>(() =>
  assignments.value.reduce((sum, item) => sum + item.pending_teacher_count, 0)
);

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
    errorMsg.value =
      err instanceof ApiHttpError ? err.detail : "加载教师作业列表失败，请检查后端连接";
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
    <TeacherTopbar active-tab="assignments" :pending-count="totalPendingCount">
      <template #actions>
        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          :disabled="loading"
          @click="fetchAssignments"
        >
          刷新列表
        </button>
      </template>
    </TeacherTopbar>

    <main class="page-wrap">
      <div class="page-top">
        <div>
          <h1>课程作业发布与学情管理</h1>
          <p class="page-subtitle">
            支持 Python 3 函数模式与 C 11 / C++ 17 标准输入输出模式；点击题名或「提交统计」可查看全班学情与高频失败用例 Top 3
          </p>
        </div>

        <button type="button" class="ec-btn ec-btn-primary create-btn" @click="openCreateDrawer">
          + 新建课程作业
        </button>
      </div>

      <div class="toolbar-row">
        <div class="pills">
          <button
            v-for="tab in filterTabs"
            :key="tab.key"
            type="button"
            class="pill"
            :class="{ active: activeFilter === tab.key }"
            @click="activeFilter = tab.key"
          >
            {{ tab.label }}
          </button>
        </div>

        <input
          v-model="searchKeyword"
          class="search-inp"
          type="text"
          placeholder="搜索题目名称或语言 (Python / C / C++)..."
        />
      </div>

      <div v-if="errorMsg" class="err-banner">
        <span>{{ errorMsg }}</span>
        <button type="button" class="ec-btn ec-btn-sm" @click="fetchAssignments">
          重新加载
        </button>
      </div>

      <div v-loading="loading" class="card-table">
        <table class="clean-tbl">
          <thead>
            <tr>
              <th>题目名称与评测规格</th>
              <th style="width: 106px">编程语言</th>
              <th style="width: 96px">发布状态</th>
              <th style="width: 126px">AI 门槛 / 满分</th>
              <th style="width: 116px">待终审</th>
              <th style="width: 136px">已通过 / 参与</th>
              <th style="width: 142px">截止时间</th>
              <th style="width: 286px; text-align: right">操作</th>
            </tr>
          </thead>

          <tbody>
            <tr v-if="!loading && filteredAssignments.length === 0">
              <td colspan="8" class="empty-td">
                暂无符合当前筛选条件的课程作业，点击右上角「+ 新建课程作业」开始发题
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
                <span
                  class="ec-badge"
                  :class="item.is_published ? 'b-green' : 'b-gray'"
                >
                  {{ item.is_published ? "已发布" : "草稿" }}
                </span>
              </td>

              <td class="num-cell">
                <div class="threshold-line">
                  ≥ <strong>{{ item.ai_pass_threshold }}</strong> / {{ item.max_score }} 分
                </div>
                <div class="policy-sub">
                  {{
                    item.policy_level === "strict_socratic"
                      ? "严格启发"
                      : "适度引导"
                  }}
                </div>
              </td>

              <td class="num-cell">
                <button
                  v-if="item.pending_teacher_count > 0"
                  type="button"
                  class="ec-badge b-blue pending-jump-btn"
                  @click="goReviewQueue(item.id)"
                >
                  {{ item.pending_teacher_count }} 份待审 →
                </button>
                <span v-else class="zero-muted">0</span>
              </td>

              <td class="num-cell">
                <strong>{{ item.passed_count }}</strong> / {{ item.participant_count }} 人
              </td>

              <td>
                <template v-if="item.deadline">
                  <div class="dl-main">{{ formatShortDateTime(item.deadline) }}</div>
                  <div
                    class="dl-sub"
                    :class="{ urgent: getDeadlineCountdown(item.deadline).urgent }"
                  >
                    {{ getDeadlineCountdown(item.deadline).text }}
                  </div>
                </template>
                <template v-else>
                  <div class="dl-main">不限时间</div>
                  <div class="dl-sub">公开日常训练</div>
                </template>
              </td>

              <td class="action-td">
                <div class="row-actions">
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    @click="goStats(item.id)"
                  >
                    提交统计
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    :class="{ 'ec-btn-primary': item.pending_teacher_count > 0 }"
                    @click="goReviewQueue(item.id)"
                  >
                    去核验
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    @click="openSolutionDrawer(item)"
                  >
                    题解区
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    @click="openEditDrawer(item.id)"
                  >
                    编辑配置
                  </button>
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
  background: var(--bg);
}

.page-wrap {
  max-width: 1180px;
  margin: 0 auto;
  padding: 28px 24px 64px;
}

.page-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
  flex-wrap: wrap;
}

.page-top h1 {
  margin: 0 0 4px;
  font-size: 21px;
  font-weight: 700;
  color: var(--text);
}

.page-subtitle {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}

.create-btn {
  height: 36px;
  padding: 0 16px;
}

.toolbar-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.pill {
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-2);
  padding: 6px 14px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.14s;
}

.pill:hover {
  border-color: var(--border-strong);
  color: var(--text);
}

.pill.active {
  background: var(--text);
  border-color: var(--text);
  color: #ffffff;
  font-weight: 600;
}

.search-inp {
  height: 34px;
  width: 264px;
  padding: 0 12px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--surface);
  font-size: 13px;
  color: var(--text);
}

.search-inp:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.err-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 15px;
  margin-bottom: 14px;
  border-radius: 9px;
  background: var(--red-soft);
  border: 1px solid #fecaca;
  color: var(--red-text);
  font-size: 13px;
}

.card-table {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow-x: auto;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.03);
}

.clean-tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: 13.8px;
}

.clean-tbl th {
  text-align: left;
  padding: 12px 15px;
  font-size: 12.3px;
  font-weight: 600;
  color: var(--muted);
  background: #f8fafc;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}

.clean-tbl td {
  padding: 13px 15px;
  border-bottom: 1px solid #f1f5f9;
  vertical-align: middle;
}

.clean-tbl tr:last-child td {
  border-bottom: none;
}

.clean-tbl tbody tr:hover {
  background: #f8fbff;
}

.tlink {
  font-weight: 600;
  font-size: 14.3px;
  color: var(--text);
  cursor: pointer;
  margin-bottom: 2px;
}

.tlink:hover {
  color: var(--primary);
}

.spec-sub {
  font-size: 12px;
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
  font-size: 11.6px;
  color: var(--muted);
  margin-top: 1px;
}

.pending-jump-btn {
  border: none;
  cursor: pointer;
  transition: transform 0.12s;
}

.pending-jump-btn:hover {
  transform: translateX(1px);
}

.zero-muted {
  color: var(--muted);
}

.dl-main {
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.dl-sub {
  font-size: 11.8px;
  color: var(--muted);
  margin-top: 2px;
}

.dl-sub.urgent {
  color: var(--amber-text);
  font-weight: 600;
}

.action-td {
  text-align: right;
}

.row-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.empty-td {
  text-align: center;
  padding: 44px 16px !important;
  color: var(--muted);
}
</style>
