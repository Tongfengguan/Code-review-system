<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type {
  AssignmentLanguage,
  ProfileOverviewResponse,
  ProfileProblemItemDTO,
  ProfileProblemListResponse,
  ProfileProblemScope,
  ProfileSubmissionItemDTO,
  ProfileSubmissionListResponse,
  SubmissionStatus,
} from "@/types/api";
import {
  getProfileOverviewApi,
  listProfileProblemsApi,
  listProfileSubmissionsApi,
} from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { useAuthStore } from "@/stores/auth";
import AppIcon from "@/components/AppIcon.vue";
import {
  formatDateTime,
  formatLanguageLabel,
  formatPercent,
  formatShortDateTime,
  getStudentStatusBadge,
} from "@/utils/format";

type ProfileMainTab = "info" | "class" | "problems" | "submissions";
type InfoSubTab = "overview" | "recent" | "settings";
type ProblemFilterScope = ProfileProblemScope;
type BannerThemeKey = "ocean" | "emerald" | "indigo";

const BANNER_STORAGE_KEY = "educode_profile_banner_theme";
const PREF_LANG_STORAGE_KEY = "educode_profile_pref_lang";

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const overviewData = ref<ProfileOverviewResponse | null>(null);
const problemsData = ref<ProfileProblemListResponse | null>(null);
const submissionsData = ref<ProfileSubmissionListResponse | null>(null);

let probDebounceTimer: ReturnType<typeof setTimeout> | null = null;
let subDebounceTimer: ReturnType<typeof setTimeout> | null = null;

// 顶栏 4 大板块
const activeTab = ref<ProfileMainTab>("info");
// 个人信息子标签
const activeInfoSubTab = ref<InfoSubTab>("overview");

// 个性设置（本地持久化）
const bannerTheme = ref<BannerThemeKey>(
  (typeof window !== "undefined" &&
    (window.localStorage.getItem(BANNER_STORAGE_KEY) as BannerThemeKey | null)) ||
    "ocean"
);
const preferredLang = ref<string>(
  (typeof window !== "undefined" &&
    window.localStorage.getItem(PREF_LANG_STORAGE_KEY)) ||
    "auto"
);

// 「我的题目」筛选状态
const problemScope = ref<ProblemFilterScope>("submitted");
const problemKeyword = ref<string>("");
const problemLangFilter = ref<"" | AssignmentLanguage>("");

// 「提交记录」筛选与分页状态
const subKeyword = ref<string>("");
const subStatusFilter = ref<"" | SubmissionStatus>("");
const subLangFilter = ref<"" | AssignmentLanguage>("");
const subPage = ref<number>(1);
const SUB_PAGE_SIZE = 12;

// 折线图悬浮提示索引
const hoveredPointIdx = ref<number | null>(null);

function normalizeTab(raw: unknown): ProfileMainTab {
  if (raw === "class" || raw === "problems" || raw === "submissions") {
    return raw;
  }
  return "info";
}

watch(
  () => route.query.tab,
  (q) => {
    activeTab.value = normalizeTab(q);
  },
  { immediate: true }
);

function switchMainTab(tab: ProfileMainTab): void {
  activeTab.value = tab;
  if (route.query.tab !== tab) {
    void router.replace({ path: "/profile", query: { tab } });
  }
}

function savePreferences(): void {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(BANNER_STORAGE_KEY, bannerTheme.value);
    window.localStorage.setItem(PREF_LANG_STORAGE_KEY, preferredLang.value);
  }
  ElMessage.success("个人偏好设置已保存");
}

async function fetchOverview(): Promise<void> {
  overviewData.value = await getProfileOverviewApi();
}

async function fetchProfileProblems(): Promise<void> {
  problemsData.value = await listProfileProblemsApi({
    scope: problemScope.value,
    language: problemLangFilter.value || undefined,
    keyword: problemKeyword.value.trim() || undefined,
  });
}

async function fetchProfileSubmissions(): Promise<void> {
  submissionsData.value = await listProfileSubmissionsApi({
    keyword: subKeyword.value.trim() || undefined,
    status: subStatusFilter.value || undefined,
    language: subLangFilter.value || undefined,
    page: subPage.value,
    page_size: SUB_PAGE_SIZE,
  });
}

async function loadProfileData(): Promise<void> {
  loading.value = true;
  errorMsg.value = "";
  try {
    await Promise.all([
      fetchOverview(),
      fetchProfileProblems(),
      fetchProfileSubmissions(),
    ]);
  } catch (err: unknown) {
    errorMsg.value =
      err instanceof ApiHttpError
        ? err.detail
        : "加载个人中心数据失败，请检查网络连接后重试";
  } finally {
    loading.value = false;
  }
}

// ============================================================================
// 计算统计指标（由后端 /api/v1/profile/* 真实聚合返回）
// ============================================================================

const totalPublicAssignmentCount = computed<number>(
  () => overviewData.value?.stats.total_public_assignments ?? 0
);

const submittedAssignmentCount = computed<number>(
  () => overviewData.value?.stats.submitted_assignment_count ?? 0
);

const passedAssignmentCount = computed<number>(
  () => overviewData.value?.stats.passed_assignment_count ?? 0
);

const unpassedSubmittedCount = computed<number>(
  () => overviewData.value?.stats.unpassed_assignment_count ?? 0
);

const totalSubmissionCount = computed<number>(
  () => overviewData.value?.stats.total_submission_count ?? 0
);

const acRateText = computed<string>(() =>
  formatPercent(overviewData.value?.stats.pass_rate ?? 0, 0)
);

const avgFinalScore = computed<number | null>(
  () => overviewData.value?.stats.avg_final_score ?? null
);

const latestSubmitTime = computed<string>(() => {
  const ts = overviewData.value?.stats.latest_submitted_at;
  return ts ? formatDateTime(ts) : "暂无提交";
});

const userInitial = computed<string>(() => {
  const name =
    overviewData.value?.user.display_name?.trim() ||
    authStore.user?.display_name?.trim() ||
    "U";
  return name.slice(0, 1).toUpperCase();
});

