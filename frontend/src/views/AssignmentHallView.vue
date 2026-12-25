<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type { AssignmentListItemResponse } from "@/types/api";
import { listAssignmentsApi } from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { useAuthStore } from "@/stores/auth";
import LeaderboardDrawer from "@/components/LeaderboardDrawer.vue";
import AppIcon from "@/components/AppIcon.vue";
import {
  formatEntryModeHint,
  formatLanguageLabel,
  formatShortDateTime,
  getDeadlineCountdown,
  getStudentStatusBadge,
} from "@/utils/format";

type HallFilterKey = "all" | "todo" | "pending" | "passed";

const router = useRouter();
const authStore = useAuthStore();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const assignments = ref<AssignmentListItemResponse[]>([]);
const activeFilter = ref<HallFilterKey>("all");
const searchKeyword = ref<string>("");

const leaderboardOpen = ref<boolean>(false);
const leaderboardAssignmentId = ref<string | null>(null);
const leaderboardAssignmentTitle = ref<string>("");

const publishedAssignments = computed<AssignmentListItemResponse[]>(() =>
  assignments.value.filter((a) => a.is_published)
);

const passedCount = computed<number>(
  () => publishedAssignments.value.filter((a) => a.my_latest_status === "correct").length
);

const todoCount = computed<number>(
  () =>
    publishedAssignments.value.filter((a) =>
      ["unsubmitted", "ai_rejected", "returned", "failed"].includes(a.my_latest_status)
    ).length
);

const pendingCount = computed<number>(
  () =>
    publishedAssignments.value.filter((a) =>
      ["pending_teacher", "ai_reviewing"].includes(a.my_latest_status)
    ).length
);

const completionPercentage = computed<number>(() => {
  const total = publishedAssignments.value.length;
  if (total === 0) return 0;
  return Math.round((passedCount.value / total) * 100);
});

const filterTabs = computed(() => [
  { key: "all" as const, label: `全部题目 (${publishedAssignments.value.length})` },
  { key: "todo" as const, label: `待完成 (${todoCount.value})` },
  { key: "pending" as const, label: `待老师终审 (${pendingCount.value})` },
  { key: "passed" as const, label: `已通过 (${passedCount.value})` },
]);

