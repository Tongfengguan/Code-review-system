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
import { useAuthStore } from "@/stores/auth";
import { useDebouncedWatch } from "@/composables/useDebouncedWatch";
import { useLogout } from "@/composables/useLogout";
import { getApiErrorMessage } from "@/utils/browser";
import { formatShortDateTime } from "@/utils/format";
import AppIcon from "@/components/AppIcon.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import ProfileOverviewTab from "@/components/profile/ProfileOverviewTab.vue";
import ProfileProblemsTab from "@/components/profile/ProfileProblemsTab.vue";
import ProfileSubmissionsTab from "@/components/profile/ProfileSubmissionsTab.vue";

type ProfileMainTab = "info" | "class" | "problems" | "submissions";

const SUB_PAGE_SIZE = 12;

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const { handleLogout } = useLogout();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const overviewData = ref<ProfileOverviewResponse | null>(null);
const problemsData = ref<ProfileProblemListResponse | null>(null);
const submissionsData = ref<ProfileSubmissionListResponse | null>(null);

const activeTab = ref<ProfileMainTab>("info");
const problemScope = ref<ProfileProblemScope>("submitted");
const problemKeyword = ref<string>("");
const problemLangFilter = ref<"" | AssignmentLanguage>("");

const subKeyword = ref<string>("");
const subStatusFilter = ref<"" | SubmissionStatus>("");
const subLangFilter = ref<"" | AssignmentLanguage>("");
const subPage = ref<number>(1);