const gradeBadgeText = computed<string>(() => {
  const no = authStore.user?.student_no || authStore.user?.username || "";
  const m = no.match(/^(20\d{2})/);
  return m ? `${m[1]} 级` : "课程学生";
});

const dominantLanguageLabel = computed<string>(() => {
  if (preferredLang.value !== "auto") {
    return formatLanguageLabel(preferredLang.value as AssignmentLanguage);
  }
  const backendLang = overviewData.value?.stats.dominant_language;
  if (backendLang) {
    return formatLanguageLabel(backendLang);
  }
  return "Python 3";
});

// ============================================================================
// 折线图数据（纯 SVG，由后端 score_trend 提供）
// ============================================================================

interface ScoreChartPoint {
  label: string;
  shortDate: string;
  title: string;
  score: number;
  status: SubmissionStatus;
  x: number;
  y: number;
}

const CHART_W = 760;
const CHART_H = 220;
const PAD_L = 42;
const PAD_R = 24;
const PAD_T = 20;
const PAD_B = 34;

const scoreChartPoints = computed<ScoreChartPoint[]>(() => {
  const recent = overviewData.value?.score_trend ?? [];
  if (recent.length === 0) return [];

  const innerW = CHART_W - PAD_L - PAD_R;
  const innerH = CHART_H - PAD_T - PAD_B;
  const stepX = recent.length > 1 ? innerW / (recent.length - 1) : 0;

  return recent.map((item, idx) => {
    const score = Math.max(0, Math.min(100, Number(item.score)));
    const x = recent.length === 1 ? PAD_L + innerW / 2 : PAD_L + idx * stepX;
    const y = PAD_T + innerH - (score / 100) * innerH;
    return {
      label: `v${item.version_no}`,
      shortDate: formatShortDateTime(item.created_at),
      title: item.assignment_title,
      score,
      status: item.status,
      x: Math.round(x * 10) / 10,
      y: Math.round(y * 10) / 10,
    };
  });
});

const scorePolylinePoints = computed<string>(() =>
  scoreChartPoints.value.map((p) => `${p.x},${p.y}`).join(" ")
);

const scoreAreaPoints = computed<string>(() => {
  const pts = scoreChartPoints.value;
  if (pts.length === 0) return "";
  const baseY = CHART_H - PAD_B;
  const first = pts[0];
  const last = pts[pts.length - 1];
  return `${first.x},${baseY} ${scorePolylinePoints.value} ${last.x},${baseY}`;
});

// ============================================================================
// 我的班级聚合数据（由后端按授课教师真实聚合）
// ============================================================================

const myClasses = computed(() =>
  (overviewData.value?.classes ?? []).map((cls) => ({
    ...cls,
    updated_at_text: cls.updated_at ? formatShortDateTime(cls.updated_at) : "—",
  }))
);

const primaryClassSummaryText = computed<string>(() => {
  if (myClasses.value.length === 0) return "暂未加入课程班级";
  return myClasses.value
    .map((c) => `${c.class_name}（${c.class_no} · ${c.creator}）`)
    .join(" / ");
});

// ============================================================================
// 我的题目筛选（对接 /api/v1/profile/problems）
// ============================================================================

const filteredProblems = computed<ProfileProblemItemDTO[]>(
  () => problemsData.value?.items ?? []
);

watch([problemScope, problemLangFilter], () => {
  void fetchProfileProblems();
});

watch(problemKeyword, () => {
  if (probDebounceTimer) clearTimeout(probDebounceTimer);
  probDebounceTimer = setTimeout(() => {
    void fetchProfileProblems();
  }, 220);
});

function resetProblemFilters(): void {
  problemScope.value = "submitted";
  problemKeyword.value = "";
  problemLangFilter.value = "";
  void fetchProfileProblems();
}

// ============================================================================
// 提交记录筛选与分页（对接 /api/v1/profile/submissions）
// ============================================================================

const filteredSubmissionsTotal = computed<number>(
  () => submissionsData.value?.total ?? 0
);

const subTotalPages = computed<number>(() =>
  Math.max(1, Math.ceil(filteredSubmissionsTotal.value / SUB_PAGE_SIZE))
);

const pagedSubmissions = computed<ProfileSubmissionItemDTO[]>(
  () => submissionsData.value?.items ?? []
);

const recentTenSubmissions = computed<ProfileSubmissionItemDTO[]>(
  () => overviewData.value?.recent_submissions ?? []
);

watch([subStatusFilter, subLangFilter], () => {
  subPage.value = 1;
  void fetchProfileSubmissions();
});

watch(subKeyword, () => {
  if (subDebounceTimer) clearTimeout(subDebounceTimer);
  subDebounceTimer = setTimeout(() => {
    subPage.value = 1;
    void fetchProfileSubmissions();
  }, 220);
});

watch(subPage, () => {
  void fetchProfileSubmissions();
});

function resetSubmissionFilters(): void {
  subKeyword.value = "";
  subStatusFilter.value = "";
  subLangFilter.value = "";
  subPage.value = 1;
  void fetchProfileSubmissions();
}

function goWorkbench(assignmentId: string): void {
  void router.push(`/workbench/${encodeURIComponent(assignmentId)}`);
}

function viewProblemSubmissions(title: string): void {
  subKeyword.value = title;
  subStatusFilter.value = "";
  subLangFilter.value = "";
  switchMainTab("submissions");
}

function goHall(): void {
  void router.push("/hall");
}

function goPublicProblems(): void {
  void router.push("/problems");
}

async function handleLogout(): Promise<void> {
  authStore.clearSession();
  ElMessage.success("已安全退出登录");
  await router.replace("/login");
}

onMounted(() => {
  void loadProfileData();
});
</script>