const filteredAssignments = computed<AssignmentListItemResponse[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase();
  return publishedAssignments.value.filter((item) => {
    if (
      activeFilter.value === "todo" &&
      !["unsubmitted", "ai_rejected", "returned", "failed"].includes(item.my_latest_status)
    ) {
      return false;
    }
    if (
      activeFilter.value === "pending" &&
      !["pending_teacher", "ai_reviewing"].includes(item.my_latest_status)
    ) {
      return false;
    }
    if (activeFilter.value === "passed" && item.my_latest_status !== "correct") {
      return false;
    }
    if (kw) {
      const langName = formatLanguageLabel(item.language).toLowerCase();
      if (
        !item.title.toLowerCase().includes(kw) &&
        !langName.includes(kw) &&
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
      err instanceof ApiHttpError ? err.detail : "加载课程作业列表失败，请检查网络连接";
  } finally {
    loading.value = false;
  }
}

function goWorkbench(assignmentId: string): void {
  void router.push(`/workbench/${encodeURIComponent(assignmentId)}`);
}

function goProfile(tab: "info" | "class" | "problems" | "submissions" = "info"): void {
  void router.push({ path: "/profile", query: { tab } });
}

function goPublicProblems(): void {
  void router.push("/problems");
}

function openLeaderboard(item: AssignmentListItemResponse): void {
  leaderboardAssignmentId.value = item.id;
  leaderboardAssignmentTitle.value = item.title;
  leaderboardOpen.value = true;
}

async function handleLogout(): Promise<void> {
  authStore.clearSession();
  ElMessage.success("已安全退出登录");
  await router.replace("/login");
}

onMounted(() => {
  void fetchAssignments();
});
</script>

<template>
  <div class="hall-page">
    <header class="hall-topbar">
      <div class="brand">
        <div class="logo">&lt;/&gt;</div>
        <span>EduCode 代码作业平台</span>
        <span class="course-tag">数据结构与程序设计实践</span>
      </div>

      <div class="top-right">
        <button
          v-if="authStore.user"
          type="button"
          class="user-chip user-chip-btn"
          title="进入个人中心"
          @click="goProfile('info')"
        >
          <AppIcon name="user" :size="13" />
          <span>{{ authStore.user.display_name }}</span>
          <span v-if="authStore.user.student_no || authStore.user.username" class="user-no">
            （{{ authStore.user.student_no || authStore.user.username }}）
          </span>
        </button>
        <button
          type="button"
          class="ec-btn ec-btn-sm"
          @click="goPublicProblems"
        >
          公开题库
        </button>
        <button
          type="button"
          class="ec-btn ec-btn-sm"
          @click="goProfile('info')"
        >
          个人中心
        </button>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchAssignments">
          刷新
        </button>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="handleLogout">
          退出登录
        </button>
      </div>
    </header>

    <main class="hall-main">
      <div class="hall-header">
        <div>
          <h1>本学期课程作业</h1>
          <p class="hall-subtitle">
            在线编写并自测公开用例（0 AI 消耗），提交 AI 初审达门槛分后自动流转任课教师核定终审分
          </p>
        </div>

        <div class="progress-pill">
          <span>
            完成进度
            <strong class="prog-num">{{ passedCount }} / {{ publishedAssignments.length }}</strong>
            题
          </span>
          <div class="prog-bar">
            <div class="prog-fill" :style="{ width: `${completionPercentage}%` }"></div>
          </div>
        </div>
      </div>

      <div class="hall-toolbar">
        <div class="filter-pills">
          <button
            v-for="tab in filterTabs"
            :key="tab.key"
            type="button"
            class="fpill"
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

      <div v-if="errorMsg" class="hall-error-banner">
        <span>{{ errorMsg }}</span>
        <button type="button" class="ec-btn ec-btn-sm" @click="fetchAssignments">重新加载</button>
      </div>

      <div v-loading="loading" class="prob-table-card">
        <table class="prob-table">
          <thead>
            <tr>
              <th style="width: 132px">当前状态</th>
              <th>题目名称与评测规格</th>
              <th style="width: 106px">编程语言</th>
              <th style="width: 112px">AI 初审门槛</th>
              <th style="width: 126px">我的成绩</th>
              <th style="width: 136px">全班通过 / 参与</th>
              <th style="width: 146px">截止时间</th>
              <th style="width: 186px; text-align: right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && filteredAssignments.length === 0">
              <td colspan="8" class="empty-td">没有找到符合当前筛选条件的课程作业</td>
            </tr>

            <tr
              v-for="item in filteredAssignments"
              :key="item.id"
              @click="goWorkbench(item.id)"
            >
              <td>
                <span
                  class="ec-badge"
                  :class="getStudentStatusBadge(item.my_latest_status).badgeClass"
                >
                  <AppIcon :name="getStudentStatusBadge(item.my_latest_status).icon" :size="12" />
                  {{ getStudentStatusBadge(item.my_latest_status).label }}
                </span>
              </td>

              <td>
                <div class="prob-title">{{ item.title }}</div>
                <div class="prob-meta-sub">
                  {{ formatEntryModeHint(item.language, item.entry_signature) }}
                </div>
              </td>

              <td>
                <span class="ec-badge b-gray ec-mono">
                  {{ formatLanguageLabel(item.language) }}
                </span>
              </td>

              <td class="num-cell">
                <span class="threshold-tag">≥ {{ item.ai_pass_threshold }} 分</span>
              </td>

              <td class="num-cell">
                <strong
                  v-if="item.my_latest_status === 'correct' && item.my_final_score != null"
                  class="final-score-text"
                >
                  {{ item.my_final_score }} / {{ item.max_score }}
                </strong>
                <span
                  v-else-if="item.my_latest_ai_score != null"
                  class="ai-score-text"
                >
                  初审 {{ item.my_latest_ai_score }} 分
                </span>
                <span v-else class="muted-dash">—</span>
              </td>

              <td class="num-cell">
                <span class="pass-stat">
                  已通过 <strong>{{ item.passed_count }}</strong> / 参与 {{ item.participant_count }} 人
                </span>
              </td>

              <td>
                <template v-if="item.deadline">
                  <span class="dl-date">{{ formatShortDateTime(item.deadline) }}</span>
                  <span
                    class="dl-sub"
                    :class="{
                      soon:
                        item.my_latest_status !== 'correct' &&
                        getDeadlineCountdown(item.deadline).urgent,
                    }"
                  >
                    {{
                      item.my_latest_status === "correct"
                        ? "已终审归档"
                        : getDeadlineCountdown(item.deadline).text
                    }}
                  </span>
                </template>
                <template v-else>
                  <span class="dl-date">不限时间</span>
                  <span class="dl-sub">日常训练 · 长期开放</span>
                </template>
              </td>

              <td class="action-td" @click.stop>
                <div class="action-group">
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    @click="openLeaderboard(item)"
                  >
                    排行榜
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    :class="{
                      'ec-btn-primary': ['unsubmitted', 'ai_rejected', 'returned', 'failed'].includes(
                        item.my_latest_status
                      ),
                    }"
                    @click="goWorkbench(item.id)"
                  >
                    {{ getStudentStatusBadge(item.my_latest_status).actionText }}
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </main>

    <LeaderboardDrawer
      v-model="leaderboardOpen"
      :assignment-id="leaderboardAssignmentId"
      :assignment-title="leaderboardAssignmentTitle"
    />
  </div>
</template>

<style scoped>
.hall-page {
  min-height: 100vh;
  background: var(--bg);
}

.hall-topbar {
  height: 54px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  padding: 0 28px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  position: sticky;
  top: 0;
  z-index: 30;
}

.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 700;
  font-size: 15.5px;
  color: var(--text);
}

