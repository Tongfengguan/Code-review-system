<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type {
  AssignmentLanguage,
  PublicProblemItemDTO,
  PublicProblemListResponse,
  PublicProblemSortBy,
  PublicProblemStatusFilter,
} from "@/types/api";
import { listPublicProblemsApi } from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { useAuthStore } from "@/stores/auth";
import AppIcon from "@/components/AppIcon.vue";
import LeaderboardDrawer from "@/components/LeaderboardDrawer.vue";
import {
  formatEntryModeHint,
  formatLanguageLabel,
  formatPercent,
  getStudentStatusBadge,
} from "@/utils/format";

type StatusFilterKey = PublicProblemStatusFilter;
type SortKey = PublicProblemSortBy;

const router = useRouter();
const authStore = useAuthStore();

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
let searchDebounceTimer: ReturnType<typeof setTimeout> | null = null;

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

const totalPages = computed<number>(() =>
  Math.max(1, Math.ceil(filteredTotal.value / PAGE_SIZE))
);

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
    errorMsg.value =
      err instanceof ApiHttpError
        ? err.detail
        : "加载公开题目列表失败，请检查网络连接后重试";
  } finally {
    loading.value = false;
  }
}

watch([languageFilter, statusFilter, sortBy], () => {
  page.value = 1;
  void fetchProblems();
});

