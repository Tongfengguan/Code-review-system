<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import type {
  AssignmentLanguage,
  PublicProblemItemDTO,
  PublicProblemListResponse,
  PublicProblemSortBy,
  PublicProblemStatusFilter,
} from "@/types/api";
import { listPublicProblemsApi } from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import { useLogout } from "@/composables/useLogout";
import { useDebouncedWatch } from "@/composables/useDebouncedWatch";
import { getApiErrorMessage } from "@/utils/browser";
import AppIcon from "@/components/AppIcon.vue";
import AppTopbarShell, { type StudentNavKey } from "@/components/common/AppTopbarShell.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import SimplePagerBar from "@/components/common/SimplePagerBar.vue";
import StatusGlyph from "@/components/common/StatusGlyph.vue";
import LeaderboardDrawer from "@/components/LeaderboardDrawer.vue";
import {
  formatEntryModeHint,
  formatLanguageLabel,
  formatPercent,
  formatShortDateTime,
  getDeadlineCountdown,
  getStudentStatusBadge,
} from "@/utils/format";

type StatusFilterKey = PublicProblemStatusFilter;
type SortKey = PublicProblemSortBy;

const router = useRouter();
const authStore = useAuthStore();
const { handleLogout } = useLogout();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const problemResp = ref<PublicProblemListResponse | null>(null);

// 筛选与排序
const searchKeyword = ref<string>("");
const languageFilter = ref<"" | AssignmentLanguage>("");
const statusFilter = ref<StatusFilterKey>("all");
const sortBy = ref<SortKey>("default");
const page = ref<number>(1);
const PAGE_SIZE = 15;

// 排行榜抽屉
const leaderboardOpen = ref<boolean>(false);
const leaderboardAssignmentId = ref<string | null>(null);
const leaderboardAssignmentTitle = ref<string>("");

const isTeacher = computed<boolean>(() => authStore.user?.role === "teacher");

function isOwnAssignment(item: PublicProblemItemDTO): boolean {
  return Boolean(authStore.user?.id && item.teacher_id === authStore.user.id);
}

const totalPublicCount = computed<number>(() => problemResp.value?.total_public ?? 0);
const passedCount = computed<number>(() => problemResp.value?.passed_count ?? 0);
const attemptedCount = computed<number>(() => problemResp.value?.attempted_count ?? 0);
const unsubmittedCount = computed<number>(() => problemResp.value?.unsubmitted_count ?? 0);
const pythonCount = computed<number>(() => problemResp.value?.python_count ?? 0);
const clikeCount = computed<number>(() => problemResp.value?.clike_count ?? 0);
const filteredTotal = computed<number>(() => problemResp.value?.total ?? 0);

const pagedProblems = computed<PublicProblemItemDTO[]>(
  () => problemResp.value?.items ?? []
);

function getPassRate(item: PublicProblemItemDTO): number {
  return item.pass_rate;
}

async function fetchProblems(): Promise<void> {
  loading.value = true;
  errorMsg.value = "";
  try {
    problemResp.value = await listPublicProblemsApi({
      keyword: searchKeyword.value.trim() || undefined,
      language: languageFilter.value || undefined,
      status: isTeacher.value ? "all" : statusFilter.value,
      sort_by: sortBy.value,
      page: page.value,
      page_size: PAGE_SIZE,
    });
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载公开题目列表失败，请检查网络连接后重试");
  } finally {
    loading.value = false;
  }
}

watch([languageFilter, statusFilter, sortBy], () => {
  page.value = 1;
  void fetchProblems();
});

useDebouncedWatch(searchKeyword, () => {
  page.value = 1;
  void fetchProblems();
});

watch(page, () => {
  void fetchProblems();
});

function resetFilters(): void {
  searchKeyword.value = "";
  languageFilter.value = "";
  statusFilter.value = "all";
  sortBy.value = "default";
  page.value = 1;
  void fetchProblems();
}

function openProblem(item: PublicProblemItemDTO): void {
  if (isTeacher.value) {
    if (!isOwnAssignment(item)) {
      return;
    }
    void router.push(`/teacher/assignments/${encodeURIComponent(item.id)}/stats`);
    return;
  }
  void router.push({
    path: `/workbench/${encodeURIComponent(item.id)}`,
    query: { from: "problems" },
  });
}

function openLeaderboard(item: PublicProblemItemDTO): void {
  if (isTeacher.value && !isOwnAssignment(item)) {
    return;
  }
  leaderboardAssignmentId.value = item.id;
  leaderboardAssignmentTitle.value = item.title;
  leaderboardOpen.value = true;
}