.logo {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: var(--primary);
  color: #ffffff;
  font-family: var(--mono);
  font-size: 12px;
  display: grid;
  place-items: center;
}

.course-tag {
  font-weight: 500;
  color: var(--text-2);
  font-size: 13px;
  padding-left: 10px;
  border-left: 1px solid var(--border);
}

.top-right {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  color: var(--text-2);
}

.user-chip {
  font-weight: 600;
  color: var(--text);
}

.user-chip-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 10px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  cursor: pointer;
  transition: background 0.14s, border-color 0.14s;
}

.user-chip-btn:hover {
  background: var(--subtle);
  border-color: var(--border);
}

.user-no {
  font-weight: 400;
  color: var(--text-2);
}

.hall-main {
  max-width: 1160px;
  margin: 0 auto;
  padding: 28px 24px 64px;
}

.hall-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
  flex-wrap: wrap;
}

.hall-header h1 {
  margin: 0 0 4px;
  font-size: 21px;
  font-weight: 700;
  color: var(--text);
}

.hall-subtitle {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}

.progress-pill {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 13.5px;
  color: var(--text-2);
  background: var(--surface);
  border: 1px solid var(--border);
  padding: 8px 16px;
  border-radius: 999px;
}

.prog-num {
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.prog-bar {
  width: 96px;
  height: 7px;
  background: var(--subtle);
  border-radius: 999px;
  overflow: hidden;
}

.prog-fill {
  height: 100%;
  background: var(--green);
  border-radius: 999px;
  transition: width 0.3s ease;
}

.hall-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.filter-pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.fpill {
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

.fpill:hover {
  border-color: var(--border-strong);
  color: var(--text);
}

.fpill.active {
  background: var(--text);
  border-color: var(--text);
  color: #ffffff;
  font-weight: 600;
}

.search-inp {
  height: 34px;
  width: 268px;
  padding: 0 13px;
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

.hall-error-banner {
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

.prob-table-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow-x: auto;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.03);
}

.prob-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13.8px;
}

.prob-table th {
  text-align: left;
  padding: 12px 15px;
  font-size: 12.3px;
  font-weight: 600;
  color: var(--muted);
  border-bottom: 1px solid var(--border);
  background: #f8fafc;
  white-space: nowrap;
}

.prob-table td {
  padding: 13px 15px;
  border-bottom: 1px solid #f1f5f9;
  vertical-align: middle;
}

.prob-table tr:last-child td {
  border-bottom: none;
}

.prob-table tbody tr {
  cursor: pointer;
  transition: background 0.12s;
}

.prob-table tbody tr:hover {
  background: #f8fbff;
}

.prob-title {
  font-weight: 600;
  color: var(--text);
  font-size: 14.3px;
  margin-bottom: 2px;
}

.prob-table tbody tr:hover .prob-title {
  color: var(--primary);
}

.prob-meta-sub {
  font-size: 12px;
  color: var(--muted);
  font-family: var(--mono);
}

.threshold-tag {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
  background: var(--subtle);
  padding: 2px 8px;
  border-radius: 5px;
}

.num-cell {
  font-variant-numeric: tabular-nums;
}

.final-score-text {
  color: var(--green-text);
  font-size: 14.5px;
}

.ai-score-text {
  color: var(--text-2);
  font-size: 13px;
}

.muted-dash {
  color: var(--muted);
}

.pass-stat {
  font-size: 13px;
  color: var(--text-2);
}

.dl-date {
  display: block;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.dl-sub {
  display: block;
  font-size: 11.8px;
  color: var(--muted);
  margin-top: 2px;
}

.dl-sub.soon {
  color: var(--amber-text);
  font-weight: 600;
}

.action-td {
  text-align: right;
}

.action-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.empty-td {
  text-align: center;
  padding: 44px 16px !important;
  color: var(--muted);
  cursor: default;
}
</style>