<template>
  <div class="profile-page">
    <!-- 顶部导航栏（对齐 XUJCOJ 个人中心导航 + EduCode 品牌体系） -->
    <header class="prof-topbar">
      <div class="prof-topbar-inner">
        <div class="tb-left">
          <button type="button" class="brand-btn" @click="goHall">
            <span class="logo">&lt;/&gt;</span>
            <span class="brand-name">EduCode</span>
          </button>

          <nav class="main-nav" aria-label="个人中心导航">
            <button
              type="button"
              class="nav-item"
              :class="{ active: activeTab === 'info' }"
              @click="switchMainTab('info')"
            >
              <AppIcon name="user" :size="14" />
              <span>个人信息</span>
            </button>
            <button
              type="button"
              class="nav-item"
              :class="{ active: activeTab === 'class' }"
              @click="switchMainTab('class')"
            >
              <AppIcon name="users" :size="14" />
              <span>我的班级</span>
            </button>
            <button
              type="button"
              class="nav-item"
              :class="{ active: activeTab === 'problems' }"
              @click="switchMainTab('problems')"
            >
              <AppIcon name="file-code" :size="14" />
              <span>我的题目</span>
            </button>
            <button
              type="button"
              class="nav-item"
              :class="{ active: activeTab === 'submissions' }"
              @click="switchMainTab('submissions')"
            >
              <AppIcon name="history" :size="14" />
              <span>提交记录</span>
            </button>
          </nav>
        </div>

        <div class="tb-right">
          <button type="button" class="ec-btn ec-btn-sm" @click="goPublicProblems">
            <AppIcon name="file-code" :size="13" />
            公开题库
          </button>
          <button type="button" class="ec-btn ec-btn-sm" @click="goHall">
            <AppIcon name="arrow-left" :size="13" />
            返回作业大厅
          </button>
          <span v-if="authStore.user" class="user-pill">
            {{ authStore.user.display_name }}
          </span>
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

    <main v-loading="loading" class="prof-main">
      <div v-if="errorMsg" class="err-banner">
        <span>{{ errorMsg }}</span>
        <button type="button" class="ec-btn ec-btn-sm" @click="loadProfileData">
          重试
        </button>
      </div>

      <!-- ==================== 1. 个人信息 ==================== -->
      <section v-if="activeTab === 'info'" class="info-section">
        <!-- 封面 + 重叠头像卡 -->
        <div class="profile-hero-card">
          <div class="hero-cover" :class="`theme-${bannerTheme}`">
            <div class="cover-pattern"></div>
            <div class="cover-meta-badge">
              EduCode 人机协同编程学习档案
            </div>
          </div>

          <div class="hero-body">
            <div class="avatar-wrap">
              <div class="avatar-square">{{ userInitial }}</div>
            </div>

            <div class="hero-identity">
              <div class="hero-name-row">
                <h1 class="hero-username">
                  {{ authStore.user?.display_name || "未命名用户" }}
                </h1>
                <span class="pill-tag pill-green">{{ gradeBadgeText }}</span>
                <span class="pill-tag pill-sky">{{ dominantLanguageLabel }}</span>
              </div>
              <div class="hero-sub">
                学号 / 账号：
                <span class="ec-mono">{{
                  authStore.user?.student_no || authStore.user?.username || "—"
                }}</span>
                <span class="sub-dot">·</span>
                已通过 <strong>{{ passedAssignmentCount }}</strong> 题，累计提交
                <strong>{{ totalSubmissionCount }}</strong> 次
              </div>
            </div>
          </div>

          <!-- 水平子标签（绿青色下划线高亮，仿 XUJCOJ） -->
          <div class="sub-tabs-bar">
            <button
              type="button"
              class="sub-tab"
              :class="{ active: activeInfoSubTab === 'overview' }"
              @click="activeInfoSubTab = 'overview'"
            >
              信息
            </button>
            <button
              type="button"
              class="sub-tab"
              :class="{ active: activeInfoSubTab === 'recent' }"
              @click="activeInfoSubTab = 'recent'"
            >
              最近提交
            </button>
            <button
              type="button"
              class="sub-tab"
              :class="{ active: activeInfoSubTab === 'settings' }"
              @click="activeInfoSubTab = 'settings'"
            >
              设置
            </button>
          </div>

          <!-- 子标签 1：信息概览表 + 得分走势图 -->
          <div v-if="activeInfoSubTab === 'overview'" class="sub-tab-panel">
            <table class="info-kv-table">
              <tbody>
                <tr>
                  <th>姓名 / 昵称：</th>
                  <td>{{ authStore.user?.display_name || "—" }}</td>
                </tr>
                <tr>
                  <th>学号 / 账号：</th>
                  <td class="ec-mono">
                    {{ authStore.user?.student_no || authStore.user?.username || "—" }}
                  </td>
                </tr>
                <tr>
                  <th>所属班级：</th>
                  <td>{{ primaryClassSummaryText }}</td>
                </tr>
                <tr>
                  <th>通过 / 尝试 / 提交：</th>
                  <td>
                    <strong class="teal-num">{{ passedAssignmentCount }}</strong> 通过 /
                    {{ submittedAssignmentCount }} 题已尝试 /
                    {{ totalSubmissionCount }} 次提交（题面通过率 {{ acRateText }}）
                  </td>
                </tr>
                <tr>
                  <th>终审均分：</th>
                  <td>
                    <span class="teal-num">
                      {{ avgFinalScore != null ? `${avgFinalScore} 分` : "暂无终审成绩" }}
                    </span>
                    <span v-if="passedAssignmentCount > 0" class="muted-note">
                      （已通过 {{ passedAssignmentCount }} / {{ totalPublicAssignmentCount }} 道课程作业）
                    </span>
                  </td>
                </tr>
                <tr>
                  <th>最近提交：</th>
                  <td>{{ latestSubmitTime }}</td>
                </tr>
                <tr>
                  <th>注册时间：</th>
                  <td>{{ formatDateTime(authStore.user?.created_at) }}</td>
                </tr>
              </tbody>
            </table>

            <!-- 得分走势折线图（仿 XUJCOJ Rating Chart） -->
            <div class="chart-card">
              <div class="chart-head">
                <div class="chart-title">近期提交得分趋势</div>
                <div class="chart-sub">
                  展示最近 {{ scoreChartPoints.length }} 次含评分提交（终审分优先，否则取 AI 初审建议分）
                </div>
              </div>

              <div v-if="scoreChartPoints.length === 0" class="chart-empty">
                暂无可绘制的评分提交记录，完成首次代码提交后将自动生成趋势曲线。
              </div>

              <div v-else class="chart-svg-wrap">
                <svg
                  :viewBox="`0 0 ${CHART_W} ${CHART_H}`"
                  class="score-chart-svg"
                  role="img"
                  aria-label="近期提交得分趋势图"
                >
                  <!-- 水平参考网格线 -->
                  <g v-for="tick in [0, 25, 50, 75, 100]" :key="tick">
                    <line
                      :x1="PAD_L"
                      :x2="CHART_W - PAD_R"
                      :y1="PAD_T + (CHART_H - PAD_T - PAD_B) * (1 - tick / 100)"
                      :y2="PAD_T + (CHART_H - PAD_T - PAD_B) * (1 - tick / 100)"
                      stroke="#e2e8f0"
                      stroke-dasharray="3 3"
                    />
                    <text
                      :x="PAD_L - 8"
                      :y="PAD_T + (CHART_H - PAD_T - PAD_B) * (1 - tick / 100) + 4"
                      text-anchor="end"
                      class="axis-tick"
                    >
                      {{ tick }}
                    </text>
                  </g>

                  <!-- 渐变填充区域 -->
                  <defs>
                    <linearGradient id="scoreAreaGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stop-color="#6c618a" stop-opacity="0.22" />
                      <stop offset="100%" stop-color="#6c618a" stop-opacity="0.02" />
                    </linearGradient>
                  </defs>
                  <polygon :points="scoreAreaPoints" fill="url(#scoreAreaGrad)" />

                  <!-- 折线 -->
                  <polyline
                    :points="scorePolylinePoints"
                    fill="none"
                    stroke="#6c618a"
                    stroke-width="2.2"
                    stroke-linejoin="round"
                    stroke-linecap="round"
                  />

                  <!-- 数据点 -->
                  <g
                    v-for="(pt, idx) in scoreChartPoints"
                    :key="`${pt.title}-${idx}`"
                    class="chart-pt-group"
                    @mouseenter="hoveredPointIdx = idx"
                    @mouseleave="hoveredPointIdx = null"
                  >
                    <circle
                      :cx="pt.x"
                      :cy="pt.y"
                      :r="hoveredPointIdx === idx ? 5.5 : 3.8"
                      fill="#fffdf9"
                      stroke="#6c618a"
                      stroke-width="2.2"
                    />
                    <text
                      v-if="
                        scoreChartPoints.length <= 8 ||
                        idx === 0 ||
                        idx === scoreChartPoints.length - 1 ||
                        idx % 2 === 0
                      "
                      :x="pt.x"
                      :y="CHART_H - 10"
                      text-anchor="middle"
                      class="axis-tick"
                    >
                      {{ pt.shortDate.slice(0, 5) }}
                    </text>
                  </g>
                </svg>

                <div
                  v-if="hoveredPointIdx !== null && scoreChartPoints[hoveredPointIdx]"
                  class="chart-hover-bar"
                >
                  <strong>{{ scoreChartPoints[hoveredPointIdx].title }}</strong>
                  <span class="ec-mono">{{ scoreChartPoints[hoveredPointIdx].label }}</span>
                  <span>得分：<strong>{{ scoreChartPoints[hoveredPointIdx].score }} 分</strong></span>
                  <span class="muted-note">{{ scoreChartPoints[hoveredPointIdx].shortDate }}</span>
                </div>
              </div>
            </div>
          </div>

          <!-- 子标签 2：最近 10 条提交 -->
          <div v-else-if="activeInfoSubTab === 'recent'" class="sub-tab-panel">
            <div class="notice-strip">
              <span>仅显示最近 10 条提交记录</span>
              <button
                type="button"
                class="link-btn"
                @click="switchMainTab('submissions')"
              >
                前往提交记录查看更多 →
              </button>
            </div>

            <div class="table-wrap">
              <table class="data-table">
                <thead>
                  <tr>
                    <th style="width: 84px">版本</th>
                    <th>题目</th>
                    <th style="width: 136px">状态</th>
                    <th style="width: 96px">公开用例</th>
                    <th style="width: 88px">得分</th>
                    <th style="width: 96px">语言</th>
                    <th style="width: 138px">提交时间</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-if="recentTenSubmissions.length === 0">
                    <td colspan="7" class="empty-cell">暂无提交记录</td>
                  </tr>
                  <tr v-for="row in recentTenSubmissions" :key="row.id">
                    <td class="ec-mono">v{{ row.version_no }}</td>
                    <td>
                      <button
                        type="button"
                        class="table-link"
                        @click="goWorkbench(row.assignment_id)"
                      >
                        {{ row.assignment_title }}
                      </button>
                    </td>
                    <td>
                      <span
                        class="ec-badge"
                        :class="getStudentStatusBadge(row.status).badgeClass"
                      >
                        <AppIcon
                          :name="getStudentStatusBadge(row.status).icon"
                          :size="12"
                        />
                        {{ getStudentStatusBadge(row.status).label }}
                      </span>
                    </td>
                    <td class="ec-mono">
                      {{
                        row.public_total_count != null
                          ? `${row.public_passed_count ?? 0}/${row.public_total_count}`
                          : "—"
                      }}
                    </td>
                    <td class="ec-mono">
                      <strong>{{ row.final_score ?? row.ai_score ?? "—" }}</strong>
                    </td>
                    <td>
                      <span class="ec-badge b-gray ec-mono">
                        {{ formatLanguageLabel(row.language) }}
                      </span>
                    </td>
                    <td class="muted-cell">{{ formatShortDateTime(row.created_at) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- 子标签 3：个性设置 -->
          <div v-else class="sub-tab-panel settings-panel">
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-title">个人主页封面配色</div>
                <div class="setting-desc">切换个人中心顶部横幅的视觉主题风格</div>
              </div>
              <div class="theme-pills">
                <button
                  type="button"
                  class="theme-chip"
                  :class="{ active: bannerTheme === 'ocean' }"
                  @click="bannerTheme = 'ocean'"
                >
                  <span class="swatch sw-ocean"></span>
                  晴海蓝青
                </button>
                <button
                  type="button"
                  class="theme-chip"
                  :class="{ active: bannerTheme === 'emerald' }"
                  @click="bannerTheme = 'emerald'"
                >
                  <span class="swatch sw-emerald"></span>
                  翡翠森绿
                </button>
                <button
                  type="button"
                  class="theme-chip"
                  :class="{ active: bannerTheme === 'indigo' }"
                  @click="bannerTheme = 'indigo'"
                >
                  <span class="swatch sw-indigo"></span>
                  暮云靛蓝
                </button>
              </div>
            </div>

            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-title">主力编程语言徽章</div>
                <div class="setting-desc">默认按历史提交频率自动识别，也可手动指定展示</div>
              </div>
              <select v-model="preferredLang" class="pref-select">
                <option value="auto">自动识别（按提交记录）</option>
                <option value="python">Python 3</option>
                <option value="c">C 11</option>
                <option value="cpp">C++ 17</option>
              </select>
            </div>

            <div class="setting-actions">
              <button
                type="button"
                class="ec-btn ec-btn-primary"
                @click="savePreferences"
              >
                <AppIcon name="check" :size="14" />
                保存偏好设置
              </button>
            </div>
          </div>
        </div>
      </section>

      <!-- ==================== 2. 我的班级 ==================== -->
      <section v-else-if="activeTab === 'class'" class="tab-section">
        <div class="intro-box">
          <div class="intro-icon-tile">
            <AppIcon name="users" :size="24" />
          </div>
          <h1 class="intro-title">我的班级</h1>
          <p class="intro-desc">
            专注课程编程训练，按时完成作业并通过 AI 初审与教师终审核定成绩
          </p>
        </div>

        <div class="panel-card">
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 130px">班级号</th>
                  <th style="width: 120px">班级类型</th>
                  <th>班级名称</th>
                  <th style="width: 140px">创建者</th>
                  <th style="width: 130px">作业进度</th>
                  <th style="width: 150px">最后更新于</th>
                  <th style="width: 120px; text-align: right">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="cls in myClasses" :key="cls.class_no">
                  <td class="ec-mono"><strong>{{ cls.class_no }}</strong></td>
                  <td>
                    <span class="ec-badge b-blue">{{ cls.class_type }}</span>
                  </td>
                  <td>
                    <button type="button" class="table-link" @click="goHall">
                      {{ cls.class_name }}
                    </button>
                  </td>
                  <td>{{ cls.creator }}</td>
                  <td class="ec-mono">
                    <strong class="teal-num">{{ cls.passed_count }}</strong> /
                    {{ cls.assignment_count }} 题
                  </td>
                  <td class="muted-cell">{{ cls.updated_at_text }}</td>
                  <td style="text-align: right">
                    <button
                      type="button"
                      class="ec-btn ec-btn-sm ec-btn-primary"
                      @click="goHall"
                    >
                      进入作业大厅
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- ==================== 3. 我的题目 ==================== -->
      <section v-else-if="activeTab === 'problems'" class="tab-section">
        <div class="intro-box">
          <div class="intro-icon-tile">
            <AppIcon name="file-code" :size="24" />
          </div>
          <h1 class="intro-title">我的题目</h1>
          <p class="intro-desc">
            汇总已提交过的通过与未通过题目，快速定位待修改与已归档作业
          </p>

          <!-- 仿 XUJCOJ 两行式筛选工具栏 -->
          <div class="intro-filter-bar">
            <select v-model="problemScope" class="f-select">
              <option value="submitted">提交过的题目 ({{ submittedAssignmentCount }})</option>
              <option value="passed">已通过的题目 ({{ passedAssignmentCount }})</option>
              <option value="unpassed">未通过的题目 ({{ unpassedSubmittedCount }})</option>
              <option value="all">全部课程题目 ({{ totalPublicAssignmentCount }})</option>
            </select>

            <select v-model="problemLangFilter" class="f-select f-select-sm">
              <option value="">全部语言</option>
              <option value="python">Python 3</option>
              <option value="c">C 11</option>
              <option value="cpp">C++ 17</option>
            </select>

            <input
              v-model="problemKeyword"
              type="text"
              class="f-input"
              placeholder="搜索题目名称或语言..."
            />

            <button
              type="button"
              class="ec-btn ec-btn-sm"
              title="重置筛选"
              @click="resetProblemFilters"
            >
              <AppIcon name="refresh" :size="13" />
              重置
            </button>
          </div>
        </div>

        <!-- 通过 / 未通过快捷状态条 -->
        <div class="prob-summary-strip">
          <span class="sum-chip sum-pass">
            <AppIcon name="check" :size="13" />
            已通过：<strong>{{ passedAssignmentCount }}</strong> 题
          </span>
          <span class="sum-chip sum-fail">
            <AppIcon name="minus" :size="13" />
            已提交未通过：<strong>{{ unpassedSubmittedCount }}</strong> 题
          </span>
          <span class="sum-chip sum-total">
            当前筛选结果：<strong>{{ filteredProblems.length }}</strong> 题
          </span>
        </div>

        <div class="panel-card">
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 58px; text-align: center">结果</th>
                  <th style="width: 74px">序号</th>
                  <th>题目</th>
                  <th style="width: 112px">语言</th>
                  <th style="width: 132px">当前状态</th>
                  <th style="width: 96px">我的得分</th>
                  <th style="width: 90px">我的提交</th>
                  <th style="width: 120px">班级 AC / 参与</th>
                  <th style="width: 148px; text-align: right">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="filteredProblems.length === 0">
                  <td colspan="9" class="empty-cell">
                    当前筛选条件下暂无符合条件的题目
                  </td>
                </tr>
                <tr v-for="(item, idx) in filteredProblems" :key="item.id">
                  <td style="text-align: center">
                    <span
                      v-if="item.my_latest_status === 'correct'"
                      class="status-icon-cell is-pass"
                      title="已通过教师终审"
                    >
                      <AppIcon name="check" :size="15" :stroke-width="2.5" />
                    </span>
                    <span
                      v-else-if="item.my_latest_status !== 'unsubmitted'"
                      class="status-icon-cell is-unpass"
                      title="已提交但尚未通过"
                    >
                      <AppIcon name="minus" :size="15" :stroke-width="2.5" />
                    </span>
                    <span
                      v-else
                      class="status-icon-cell is-none"
                      title="未提交"
                    >
                      <AppIcon name="circle" :size="13" />
                    </span>
                  </td>
                  <td class="ec-mono muted-cell">
                    #{{ String(idx + 1).padStart(2, "0") }}
                  </td>
                  <td>
                    <button
                      type="button"
                      class="table-link"
                      @click="goWorkbench(item.id)"
                    >
                      {{ item.title }}
                    </button>
                  </td>
                  <td>
                    <span class="ec-badge b-gray ec-mono">
                      {{ formatLanguageLabel(item.language) }}
                    </span>
                  </td>
                  <td>
                    <span
                      class="ec-badge"
                      :class="getStudentStatusBadge(item.my_latest_status).badgeClass"
                    >
                      <AppIcon
                        :name="getStudentStatusBadge(item.my_latest_status).icon"
                        :size="12"
                      />
                      {{ getStudentStatusBadge(item.my_latest_status).label }}
                    </span>
                  </td>
                  <td class="ec-mono">
                    <strong v-if="item.my_final_score != null" class="teal-num">
                      {{ item.my_final_score }} 分
                    </strong>
                    <span v-else-if="item.my_latest_ai_score != null">
                      {{ item.my_latest_ai_score }} 分
                    </span>
                    <span v-else class="muted-cell">—</span>
                  </td>
                  <td class="ec-mono">
                    {{ item.my_submission_count }} 次
                  </td>
                  <td class="ec-mono muted-cell">
                    {{ item.passed_count }} / {{ item.participant_count }}
                  </td>
                  <td style="text-align: right">
                    <div class="row-actions">
                      <button
                        type="button"
                        class="ec-btn ec-btn-ghost ec-btn-sm"
                        title="查看该题提交记录"
                        @click="viewProblemSubmissions(item.title)"
                      >
                        记录
                      </button>
                      <button
                        type="button"
                        class="ec-btn ec-btn-sm ec-btn-primary"
                        @click="goWorkbench(item.id)"
                      >
                        <AppIcon name="send" :size="12" />
                        作答
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- ==================== 4. 提交记录 ==================== -->
      <section v-else class="tab-section">
        <div class="intro-box">
          <div class="intro-icon-tile">
            <AppIcon name="history" :size="24" />
          </div>
          <h1 class="intro-title">提交记录</h1>
          <p class="intro-desc">
            查看全部历史代码提交版本、公开测试通过情况、AI 初审建议分与教师终审结果
          </p>

          <div class="intro-filter-bar">
            <input
              v-model="subKeyword"
              type="text"
              class="f-input"
              placeholder="搜索题目名称或版本号（如 v2）..."
            />

            <select v-model="subStatusFilter" class="f-select">
              <option value="">全部状态</option>
              <option value="correct">已通过 (correct)</option>
              <option value="pending_teacher">待教师终审 (pending_teacher)</option>
              <option value="returned">教师退回 (returned)</option>
              <option value="ai_rejected">AI 需修改 (ai_rejected)</option>
              <option value="superseded">已被新版覆盖 (superseded)</option>
              <option value="failed">评审异常 (failed)</option>
            </select>

            <select v-model="subLangFilter" class="f-select f-select-sm">
              <option value="">全部语言</option>
              <option value="python">Python 3</option>
              <option value="c">C 11</option>
              <option value="cpp">C++ 17</option>
            </select>

            <button
              type="button"
              class="ec-btn ec-btn-sm"
              @click="resetSubmissionFilters"
            >
              重置
            </button>
            <button
              type="button"
              class="ec-btn ec-btn-sm"
              @click="loadProfileData"
            >
              <AppIcon name="refresh" :size="13" />
              刷新
            </button>
          </div>
        </div>

        <div class="panel-card">
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th style="width: 118px">提交编号</th>
                  <th>题目</th>
                  <th style="width: 142px">状态</th>
                  <th style="width: 96px">公开用例</th>
                  <th style="width: 96px">AI 初审分</th>
                  <th style="width: 96px">教师终审分</th>
                  <th style="width: 96px">语言</th>
                  <th style="width: 142px">提交时间</th>
                  <th style="width: 86px; text-align: right">详情</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="pagedSubmissions.length === 0">
                  <td colspan="9" class="empty-cell">
                    当前筛选条件下暂无提交记录
                  </td>
                </tr>
                <tr v-for="row in pagedSubmissions" :key="row.id">
                  <td class="ec-mono">
                    <span class="sub-id-tag">{{ row.id.slice(0, 8) }}</span>
                    <span class="ver-pill">v{{ row.version_no }}</span>
                  </td>
                  <td>
                    <button
                      type="button"
                      class="table-link"
                      @click="goWorkbench(row.assignment_id)"
                    >
                      {{ row.assignment_title }}
                    </button>
                  </td>
                  <td>
                    <span
                      class="ec-badge"
                      :class="getStudentStatusBadge(row.status).badgeClass"
                    >
                      <AppIcon
                        :name="getStudentStatusBadge(row.status).icon"
                        :size="12"
                      />
                      {{ getStudentStatusBadge(row.status).label }}
                    </span>
                  </td>
                  <td class="ec-mono">
                    {{
                      row.public_total_count != null
                        ? `${row.public_passed_count ?? 0}/${row.public_total_count}`
                        : "—"
                    }}
                  </td>
                  <td class="ec-mono">
                    {{ row.ai_score != null ? `${row.ai_score}` : "—" }}
                  </td>
                  <td class="ec-mono">
                    <strong v-if="row.final_score != null" class="teal-num">
                      {{ row.final_score }}
                    </strong>
                    <span v-else class="muted-cell">—</span>
                  </td>
                  <td>
                    <span class="ec-badge b-gray ec-mono">
                      {{ formatLanguageLabel(row.language) }}
                    </span>
                  </td>
                  <td class="muted-cell">{{ formatShortDateTime(row.created_at) }}</td>
                  <td style="text-align: right">
                    <button
                      type="button"
                      class="ec-btn ec-btn-ghost ec-btn-sm"
                      @click="goWorkbench(row.assignment_id)"
                    >
                      查看
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 分页条 -->
          <div v-if="filteredSubmissionsTotal > SUB_PAGE_SIZE" class="pager-bar">
            <span class="pager-info">
              共 {{ filteredSubmissionsTotal }} 条记录 · 第 {{ subPage }} / {{ subTotalPages }} 页
            </span>
            <div class="pager-btns">
              <button
                type="button"
                class="ec-btn ec-btn-sm"
                :disabled="subPage <= 1"
                @click="subPage -= 1"
              >
                <AppIcon name="chevron-left" :size="13" />
                上一页
              </button>
              <button
                type="button"
                class="ec-btn ec-btn-sm"
                :disabled="subPage >= subTotalPages"
                @click="subPage += 1"
              >
                下一页
                <AppIcon name="chevron-right" :size="13" />
              </button>
            </div>
          </div>
        </div>
      </section>
    </main>
  </div>
</template>

<style scoped>
.profile-page {
  min-height: 100vh;
  background: transparent;
  display: flex;
  flex-direction: column;
}

/* ==================== 顶栏导航 ==================== */
.prof-topbar {
  height: 56px;
  background: var(--topbar-bg);
  backdrop-filter: saturate(180%) blur(12px);
  border-bottom: 1.5px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 30;
}

.prof-topbar-inner {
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
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: linear-gradient(135deg, #433e4e 0%, #2e2c34 100%);
  color: #fffdf9;
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 2px 8px rgba(46, 44, 52, 0.24);
}

.brand-name {
  font-size: 15.5px;
  font-weight: 700;
  letter-spacing: -0.015em;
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
  color: var(--primary);
  font-weight: 600;
}

.tb-right {
  display: flex;
  align-items: center;
  gap: 6px;
}

.user-pill {
  font-size: 12.8px;
  font-weight: 600;
  color: var(--text);
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--subtle);
}

/* ==================== 主体容器 ==================== */
.prof-main {
  width: 100%;
  max-width: 1180px;
  margin: 0 auto;
  padding: 26px 24px 56px;
  flex: 1;
}

.err-banner {
  margin-bottom: 16px;
  padding: 10px 14px;
  border-radius: 10px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

/* ==================== 1. 个人信息 Hero Card ==================== */
.profile-hero-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-card);
}

.hero-cover {
  height: 144px;
  position: relative;
  overflow: hidden;
}

.hero-cover.theme-ocean {
  background: linear-gradient(125deg, #554b70 0%, #7c6f9c 52%, #e6b8b2 100%);
}

.hero-cover.theme-emerald {
  background: linear-gradient(125deg, #2c6d53 0%, #5a9c82 55%, #cfc6b8 100%);
}

.hero-cover.theme-indigo {
  background: linear-gradient(125deg, #2e2c34 0%, #6c618a 55%, #b98da8 100%);
}

.cover-pattern {
  position: absolute;
  inset: 0;
  background-image:
    radial-gradient(at 80% 20%, rgba(255, 255, 255, 0.22) 0px, transparent 55%),
    radial-gradient(rgba(255, 255, 255, 0.24) 1px, transparent 1px);
  background-size: 100% 100%, 22px 22px;
  opacity: 0.65;
}

.cover-meta-badge {
  position: absolute;
  right: 20px;
  bottom: 14px;
  padding: 4px 11px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.16);
  border: 1px solid rgba(255, 255, 255, 0.24);
  backdrop-filter: blur(8px);
  color: #ffffff;
  font-size: 11.8px;
  font-weight: 500;
  letter-spacing: 0.01em;
}

.hero-body {
  display: flex;
  align-items: flex-end;
  gap: 18px;
  padding: 0 26px 20px;
}

.avatar-wrap {
  margin-top: -42px;
  position: relative;
  z-index: 2;
}

.avatar-square {
  width: 84px;
  height: 84px;
  border-radius: 18px;
  border: 4px solid var(--surface);
  background: linear-gradient(135deg, #6c618a 0%, #9b8fb8 100%);
  color: #ffffff;
  font-size: 32px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 8px 20px -4px rgba(43, 40, 50, 0.22);
}

.hero-identity {
  padding-top: 12px;
  min-width: 0;
}

.hero-name-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.hero-username {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.02em;
  line-height: 1.25;
}

.pill-tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8.5px;
  border-radius: 6px;
  font-size: 11.8px;
  font-weight: 600;
  line-height: 1.45;
  border: 1px solid transparent;
}

.pill-green {
  background: var(--green-soft);
  color: var(--green-text);
  border-color: rgba(16, 185, 129, 0.22);
}

.pill-sky {
  background: var(--primary-soft);
  color: var(--primary);
  border-color: rgba(37, 99, 235, 0.2);
}

.hero-sub {
  margin-top: 5px;
  font-size: 13px;
  color: var(--text-2);
}

.sub-dot {
  margin: 0 6px;
  color: var(--muted);
}

/* 水平子标签栏（与品牌蓝统一） */
.sub-tabs-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 26px;
  border-top: 1px solid var(--border-subtle);
  border-bottom: 1px solid var(--border);
  background: var(--subtle-2);
}

.sub-tab {
  position: relative;
  border: none;
  background: transparent;
  padding: 12px 14px;
  font-size: 13.5px;
  font-weight: 500;
  color: var(--muted);
  cursor: pointer;
  transition: color 0.14s ease;
}

.sub-tab:hover {
  color: var(--text);
}

.sub-tab.active {
  color: var(--primary);
  font-weight: 600;
}

.sub-tab.active::after {
  content: "";
  position: absolute;
  left: 8px;
  right: 8px;
  bottom: 0;
  height: 2.5px;
  border-radius: 3px 3px 0 0;
  background: var(--primary);
}

.sub-tab-panel {
  padding: 22px 26px 26px;
}

/* 经典 2 列键值表 */
.info-kv-table {
  width: 100%;
  border-collapse: collapse;
  margin-bottom: 22px;
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
}

.info-kv-table th,
.info-kv-table td {
  padding: 11px 14px;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 13.4px;
  text-align: left;
}

.info-kv-table tr:last-child th,
.info-kv-table tr:last-child td {
  border-bottom: none;
}

.info-kv-table th {
  width: 176px;
  color: var(--muted);
  font-weight: 600;
  background: var(--subtle-2);
}

.teal-num {
  color: var(--primary);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.muted-note {
  color: var(--muted);
  font-size: 12.4px;
}

/* 折线图卡片 */
.chart-card {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 18px 20px;
  background: var(--subtle-2);
}

.chart-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.chart-title {
  font-size: 14.2px;
  font-weight: 700;
  color: var(--text);
}

.chart-sub {
  font-size: 12px;
  color: var(--muted);
}

.chart-empty {
  padding: 34px 16px;
  text-align: center;
  font-size: 13px;
  color: var(--muted);
}

.chart-svg-wrap {
  width: 100%;
}

.score-chart-svg {
  width: 100%;
  height: auto;
  display: block;
}

.axis-tick {
  font-size: 11px;
  fill: #64748b;
  font-family: var(--mono);
}

.chart-pt-group {
  cursor: pointer;
}

.chart-hover-bar {
  margin-top: 10px;
  padding: 8px 13px;
  border-radius: 8px;
  background: var(--primary-soft);
  border: 1px solid var(--primary-border);
  color: var(--primary-hover);
  font-size: 12.6px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

/* 最近提交提示条 */
.notice-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  margin-bottom: 12px;
  border-radius: 9px;
  background: var(--subtle-2);
  border: 1px solid var(--border);
  font-size: 13px;
  color: var(--text-2);
}

.link-btn {
  border: none;
  background: transparent;
  color: var(--primary);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  padding: 0;
}

.link-btn:hover {
  text-decoration: underline;
}

/* 个性设置 */
.settings-panel {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.setting-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border-subtle);
}

.setting-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text);
}