function handleTopNav(nav: StudentNavKey): void {
  if (nav === "assignments") {
    void router.push(authStore.getHomePathForRole());
  } else if (nav === "profile") {
    void router.push({ path: "/profile", query: { tab: "info" } });
  }
}

onMounted(() => {
  void fetchProblems();
});
</script>

<template>
  <div class="problems-page">
    <AppTopbarShell
      active-nav="problems"
      :is-teacher="isTeacher"
      :assignments-label="isTeacher ? '教师工作台' : '作业大厅'"
      brand-clickable
      :display-name="authStore.user?.display_name"
      @brand-click="handleTopNav('assignments')"
      @navigate="handleTopNav"
      @profile-click="handleTopNav('profile')"
      @logout="handleLogout"
    >
      <template #right-actions>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchProblems">
          <AppIcon name="refresh" :size="13" />
          刷新
        </button>
      </template>
    </AppTopbarShell>

    <main v-loading="loading" class="prob-main">
      <!-- 顶部简洁标题与筛选工具栏 -->
      <section class="intro-box">
        <div class="intro-head-row">
          <div class="intro-head-l">
            <div class="intro-icon-tile">
              <AppIcon name="file-code" :size="20" />
            </div>
            <div>
              <h1 class="intro-title">公开题目列表</h1>
              <p class="intro-desc">
                公开题库不设截止时间，长期开放用于日常编程训练；支持按语言、完成状态与通过率快速检索练习
              </p>
            </div>
          </div>

          <div class="stats-strip">
            <div class="stat-pill">
              <span class="st-label">总题数</span>
              <strong class="st-val">{{ totalPublicCount }}</strong>
            </div>
            <div class="stat-pill">
              <span class="st-label">Py / C·C++</span>
              <strong class="st-val">{{ pythonCount }} / {{ clikeCount }}</strong>
            </div>
            <div v-if="!isTeacher" class="stat-pill stat-pass">
              <AppIcon name="check" :size="13" />
              <span class="st-label">已通过</span>
              <strong class="st-val">{{ passedCount }} / {{ totalPublicCount }}</strong>
            </div>
          </div>
        </div>

        <div class="intro-filter-bar">
          <div class="search-input-wrap">
            <AppIcon name="search" :size="14" class="search-ico" />
            <input
              v-model="searchKeyword"
              type="text"
              class="f-input f-search"
              placeholder="搜索题目标题、语言或入口模式..."
            />
          </div>

          <select v-model="languageFilter" class="f-select">
            <option value="">全部语言 ({{ totalPublicCount }})</option>
            <option value="python">Python 3 ({{ pythonCount }})</option>
            <option value="c">C 11</option>
            <option value="cpp">C++ 17</option>
          </select>

          <select v-if="!isTeacher" v-model="statusFilter" class="f-select">
            <option value="all">全部状态</option>
            <option value="passed">已通过 ({{ passedCount }})</option>
            <option value="attempted">尝试中 / 待修改 ({{ attemptedCount }})</option>
            <option value="unsubmitted">
              未提交 ({{ unsubmittedCount }})
            </option>
          </select>

          <select v-model="sortBy" class="f-select">
            <option value="default">默认排序</option>
            <option value="pass_rate_desc">通过率从高到低</option>
            <option value="participants_desc">参与人数最多</option>
            <option value="newest">最新发布</option>
          </select>

          <button
            type="button"
            class="ec-btn ec-btn-sm"
            @click="resetFilters"
          >
            <AppIcon name="refresh" :size="13" />
            重置
          </button>

          <span class="match-count-tag">匹配 <strong>{{ filteredTotal }}</strong> 题</span>
        </div>
      </section>

      <ErrorBanner :message="errorMsg" retry-text="重试" @retry="fetchProblems" />

      <!-- 公开题目表格 -->
      <section class="ec-table-card">
        <div class="table-wrap">
          <table class="ec-table prob-data-table">
            <thead>
              <tr>
                <th v-if="!isTeacher" style="width: 44px; text-align: center">状态</th>
                <th style="width: 60px">题号</th>
                <th class="col-title">题目名称</th>
                <th style="width: 78px">编程语言</th>
                <th style="width: 96px">评测方式</th>
                <th style="width: 118px">通过 / 参与</th>
                <th style="width: 108px">出题教师</th>
                <th style="width: 132px; text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="pagedProblems.length === 0">
                <td :colspan="isTeacher ? 7 : 8" class="ec-empty-td">
                  没有找到符合筛选条件的公开题目
                </td>
              </tr>

              <tr
                v-for="(item, idx) in pagedProblems"
                :key="item.id"
                class="prob-row"
                :class="{ 'is-readonly-row': isTeacher && !isOwnAssignment(item) }"
                @click="openProblem(item)"
              >
                <td v-if="!isTeacher" style="text-align: center">
                  <StatusGlyph :status="item.my_latest_status" />
                </td>

                <td class="ec-mono muted-cell">
                  {{ item.problem_code || `P${String((page - 1) * PAGE_SIZE + idx + 1).padStart(3, "0")}` }}
                </td>

                <td class="col-title-td">
                  <div class="prob-title-cell">
                    <span class="prob-title-text">{{ item.title }}</span>
                    <span
                      v-if="isTeacher && isOwnAssignment(item)"
                      class="ec-badge b-blue mini-badge"
                    >
                      我发布的
                    </span>
                    <span
                      v-if="!isTeacher && item.my_latest_status !== 'unsubmitted'"
                      class="ec-badge mini-badge"
                      :class="
                        item.is_public_training
                          ? item.my_latest_status === 'correct'
                            ? 'b-green'
                            : 'b-red'
                          : getStudentStatusBadge(item.my_latest_status).badgeClass
                      "
                    >
                      {{
                        item.is_public_training
                          ? item.my_latest_status === "correct"
                            ? "AC"
                            : "WA"
                          : getStudentStatusBadge(item.my_latest_status).label
                      }}
                    </span>
                  </div>
                  <div class="prob-sub-hint">
                    {{ formatEntryModeHint(item.language, item.entry_signature) }}
                  </div>
                </td>

                <td>
                  <span class="ec-badge b-gray ec-mono">
                    {{ formatLanguageLabel(item.language) }}
                  </span>
                </td>

                <td class="ec-mono">
                  <span v-if="item.is_public_training" class="ec-badge b-green">
                    AC / WA
                  </span>
                  <span v-else class="threshold-pill">
                    ≥ {{ item.ai_pass_threshold }} 分
                  </span>
                </td>

                <td>
                  <div class="ratio-cell">
                    <div class="ratio-nums ec-mono">
                      <strong>{{ item.passed_count }}</strong> / {{ item.participant_count }}
                      <span class="ratio-pct">
                        ({{ formatPercent(getPassRate(item), 0) }})
                      </span>
                    </div>
                    <div class="ratio-bar">
                      <div
                        class="ratio-fill"
                        :style="{ width: `${Math.round(getPassRate(item) * 100)}%` }"
                      ></div>
                    </div>
                  </div>
                </td>

                <td>
                  <div class="dl-date">{{ item.teacher_display_name }}</div>
                  <div
                    v-if="item.deadline"
                    class="dl-sub"
                    :class="{ urgent: getDeadlineCountdown(item.deadline).urgent }"
                  >
                    截止 {{ formatShortDateTime(item.deadline) }}
                  </div>
                  <div v-else class="dl-sub">日常训练 · 长期开放</div>
                </td>

                <td style="text-align: right" @click.stop>
                  <div v-if="!isTeacher || isOwnAssignment(item)" class="ec-row-actions">
                    <button
                      type="button"
                      class="ec-btn ec-btn-ghost ec-btn-sm"
                      title="查看脱敏排行榜"
                      @click="openLeaderboard(item)"
                    >
                      <AppIcon name="trophy" :size="13" />
                      榜单
                    </button>
                    <button
                      type="button"
                      class="ec-btn ec-btn-sm ec-btn-primary"
                      @click="openProblem(item)"
                    >
                      <AppIcon name="send" :size="12" />
                      {{ isTeacher ? "学情" : "去作答" }}
                    </button>
                  </div>
                  <div v-else class="ec-row-actions">
                    <el-tooltip
                      content="仅题目创建教师可查看学情与榜单"
                      placement="top"
                    >
                      <span class="ec-badge b-gray readonly-owner-pill">
                        其他教师发布
                      </span>
                    </el-tooltip>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <SimplePagerBar
          v-model:page="page"
          :page-size="PAGE_SIZE"
          :total="filteredTotal"
          unit-label="道公开题目"
        />
      </section>
    </main>

    <LeaderboardDrawer
      v-model="leaderboardOpen"
      :assignment-id="leaderboardAssignmentId"
      :assignment-title="leaderboardAssignmentTitle"
    />
  </div>