watch(searchKeyword, () => {
  if (searchDebounceTimer) {
    clearTimeout(searchDebounceTimer);
  }
  searchDebounceTimer = setTimeout(() => {
    page.value = 1;
    void fetchProblems();
  }, 220);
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
  void router.push(`/workbench/${encodeURIComponent(item.id)}`);
}

function openLeaderboard(item: PublicProblemItemDTO): void {
  if (isTeacher.value && !isOwnAssignment(item)) {
    return;
  }
  leaderboardAssignmentId.value = item.id;
  leaderboardAssignmentTitle.value = item.title;
  leaderboardOpen.value = true;
}

function goHome(): void {
  void router.push(authStore.getHomePathForRole());
}

function goProfile(): void {
  void router.push({ path: "/profile", query: { tab: "info" } });
}

async function handleLogout(): Promise<void> {
  authStore.clearSession();
  ElMessage.success("已安全退出登录");
  await router.replace("/login");
}

onMounted(() => {
  void fetchProblems();
});
</script>

<template>
  <div class="problems-page">
    <!-- 顶栏导航 -->
    <header class="prob-topbar">
      <div class="prob-topbar-inner">
        <div class="tb-left">
          <button type="button" class="brand-btn" @click="goHome">
            <span class="logo">&lt;/&gt;</span>
            <span class="brand-name">EduCode</span>
          </button>

          <nav class="main-nav" aria-label="主导航">
            <button type="button" class="nav-item" @click="goHome">
              <AppIcon name="book-open" :size="14" />
              <span>{{ isTeacher ? "教师工作台" : "作业大厅" }}</span>
            </button>
            <button type="button" class="nav-item active">
              <AppIcon name="file-code" :size="14" />
              <span>公开题库</span>
            </button>
            <button
              v-if="!isTeacher"
              type="button"
              class="nav-item"
              @click="goProfile"
            >
              <AppIcon name="user" :size="14" />
              <span>个人中心</span>
            </button>
          </nav>
        </div>

        <div class="tb-right">
          <button
            v-if="authStore.user && !isTeacher"
            type="button"
            class="user-pill-btn"
            @click="goProfile"
          >
            {{ authStore.user.display_name }}
          </button>
          <span v-else-if="authStore.user" class="user-pill">
            {{ authStore.user.display_name }}
          </span>
          <button
            type="button"
            class="ec-btn ec-btn-ghost ec-btn-sm"
            @click="fetchProblems"
          >
            <AppIcon name="refresh" :size="13" />
            刷新
          </button>
          <button
            type="button"
            class="ec-btn ec-btn-ghost ec-btn-sm"
            @click="handleLogout"
          >
            退出
          </button>
        </div>
      </div>
    </header>

    <main v-loading="loading" class="prob-main">
      <!-- 顶部居中介绍与筛选卡片（对齐个人中心与 OJ 题库视觉） -->
      <section class="intro-box">
        <div class="intro-icon-tile">
          <AppIcon name="file-code" :size="24" />
        </div>
        <h1 class="intro-title">公开题目列表</h1>
        <p class="intro-desc">
          公开题库不设截止时间，长期开放用于日常编程训练；支持按语言、完成状态与通过率快速检索练习
        </p>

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
        </div>
      </section>

      <!-- 题库概览统计条 -->
      <section class="stats-strip">
        <div class="stat-pill">
          <span class="st-label">公开题目总数</span>
          <strong class="st-val">{{ totalPublicCount }}</strong>
        </div>
        <div class="stat-pill">
          <span class="st-label">Python / C·C++</span>
          <strong class="st-val">{{ pythonCount }} / {{ clikeCount }}</strong>
        </div>
        <div v-if="!isTeacher" class="stat-pill stat-pass">
          <AppIcon name="check" :size="13" />
          <span class="st-label">我已通过</span>
          <strong class="st-val">{{ passedCount }} / {{ totalPublicCount }}</strong>
        </div>
        <div class="stat-pill stat-right">
          <span class="st-label">当前匹配</span>
          <strong class="st-val">{{ filteredTotal }} 题</strong>
        </div>
      </section>

      <div v-if="errorMsg" class="err-banner">
        <span>{{ errorMsg }}</span>
        <button type="button" class="ec-btn ec-btn-sm" @click="fetchProblems">
          重试
        </button>
      </div>

      <!-- 公开题目表格 -->
      <section class="panel-card">
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th v-if="!isTeacher" style="width: 56px; text-align: center">状态</th>
                <th style="width: 76px">题号</th>
                <th>题目名称</th>
                <th style="width: 108px">编程语言</th>
                <th style="width: 106px">初审门槛</th>
                <th style="width: 168px">通过 / 参与 (通过率)</th>
                <th style="width: 126px">出题教师</th>
                <th style="width: 168px; text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="pagedProblems.length === 0">
                <td :colspan="isTeacher ? 7 : 8" class="empty-cell">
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
                  <span
                    v-if="item.my_latest_status === 'correct'"
                    class="status-ico is-pass"
                    title="已通过教师终审"
                  >
                    <AppIcon name="check" :size="15" :stroke-width="2.5" />
                  </span>
                  <span
                    v-else-if="item.my_latest_status !== 'unsubmitted'"
                    class="status-ico is-unpass"
                    :title="getStudentStatusBadge(item.my_latest_status).label"
                  >
                    <AppIcon name="minus" :size="15" :stroke-width="2.5" />
                  </span>
                  <span v-else class="status-ico is-none" title="未提交">
                    <AppIcon name="circle" :size="13" />
                  </span>
                </td>

                <td class="ec-mono muted-cell">
                  P{{ String((page - 1) * PAGE_SIZE + idx + 1).padStart(3, "0") }}
                </td>

                <td>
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
                      :class="getStudentStatusBadge(item.my_latest_status).badgeClass"
                    >
                      {{ getStudentStatusBadge(item.my_latest_status).label }}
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
                  <span class="threshold-pill">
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
                  <div class="dl-sub">日常训练 · 长期开放</div>
                </td>

                <td style="text-align: right" @click.stop>
                  <div v-if="!isTeacher || isOwnAssignment(item)" class="row-actions">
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
                  <div v-else class="row-actions">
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

        <!-- 分页条 -->
        <div v-if="filteredTotal > PAGE_SIZE" class="pager-bar">
          <span class="pager-info">
            共 {{ filteredTotal }} 道公开题目 · 第 {{ page }} / {{ totalPages }} 页
          </span>
          <div class="pager-btns">
            <button
              type="button"
              class="ec-btn ec-btn-sm"
              :disabled="page <= 1"
              @click="page -= 1"
            >
              <AppIcon name="chevron-left" :size="13" />
              上一页
            </button>
            <button
              type="button"
              class="ec-btn ec-btn-sm"
              :disabled="page >= totalPages"
              @click="page += 1"
            >
              下一页
              <AppIcon name="chevron-right" :size="13" />
            </button>
          </div>
        </div>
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
  background: var(--bg);
  display: flex;
  flex-direction: column;
}

/* ==================== 顶栏导航 ==================== */
.prob-topbar {
  height: 54px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 30;
}

.prob-topbar-inner {
  max-width: 1160px;
  height: 100%;
  margin: 0 auto;
  padding: 0 20px;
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

.brand-btn {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  border: none;
  background: transparent;
  padding: 0;
  cursor: pointer;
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
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.brand-name {
  font-size: 15px;
  font-weight: 700;
  letter-spacing: -0.01em;
}

.main-nav {
  display: flex;
  align-items: center;
  gap: 4px;
}

.nav-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--text-2);
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.14s, color 0.14s;
}

.nav-item:hover {
  background: var(--subtle);
  color: var(--text);
}

.nav-item.active {
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.tb-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.user-pill,
.user-pill-btn {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-2);
  padding: 5px 10px;
  border-radius: 7px;
}

.user-pill-btn {
  border: 1px solid transparent;
  background: transparent;
  cursor: pointer;
  transition: background 0.14s, border-color 0.14s;
}