.setting-desc {
  margin-top: 2px;
  font-size: 12.5px;
  color: var(--muted);
}

.theme-pills {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.theme-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 12px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--surface);
  color: var(--text-2);
  font-size: 13px;
  cursor: pointer;
  transition: all 0.14s ease;
}

.theme-chip:hover {
  border-color: #94a3b8;
}

.theme-chip.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.swatch {
  width: 14px;
  height: 14px;
  border-radius: 4px;
}

.sw-ocean {
  background: linear-gradient(135deg, #6c618a, #e6b8b2);
}

.sw-emerald {
  background: linear-gradient(135deg, #2c6d53, #cfc6b8);
}

.sw-indigo {
  background: linear-gradient(135deg, #2e2c34, #b98da8);
}

.pref-select {
  height: 34px;
  padding: 0 10px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--surface);
  color: var(--text);
  font-size: 13px;
}

.setting-actions {
  display: flex;
  justify-content: flex-end;
}

/* ==================== 2/3/4 板块顶部 Intro Box ==================== */
.tab-section {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.intro-box {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 20px 24px;
  box-shadow: var(--shadow-card);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 7px;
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
}

.intro-title {
  margin: 2px 0 0;
  font-size: 19px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.015em;
}

.intro-desc {
  margin: 0;
  font-size: 12.8px;
  color: var(--muted);
}

.intro-filter-bar {
  margin-top: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px;
  width: 100%;
}

.f-select,
.f-input {
  height: 34px;
  padding: 0 11px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: #fafbfd;
  color: var(--text);
  font-size: 13px;
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s;
}

.f-select {
  min-width: 168px;
}

.f-select-sm {
  min-width: 112px;
}

.f-input {
  min-width: 224px;
}

.f-select:focus,
.f-input:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

/* 题目摘要统计条 */
.prob-summary-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.sum-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: 8px;
  font-size: 12.6px;
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--text-2);
  box-shadow: var(--shadow-xs);
}

.sum-pass {
  color: var(--green-text);
  background: var(--green-soft);
  border-color: var(--green-border);
}

.sum-fail {
  color: var(--amber-text);
  background: var(--amber-soft);
  border-color: var(--amber-border);
}

/* 通用数据卡片与表格 */
.panel-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-card);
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
  padding: 12px 15px;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 13.2px;
  text-align: left;
  white-space: nowrap;
}

