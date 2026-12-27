<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import type { AssignmentListItemResponse } from "@/types/api";
import { listAssignmentsApi } from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import { useLogout } from "@/composables/useLogout";
import { getApiErrorMessage } from "@/utils/browser";
import AppTopbarShell, { type StudentNavKey } from "@/components/common/AppTopbarShell.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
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
const { handleLogout } = useLogout();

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
    errorMsg.value = getApiErrorMessage(err, "加载课程作业列表失败，请检查网络连接");
  } finally {
    loading.value = false;
  }
}

function goWorkbench(assignmentId: string): void {
  void router.push(`/workbench/${encodeURIComponent(assignmentId)}`);
}

function handleTopNav(nav: StudentNavKey): void {
  if (nav === "problems") {
    void router.push("/problems");
  } else if (nav === "profile") {
    void router.push({ path: "/profile", query: { tab: "info" } });
  }
}

function openLeaderboard(item: AssignmentListItemResponse): void {
  leaderboardAssignmentId.value = item.id;
  leaderboardAssignmentTitle.value = item.title;
  leaderboardOpen.value = true;
}

onMounted(() => {
  void fetchAssignments();
});
</script>

<template>
  <div class="hall-page">
    <AppTopbarShell
      active-nav="assignments"
      course-tag="数据结构与程序设计实践"
      :display-name="authStore.user?.display_name"
      :identity-no="authStore.user?.student_no || authStore.user?.username"
      @navigate="handleTopNav"
      @profile-click="handleTopNav('profile')"
      @logout="handleLogout"
    >
      <template #right-actions>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchAssignments">
          <AppIcon name="refresh" :size="13" />
          刷新
        </button>
      </template>
    </AppTopbarShell>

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

        <div class="ec-search-wrap">
          <AppIcon name="search" :size="14" class="ec-search-ico" />
          <input
            v-model="searchKeyword"
            class="ec-search-inp"
            type="text"
            placeholder="搜索题目名称或语言 (Python / C / C++)..."
          />
        </div>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchAssignments" />

      <div v-loading="loading" class="ec-table-card">
        <table class="ec-table hall-table">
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
              <td colspan="8" class="ec-empty-td">没有找到符合当前筛选条件的课程作业</td>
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
                <div class="ec-row-actions">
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

.hall-table tbody tr {
  cursor: pointer;
}

.prob-title {
  font-weight: 600;
  color: var(--text);
  font-size: 14.2px;
  margin-bottom: 3px;
  transition: color 0.12s ease;
}

.hall-table tbody tr:hover .prob-title {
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
</style>