</template>

<style scoped>
.problems-page {
  min-height: 100vh;
  background: transparent;
  display: flex;
  flex-direction: column;
}

/* ==================== 主体内容 ==================== */
.prob-main {
  width: 100%;
  max-width: 1180px;
  margin: 0 auto;
  padding: 26px 24px 56px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.intro-box {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 20px 22px 18px;
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.intro-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.intro-head-l {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.intro-icon-tile {
  width: 46px;
  height: 46px;
  border-radius: 13px;
  background: linear-gradient(135deg, var(--primary-soft) 0%, var(--blush-soft) 100%);
  border: 1.5px solid var(--primary-border);
  color: var(--primary-hover);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.intro-title {
  margin: 0 0 3px;
  font-size: 20px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.02em;
}

.intro-desc {
  margin: 0;
  font-size: 12.8px;
  color: var(--muted);
}

.intro-filter-bar {
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  width: 100%;
}

.search-input-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
  flex: 1;
  min-width: 220px;
  max-width: 340px;
}

.search-ico {
  position: absolute;
  left: 11px;
  color: var(--muted);
  pointer-events: none;
}

.f-select,
.f-input {
  height: 34px;
  padding: 0 10px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--subtle-2);
  color: var(--text);
  font-size: 13px;
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s;
}

.f-search {
  width: 100%;
  padding-left: 32px;
}

.f-select {
  min-width: 138px;
}

.f-select:focus,
.f-input:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(108, 97, 138, 0.16);
}

.match-count-tag {
  margin-left: auto;
  font-size: 12.4px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.match-count-tag strong {
  color: var(--text);
}

/* 概览条 */
.stats-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.stat-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 11px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid var(--border);
  font-size: 12.4px;
  color: var(--text-2);
}

.stat-pill.stat-pass {
  background: var(--green-soft);
  border-color: var(--green-border);
  color: var(--green-text);
}

.st-val {
  font-family: var(--mono);
  font-weight: 700;
}

.table-wrap {
  width: 100%;
  overflow-x: auto;
}

.prob-data-table {
  --ec-td-py: 12px;
  --ec-td-px: 11px;
  --ec-th-py: 11px;
  --ec-th-px: 11px;
  --ec-tbl-fs: 13px;
}

.prob-data-table th,
.prob-data-table td {
  white-space: nowrap;
}

.prob-data-table td.col-title-td {
  white-space: normal;
  min-width: 160px;
}

.prob-title-cell {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.prob-sub-hint {
  margin-top: 2px;
  font-size: 11.4px;
  color: var(--muted);
  font-family: var(--mono);
  word-break: break-all;
}

.prob-row {
  cursor: pointer;
}

.prob-row.is-readonly-row {
  cursor: default;
}

.prob-row.is-readonly-row:hover .prob-title-text {
  color: var(--text);
}

.readonly-owner-pill {
  cursor: not-allowed;
  user-select: none;
  color: var(--muted);
}

.muted-cell {
  color: var(--muted);
}

.prob-title-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.prob-title-text {
  font-weight: 600;
  color: var(--text);
  font-size: 14px;
  transition: color 0.12s ease;
}

.prob-row:hover .prob-title-text {
  color: var(--primary);
}

.mini-badge {
  font-size: 11.2px;
  padding: 1px 7px;
}

.prob-sub-hint {
  margin-top: 2px;
  font-size: 11.8px;
  color: var(--muted);
  font-family: var(--mono);
}

.threshold-pill {
  font-size: 12.2px;
  font-weight: 600;
  color: var(--text-2);
  background: var(--subtle);
  padding: 2.5px 8px;
  border-radius: 6px;
}

.ratio-cell {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 102px;
}

.ratio-nums {
  font-size: 12.4px;
  color: var(--text-2);
}

.ratio-pct {
  color: var(--muted);
}

.ratio-bar {
  width: 100%;
  height: 5px;
  border-radius: 999px;
  background: var(--subtle);
  overflow: hidden;
}

.ratio-fill {
  height: 100%;
  background: linear-gradient(90deg, #6c618a, #3ea078);
  border-radius: 999px;
  transition: width 0.25s ease;
}

.dl-date {
  font-size: 12.8px;
  font-weight: 500;
  color: var(--text);
}

.dl-sub {
  font-size: 11.4px;
  color: var(--muted);
  margin-top: 2px;
}

.dl-sub.urgent {
  color: var(--amber-text);
  font-weight: 600;
}

@media (max-width: 768px) {
  .match-count-tag {
    margin-left: 0;
  }
}
</style>