.data-table th {
  background: var(--subtle-2);
  color: var(--muted);
  font-weight: 600;
  font-size: 12px;
  border-bottom: 1px solid var(--border);
}

.data-table tbody tr:hover {
  background: #f8f4fc;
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

.table-link {
  border: none;
  background: transparent;
  padding: 0;
  color: var(--primary);
  font-weight: 600;
  font-size: 13.4px;
  cursor: pointer;
  text-align: left;
}

.table-link:hover {
  text-decoration: underline;
}

.status-icon-cell {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 7px;
}

.status-icon-cell.is-pass {
  color: #059669;
  background: #ecfdf5;
  border: 1px solid rgba(16, 185, 129, 0.22);
}

.status-icon-cell.is-unpass {
  color: #d97706;
  background: #fffbeb;
  border: 1px solid rgba(245, 158, 11, 0.25);
}

.status-icon-cell.is-none {
  color: #94a3b8;
}

.row-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.sub-id-tag {
  color: var(--text-2);
  font-size: 12.4px;
}

.ver-pill {
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--subtle);
  color: var(--text-2);
  font-size: 11.4px;
  font-weight: 600;
}

/* 分页 */
.pager-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-top: 1px solid var(--border-subtle);
  background: var(--subtle-2);
}

.pager-info {
  font-size: 12.5px;
  color: var(--muted);
}

.pager-btns {
  display: flex;
  align-items: center;
  gap: 8px;
}

@media (max-width: 768px) {
  .prof-topbar {
    height: auto;
    padding: 8px 0;
  }

  .prof-topbar-inner {
    flex-wrap: wrap;
  }

  .main-nav {
    flex-wrap: wrap;
  }

  .hero-body {
    flex-direction: column;
    align-items: flex-start;
  }

  .info-kv-table th {
    width: 120px;
  }
}
</style>