.user-pill-btn:hover {
  background: var(--subtle);
  border-color: var(--border);
  color: var(--text);
}

/* ==================== 主体内容 ==================== */
.prob-main {
  width: 100%;
  max-width: 1160px;
  margin: 0 auto;
  padding: 22px 20px 48px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.intro-box {
  background: linear-gradient(180deg, #f8fafc 0%, #f1f5f9 100%);
  border: 1px solid #dbeafe;
  border-radius: 12px;
  padding: 22px 24px;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

.intro-icon-tile {
  width: 48px;
  height: 48px;
  border-radius: 12px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  color: var(--primary);
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 2px 6px rgba(37, 99, 235, 0.08);
}

.intro-title {
  margin: 2px 0 0;
  font-size: 20px;
  font-weight: 700;
  color: var(--text);
}

.intro-desc {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}

.intro-filter-bar {
  margin-top: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px;
  width: 100%;
}

.search-input-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.search-ico {
  position: absolute;
  left: 10px;
  color: var(--muted);
  pointer-events: none;
}

.f-select,
.f-input {
  height: 34px;
  padding: 0 10px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: #ffffff;
  color: var(--text);
  font-size: 13px;
}

.f-search {
  min-width: 240px;
  padding-left: 30px;
}

.f-select {
  min-width: 142px;
}

.f-select:focus,
.f-input:focus {
  outline: none;
  border-color: var(--primary);
}

/* 概览条 */
.stats-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.stat-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: 8px;
  background: var(--surface);
  border: 1px solid var(--border);
  font-size: 12.8px;
  color: var(--text-2);
}

.stat-pill.stat-pass {
  background: var(--green-soft);
  border-color: #bbf7d0;
  color: var(--green-text);
}

.stat-pill.stat-right {
  margin-left: auto;
}

.st-val {
  font-family: var(--mono);
  font-weight: 700;
}

.err-banner {
  padding: 10px 14px;
  border-radius: 8px;
  background: var(--red-soft);
  color: var(--red-text);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

/* 题目表格 */
.panel-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow: hidden;
}

.table-wrap {
  width: 100%;
  overflow-x: auto;
}

.data-table {
  width: 100%;
  border-collapse: collapse;
}

.data-table th,
.data-table td {
  padding: 12px 14px;
  border-bottom: 1px solid var(--border);
  font-size: 13.2px;
  text-align: left;
  white-space: nowrap;
}

.data-table th {
  background: #f8fafc;
  color: var(--text-2);
  font-weight: 600;
  font-size: 12.6px;
}

.prob-row {
  cursor: pointer;
  transition: background 0.12s;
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

.prob-row:hover {
  background: #f8fafc;
}

.data-table tbody tr:last-child td {
  border-bottom: none;
}

.empty-cell {
  text-align: center !important;
  padding: 40px 16px !important;
  color: var(--muted);
}

.muted-cell {
  color: var(--muted);
}

.status-ico {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 6px;
}

.status-ico.is-pass {
  color: #16a34a;
  background: #dcfce7;
}

.status-ico.is-unpass {
  color: #ea580c;
  background: #ffedd5;
}

.status-ico.is-none {
  color: #94a3b8;
}

.prob-title-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.prob-title-text {
  font-weight: 600;
  color: var(--text);
  font-size: 13.8px;
}

.prob-row:hover .prob-title-text {
  color: var(--primary);
}

.mini-badge {
  font-size: 11.4px;
  padding: 1px 7px;
}

.prob-sub-hint {
  margin-top: 2px;
  font-size: 12px;
  color: var(--muted);
}

.threshold-pill {
  font-size: 12.4px;
  color: var(--text-2);
}

.ratio-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 124px;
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
  background: #e2e8f0;
  overflow: hidden;
}

.ratio-fill {
  height: 100%;
  background: linear-gradient(90deg, #10b981, #0d9488);
  border-radius: 999px;
  transition: width 0.2s ease;
}

.dl-date {
  font-size: 12.5px;
  color: var(--text-2);
}

.dl-sub {
  font-size: 11.8px;
  color: var(--muted);
}

.dl-sub.urgent {
  color: var(--amber-text);
  font-weight: 600;
}

.dl-sub.expired {
  color: var(--red-text);
}

.row-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.pager-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-top: 1px solid var(--border);
  background: #fafbfc;
}

.pager-info {
  font-size: 12.6px;
  color: var(--muted);
}

.pager-btns {
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 768px) {
  .prob-topbar {
    height: auto;
    padding: 8px 0;
  }

  .prob-topbar-inner {
    flex-wrap: wrap;
  }

  .stat-pill.stat-right {
    margin-left: 0;
  }
}
</style>
