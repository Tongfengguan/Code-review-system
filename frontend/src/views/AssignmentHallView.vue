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
import mascotPassImg from "@/assets/mascot/mascot-pass.png";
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
      <div class="hall-topbar-inner">
        <div class="tb-left">
          <div class="brand">
            <div class="logo">&lt;/&gt;</div>
            <span>EduCode</span>
            <span class="course-tag">数据结构与程序设计实践</span>
          </div>

          <nav class="main-nav" aria-label="学生端主导航">
            <button type="button" class="nav-item active">
              <AppIcon name="book-open" :size="14" />
              <span>课程作业</span>
            </button>
            <button type="button" class="nav-item" @click="goPublicProblems">
              <AppIcon name="file-code" :size="14" />
              <span>公开题库</span>
            </button>
            <button type="button" class="nav-item" @click="goProfile('info')">
              <AppIcon name="user" :size="14" />
              <span>个人中心</span>
            </button>
          </nav>
        </div>

        <div class="top-right">
          <button
            v-if="authStore.user"
            type="button"
            class="user-chip user-chip-btn"
            title="进入个人中心"
            @click="goProfile('info')"
          >
            <span class="user-avatar-dot">{{ (authStore.user.display_name || "U").slice(0, 1) }}</span>
            <span>{{ authStore.user.display_name }}</span>
            <span v-if="authStore.user.student_no || authStore.user.username" class="user-no">
              {{ authStore.user.student_no || authStore.user.username }}
            </span>
          </button>
          <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchAssignments">
            <AppIcon name="refresh" :size="13" />
            刷新
          </button>
          <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="handleLogout">
            退出
          </button>
        </div>
      </div>
    </header>

    <main class="hall-main">
      <div class="hall-header">
        <div class="hall-header-l">
          <div class="hall-mascot-badge">
            <img :src="mascotPassImg" alt="小助手" class="hall-mascot-img" />
          </div>
          <div>
            <h1>本学期课程作业</h1>
            <p class="hall-subtitle">
              在线编写并自测公开用例（0 AI 消耗），提交 AI 初审达门槛分后自动流转任课教师核定终审分
            </p>
          </div>
        </div>

        <div class="progress-pill">
          <div class="prog-meta">
            <span class="prog-label">完成进度</span>
            <strong class="prog-num">{{ passedCount }} / {{ publishedAssignments.length }}</strong>
            <span class="prog-pct">{{ completionPercentage }}%</span>
          </div>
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

        <div class="search-wrap">
          <AppIcon name="search" :size="14" class="search-ico" />
          <input
            v-model="searchKeyword"
            class="search-inp"
            type="text"
            placeholder="搜索题目名称或语言 (Python / C / C++)..."
          />
        </div>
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
  background: transparent;
}

.hall-topbar {
  height: 56px;
  background: var(--topbar-bg);
  backdrop-filter: saturate(180%) blur(12px);
  border-bottom: 1.5px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 30;
}

.hall-topbar-inner {
  max-width: 1180px;
  height: 100%;
  margin: 0 auto;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.tb-left {
  display: flex;
  align-items: center;
  gap: 20px;
  min-width: 0;
}

.brand {
  display: flex;
  align-items: center;
  gap: 9px;
  font-weight: 700;
  font-size: 15.5px;
  color: var(--text);
  letter-spacing: -0.015em;
}

.logo {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: linear-gradient(135deg, #433e4e 0%, #2e2c34 100%);
  color: #fffdf9;
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  display: grid;
  place-items: center;
  box-shadow: 0 2px 8px rgba(46, 44, 52, 0.24);
}

.course-tag {
  font-weight: 500;
  color: var(--muted);
  font-size: 12.6px;
  padding-left: 10px;
  border-left: 1px solid var(--border);
  white-space: nowrap;
}

.main-nav {
  display: flex;
  align-items: center;
  gap: 3px;
}

.nav-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--text-2);
  font-size: 13.4px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.nav-item:hover {
  background: var(--subtle);
  color: var(--text);
}

.nav-item.active {
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-weight: 600;
}

.top-right {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13.2px;
  color: var(--text-2);
}

.user-chip {
  font-weight: 600;
  color: var(--text);
}

.user-chip-btn {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 10px 4px 5px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface);
  cursor: pointer;
  font-size: 12.8px;
  transition: background-color 0.14s, border-color 0.14s, box-shadow 0.14s;
}

.user-chip-btn:hover {
  background: var(--subtle-2);
  border-color: var(--border-strong);
  box-shadow: var(--shadow-xs);
}