function normalizeTab(raw: unknown): ProfileMainTab {
  if (raw === "class" || raw === "problems" || raw === "submissions") return raw;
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

let problemsReqSeq = 0;
let submissionsReqSeq = 0;

async function fetchOverview(): Promise<void> {
  overviewData.value = await getProfileOverviewApi();
}

async function fetchProfileProblems(throwOnError = false): Promise<void> {
  const seq = ++problemsReqSeq;
  try {
    const res = await listProfileProblemsApi({
      scope: problemScope.value,
      language: problemLangFilter.value || undefined,
      keyword: problemKeyword.value.trim() || undefined,
    });
    if (seq !== problemsReqSeq) return;
    problemsData.value = res;
  } catch (err: unknown) {
    if (seq !== problemsReqSeq) return;
    if (throwOnError) throw err;
    ElMessage.error(getApiErrorMessage(err, "加载题目记录失败，请稍后重试"));
  }
}

async function fetchProfileSubmissions(throwOnError = false): Promise<void> {
  const seq = ++submissionsReqSeq;
  try {
    const res = await listProfileSubmissionsApi({
      keyword: subKeyword.value.trim() || undefined,
      status: subStatusFilter.value || undefined,
      language: subLangFilter.value || undefined,
      page: subPage.value,
      page_size: SUB_PAGE_SIZE,
    });
    if (seq !== submissionsReqSeq) return;
    submissionsData.value = res;
  } catch (err: unknown) {
    if (seq !== submissionsReqSeq) return;
    if (throwOnError) throw err;
    ElMessage.error(getApiErrorMessage(err, "加载提交记录失败，请稍后重试"));
  }
}

async function loadProfileData(): Promise<void> {
  loading.value = true;
  errorMsg.value = "";
  try {
    await Promise.all([
      fetchOverview(),
      fetchProfileProblems(true),
      fetchProfileSubmissions(true),
    ]);
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载个人中心数据失败，请检查网络连接后重试");
  } finally {
    loading.value = false;
  }
}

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

const filteredProblems = computed<ProfileProblemItemDTO[]>(
  () => problemsData.value?.items ?? []
);
const pagedSubmissions = computed<ProfileSubmissionItemDTO[]>(
  () => submissionsData.value?.items ?? []
);

function reloadSubmissionsFromFirstPage(): void {
  if (subPage.value !== 1) {
    // 变更 subPage 会自动触发 watch(subPage)，避免发出重复双请求
    subPage.value = 1;
    return;
  }
  void fetchProfileSubmissions();
}

watch([problemScope, problemLangFilter], () => void fetchProfileProblems());
useDebouncedWatch(problemKeyword, () => void fetchProfileProblems());

watch([subStatusFilter, subLangFilter], () => reloadSubmissionsFromFirstPage());
useDebouncedWatch(subKeyword, () => reloadSubmissionsFromFirstPage());
watch(subPage, () => void fetchProfileSubmissions());

function resetProblemFilters(): void {
  const alreadyDefault =
    problemScope.value === "submitted" &&
    problemKeyword.value === "" &&
    problemLangFilter.value === "";
  problemScope.value = "submitted";
  problemKeyword.value = "";
  problemLangFilter.value = "";
  if (alreadyDefault) {
    void fetchProfileProblems();
  }
}

function resetSubmissionFilters(): void {
  const alreadyDefault =
    subKeyword.value === "" &&
    subStatusFilter.value === "" &&
    subLangFilter.value === "" &&
    subPage.value === 1;
  subKeyword.value = "";
  subStatusFilter.value = "";
  subLangFilter.value = "";
  subPage.value = 1;
  if (alreadyDefault) {
    void fetchProfileSubmissions();
  }
}

function goWorkbench(assignmentId: string, submissionId?: string): void {
  const query: Record<string, string> = { from: "profile" };
  if (submissionId) {
    query.submission_id = submissionId;
  }
  void router.push({
    path: `/workbench/${encodeURIComponent(assignmentId)}`,
    query,
  });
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

onMounted(() => {
  void loadProfileData();
});
</script>

<template>
  <div class="profile-page">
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
          <span v-if="authStore.user" class="user-pill">{{ authStore.user.display_name }}</span>
          <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="handleLogout">
            退出
          </button>
        </div>
      </div>
    </header>

    <main v-loading="loading" class="prof-main">
      <ErrorBanner :message="errorMsg" retry-text="重试" @retry="loadProfileData" />

      <ProfileOverviewTab
        v-if="activeTab === 'info'"
        :overview="overviewData"
        :user="authStore.user"
        :primary-class-summary-text="primaryClassSummaryText"
        @go-workbench="goWorkbench"
        @view-all-submissions="switchMainTab('submissions')"
      />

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

        <div class="ec-table-card">
          <div class="table-wrap">
            <table class="ec-table prof-tbl">
              <thead>
                <tr>
                  <th style="width: 130px">班级号</th>
                  <th style="width: 120px">班级类型</th>
                  <th>班级名称</th>
                  <th style="width: 140px">创建者</th>
                  <th style="width: 130px">套题进度</th>
                  <th style="width: 150px">最后更新于</th>
                  <th style="width: 120px; text-align: right">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="cls in myClasses" :key="cls.class_no">
                  <td class="ec-mono"><strong>{{ cls.class_no }}</strong></td>
                  <td><span class="ec-badge b-blue">{{ cls.class_type }}</span></td>
                  <td>
                    <button type="button" class="table-link" @click="goHall">
                      {{ cls.class_name }}
                    </button>
                  </td>
                  <td>{{ cls.creator }}</td>
                  <td class="ec-mono">
                    <strong class="teal-num">{{ cls.passed_count }}</strong> /
                    {{ cls.assignment_count }} 套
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

      <ProfileProblemsTab
        v-else-if="activeTab === 'problems'"
        v-model:scope="problemScope"
        v-model:language-filter="problemLangFilter"
        v-model:keyword="problemKeyword"
        :items="filteredProblems"
        :submitted-count="overviewData?.stats.submitted_assignment_count ?? 0"
        :passed-count="overviewData?.stats.passed_assignment_count ?? 0"
        :unpassed-count="overviewData?.stats.unpassed_assignment_count ?? 0"
        :total-public-count="overviewData?.stats.total_public_assignments ?? 0"
        @reset="resetProblemFilters"
        @go-workbench="goWorkbench"
        @view-submissions="viewProblemSubmissions"
      />

      <ProfileSubmissionsTab
        v-else
        v-model:page="subPage"
        v-model:keyword="subKeyword"
        v-model:status-filter="subStatusFilter"
        v-model:language-filter="subLangFilter"
        :items="pagedSubmissions"
        :total="submissionsData?.total ?? 0"
        :page-size="SUB_PAGE_SIZE"
        @reset="resetSubmissionFilters"
        @refresh="loadProfileData"
        @go-workbench="goWorkbench"
      />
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

.prof-topbar {
  min-height: 56px;
  background: var(--topbar-bg);
  backdrop-filter: saturate(180%) blur(12px);
  border-bottom: 1.5px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 30;
}

.prof-topbar-inner {
  max-width: 1180px;
  min-height: 56px;
  margin: 0 auto;
  padding: 6px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.tb-left {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
  flex-shrink: 1;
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
  white-space: nowrap;
  flex-shrink: 0;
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
  flex-wrap: nowrap;
  overflow-x: auto;
  scrollbar-width: none;
}

.main-nav::-webkit-scrollbar {
  display: none;
}

.nav-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 34px;
  padding: 0 11px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--text-2);
  font-size: 13.2px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 0;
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
  flex-shrink: 0;
  white-space: nowrap;
}

.user-pill {
  font-size: 12.6px;
  font-weight: 600;
  color: var(--text);
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--subtle);
  white-space: nowrap;
  flex-shrink: 0;
}

.prof-main {
  width: 100%;
  max-width: 1180px;
  margin: 0 auto;
  padding: 26px 24px 56px;
  flex: 1;
}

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

.table-wrap {
  width: 100%;
  overflow-x: auto;
}

.prof-tbl {
  --ec-tbl-fs: 13.2px;
  --ec-th-py: 12px;
  --ec-th-px: 15px;
  --ec-td-py: 12px;
  --ec-td-px: 15px;
}

.prof-tbl th,
.prof-tbl td {
  white-space: nowrap;
}

.teal-num {
  color: var(--primary);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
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

@media (max-width: 1080px) {
  .prof-topbar-inner {
    padding: 6px 14px;
    gap: 8px;
  }

  .tb-left {
    gap: 8px;
  }

  .nav-item {
    padding: 0 8px;
    font-size: 12.5px;
  }

  .tb-right :deep(.ec-btn-sm) {
    padding: 0 8px;
    font-size: 12px;
  }
}

@media (max-width: 880px) {
  .prof-topbar-inner {
    flex-wrap: wrap;
    padding: 8px 14px;
  }

  .tb-left {
    width: 100%;
    justify-content: space-between;
  }

  .tb-right {
    width: 100%;
    justify-content: flex-end;
    padding-top: 4px;
    border-top: 1px solid var(--border-subtle);
  }
}
</style>