.user-avatar-dot {
  width: 22px;
  height: 22px;
  border-radius: 999px;
  background: linear-gradient(135deg, #6c618a 0%, #8e82ad 100%);
  color: #ffffff;
  font-size: 11.5px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.user-no {
  font-weight: 500;
  font-family: var(--mono);
  font-size: 11.8px;
  color: var(--muted);
}

.hall-main {
  max-width: 1180px;
  margin: 0 auto;
  padding: 28px 24px 64px;
}

.hall-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  margin-bottom: 22px;
  flex-wrap: wrap;
}

.hall-header-l {
  display: flex;
  align-items: center;
  gap: 14px;
}

.hall-mascot-badge {
  width: 54px;
  height: 54px;
  border-radius: 16px;
  background: linear-gradient(145deg, #ffffff 0%, var(--primary-soft) 100%);
  border: 1.5px solid var(--ink-ribbon);
  padding: 3px;
  flex-shrink: 0;
  box-shadow: var(--shadow-sm);
}

.hall-mascot-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.hall-header h1 {
  margin: 0 0 5px;
  font-size: 23px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.02em;
}

.hall-subtitle {
  margin: 0;
  font-size: 13.2px;
  color: var(--muted);
}

.progress-pill {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 228px;
  background: var(--surface);
  border: 1.5px solid var(--border);
  padding: 11px 16px;
  border-radius: 14px;
  box-shadow: var(--shadow-xs);
}

.prog-meta {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 12.6px;
  color: var(--text-2);
}

.prog-label {
  color: var(--muted);
  font-weight: 500;
}

.prog-num {
  color: var(--text);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  margin-left: auto;
}

.prog-pct {
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  color: var(--green-text);
  background: var(--green-soft);
  padding: 1px 6px;
  border-radius: 99px;
}

.prog-bar {
  width: 100%;
  height: 6px;
  background: var(--subtle);
  border-radius: 999px;
  overflow: hidden;
}

.prog-fill {
  height: 100%;
  background: linear-gradient(90deg, #6c618a 0%, #3ea078 100%);
  border-radius: 999px;
  transition: width 0.35s cubic-bezier(0.22, 1, 0.36, 1);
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
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 11px;
  box-shadow: var(--shadow-xs);
  flex-wrap: wrap;
}

.fpill {
  border: none;
  background: transparent;
  color: var(--text-2);
  padding: 5px 12px;
  border-radius: 7.5px;
  font-size: 12.8px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.14s ease;
}

.fpill:hover {
  background: var(--subtle);
  color: var(--text);
}

.fpill.active {
  background: var(--ink-ribbon);
  color: #fffdf9;
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.search-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.search-ico {
  position: absolute;
  left: 11px;
  color: var(--muted);
  pointer-events: none;
}

.search-inp {
  height: 36px;
  width: 280px;
  padding: 0 13px 0 33px;
  border: 1px solid var(--border-strong);
  border-radius: 10px;
  background: var(--surface);
  font-size: 13px;
  color: var(--text);
  box-shadow: var(--shadow-xs);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.search-inp:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(108, 97, 138, 0.16);
}

.hall-error-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 15px;
  margin-bottom: 14px;
  border-radius: 11px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 13px;
}

.prob-table-card {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  overflow-x: auto;
  box-shadow: var(--shadow-card);
}

.prob-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13.6px;
}

.prob-table th {
  text-align: left;
  padding: 12px 16px;
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
  border-bottom: 1px solid var(--border);
  background: var(--subtle-2);
  white-space: nowrap;
  letter-spacing: 0.01em;
}

.prob-table td {
  padding: 14px 16px;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: middle;
}

.prob-table tr:last-child td {
  border-bottom: none;
}

.prob-table tbody tr {
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.prob-table tbody tr:hover {
  background: #f8f4fc;
}

.prob-title {
  font-weight: 600;
  color: var(--text);
  font-size: 14.2px;
  margin-bottom: 3px;
  transition: color 0.12s ease;
}

.prob-table tbody tr:hover .prob-title {
  color: var(--primary-hover);
}

.prob-meta-sub {
  font-size: 11.8px;
  color: var(--muted);
  font-family: var(--mono);
}

.threshold-tag {
  font-size: 12.2px;
  font-weight: 600;
  color: var(--text-2);
  background: var(--subtle);
  border: 1px solid rgba(15, 23, 42, 0.05);
  padding: 2.5px 8px;
  border-radius: 6px;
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
  font-weight: 500;
}

.muted-dash {
  color: var(--muted);
}

.pass-stat {
  font-size: 12.8px;
  color: var(--text-2);
}

.dl-date {
  display: block;
  font-size: 13px;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.dl-sub {
  display: block;
  font-size: 11.6px;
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
  padding: 48px 16px !important;
  color: var(--muted);
  cursor: default;
}

@media (max-width: 900px) {
  .course-tag {
    display: none;
  }
  .hall-topbar {
    height: auto;
    padding: 8px 0;
  }
  .hall-topbar-inner {
    flex-wrap: wrap;
  }
}
</style>
