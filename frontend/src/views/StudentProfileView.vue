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
import { formatLanguageLabel, formatShortDateTime } from "@/utils/format";
import AppTopbarShell, { type StudentNavKey } from "@/components/common/AppTopbarShell.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import ProfileOverviewTab from "@/components/profile/ProfileOverviewTab.vue";
import ProfileProblemsTab from "@/components/profile/ProfileProblemsTab.vue";
import ProfileSubmissionsTab from "@/components/profile/ProfileSubmissionsTab.vue";

type ProfileMainTab = "info" | "class" | "problems" | "submissions" | "settings";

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
  if (raw === "class" || raw === "problems" || raw === "submissions" || raw === "settings") {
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

const userInitial = computed<string>(() => {
  const name =
    overviewData.value?.user.display_name?.trim() || authStore.user?.display_name?.trim() || "U";
  return name.slice(0, 1).toUpperCase();
});

const gradeBadgeText = computed<string>(() => {
  const no = authStore.user?.student_no || authStore.user?.username || "";
  const m = no.match(/^(20\d{2})/);
  return m ? `${m[1]} 级` : "课程学生";
});

const savedPrefLang = ref<string>(
  (typeof window !== "undefined" &&
    window.localStorage.getItem("educode_profile_pref_lang")) ||
    "auto"
);

const dominantLangText = computed<string>(() => {
  const saved = savedPrefLang.value;
  if (saved && saved !== "auto") {
    return formatLanguageLabel(saved as AssignmentLanguage);
  }
  const backendLang = overviewData.value?.stats.dominant_language;
  return backendLang ? formatLanguageLabel(backendLang) : "Python 3";
});

const filteredProblems = computed<ProfileProblemItemDTO[]>(
  () => problemsData.value?.items ?? []
);
const pagedSubmissions = computed<ProfileSubmissionItemDTO[]>(
  () => submissionsData.value?.items ?? []
);

function reloadSubmissionsFromFirstPage(): void {
  if (subPage.value !== 1) {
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

function handleTopNav(nav: StudentNavKey): void {
  if (nav === "assignments") {
    void router.push("/hall");
  } else if (nav === "problems") {
    void router.push("/problems");
  } else if (nav === "profile") {
    switchMainTab("info");
  }
}

onMounted(() => {
  void loadProfileData();
});
</script>

<template>
  <div class="profile-page">
    <!-- 与大厅、套题、公开题库 100% 统一的学生端顶栏 -->
    <AppTopbarShell
      active-nav="profile"
      brand-clickable
      :display-name="authStore.user?.display_name"
      :identity-no="authStore.user?.student_no || authStore.user?.username"
      @brand-click="handleTopNav('assignments')"
      @navigate="handleTopNav"
      @profile-click="switchMainTab('info')"
      @logout="handleLogout"
    />

    <main v-loading="loading" class="prof-main">
      <ErrorBanner :message="errorMsg" retry-text="重试" @retry="loadProfileData" />

      <!-- 紧凑身份横卡（取代原 144px 空装饰渐变图） -->
      <section class="prof-header-card">
        <div class="prof-id">
          <div class="prof-avatar" aria-hidden="true">{{ userInitial }}</div>
          <div class="prof-id-meta">
            <div class="prof-name-row">
              <h1>{{ authStore.user?.display_name || "未命名用户" }}</h1>
              <span class="ec-badge b-green">{{ gradeBadgeText }}</span>
              <span class="ec-badge b-blue ec-mono">{{ dominantLangText }}</span>
            </div>
            <div class="prof-sub">
              学号 <span class="ec-mono">{{ authStore.user?.student_no || authStore.user?.username || "—" }}</span>
              <span class="sub-dot">·</span>
              <span>{{ primaryClassSummaryText }}</span>
            </div>
          </div>
        </div>

        <div class="prof-stats-row">
          <div class="ps-item">
            <strong class="ec-mono">
              {{ overviewData?.stats.passed_assignment_count ?? 0 }} / {{ overviewData?.stats.total_public_assignments ?? 0 }}
            </strong>
            <span>公开题通过</span>
          </div>
          <div class="ps-item">
            <strong class="ec-mono">
              {{ overviewData?.stats.avg_final_score != null ? overviewData.stats.avg_final_score : "—" }}
            </strong>
            <span>终审均分</span>
          </div>
          <div class="ps-item">
            <strong class="ec-mono">{{ overviewData?.stats.total_submission_count ?? 0 }}</strong>
            <span>累计提交</span>
          </div>
        </div>
      </section>

      <!-- 页内平级 5 Tab（取消二级嵌套「最近提交」） -->
      <div class="prof-tabs" role="tablist">
        <button
          type="button"
          class="prof-tab"
          :class="{ active: activeTab === 'info' }"
          @click="switchMainTab('info')"
        >
          学习概览
        </button>
        <button
          type="button"
          class="prof-tab"
          :class="{ active: activeTab === 'class' }"
          @click="switchMainTab('class')"
        >
          我的班级 ({{ myClasses.length }})
        </button>
        <button
          type="button"
          class="prof-tab"
          :class="{ active: activeTab === 'problems' }"
          @click="switchMainTab('problems')"
        >
          我的题目
        </button>
        <button
          type="button"
          class="prof-tab"
          :class="{ active: activeTab === 'submissions' }"
          @click="switchMainTab('submissions')"
        >
          提交记录 ({{ submissionsData?.total ?? overviewData?.stats.total_submission_count ?? 0 }})
        </button>
        <button
          type="button"
          class="prof-tab"
          :class="{ active: activeTab === 'settings' }"
          @click="switchMainTab('settings')"
        >
          账号设置
        </button>
      </div>

      <ProfileOverviewTab
        v-if="activeTab === 'info' || activeTab === 'settings'"
        :mode="activeTab === 'settings' ? 'settings' : 'overview'"
        :overview="overviewData"
        @preference-changed="(lang) => (savedPrefLang = lang)"
        :user="authStore.user"
        :primary-class-summary-text="primaryClassSummaryText"
        @go-workbench="goWorkbench"
        @view-all-submissions="switchMainTab('submissions')"
      />

      <section v-else-if="activeTab === 'class'" class="tab-section">
        <div class="ec-table-card">
          <div class="table-wrap">
            <table class="ec-table prof-tbl">
              <thead>
                <tr>
                  <th style="width: 130px">班级号</th>
                  <th>班级名称</th>
                  <th style="width: 130px">任课教师</th>
                  <th style="width: 120px">套题进度</th>
                  <th style="width: 145px">最后更新于</th>
                  <th style="width: 128px; text-align: right">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="myClasses.length === 0">
                  <td colspan="6" class="ec-empty-td">暂未加入任何课程教学班级</td>
                </tr>
                <tr v-for="cls in myClasses" :key="cls.class_no">
                  <td class="ec-mono"><strong>{{ cls.class_no }}</strong></td>
                  <td>
                    <button type="button" class="table-link" @click="router.push('/hall')">
                      {{ cls.class_name }}
                    </button>
                    <span class="ec-badge b-blue cls-type-badge">{{ cls.class_type }}</span>
                  </td>
                  <td>{{ cls.creator }}</td>
                  <td class="ec-mono">
                    <strong class="teal-num">{{ cls.passed_count }}</strong> /
                    {{ cls.assignment_count }} 套
                  </td>
                  <td class="muted-cell ec-mono">{{ cls.updated_at_text }}</td>
                  <td style="text-align: right">
                    <button
                      type="button"
                      class="ec-btn ec-btn-sm ec-btn-primary"
                      @click="router.push('/hall')"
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

.prof-main {
  width: 100%;
  max-width: 1180px;
  margin: 0 auto;
  padding: 22px 24px 56px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  flex: 1;
}

.prof-header-card {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 18px 22px;
  box-shadow: var(--shadow-card);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}

.prof-id {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.prof-avatar {
  width: 52px;
  height: 52px;
  border-radius: 14px;
  background: linear-gradient(135deg, #6c618a 0%, #8e82ad 100%);
  color: #ffffff;
  font-size: 20px;
  font-weight: 700;
  display: grid;
  place-items: center;
  flex-shrink: 0;
}

.prof-id-meta {
  min-width: 0;
}

.prof-name-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.prof-name-row h1 {
  margin: 0;
  font-size: 19px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.02em;
}

.prof-sub {
  margin-top: 4px;
  font-size: 12.6px;
  color: var(--muted);
}

.sub-dot {
  margin: 0 6px;
}

.prof-stats-row {
  display: flex;
  align-items: center;
  gap: 22px;
}

.ps-item {
  text-align: right;
}

.ps-item strong {
  display: block;
  font-size: 19px;
  font-weight: 800;
  color: var(--primary-hover);
  line-height: 1.15;
}

.ps-item span {
  font-size: 11.8px;
  color: var(--muted);
}

.prof-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  border-bottom: 1.5px solid var(--border);
  overflow-x: auto;
  scrollbar-width: none;
}

.prof-tabs::-webkit-scrollbar {
  display: none;
}

.prof-tab {
  border: none;
  background: transparent;
  padding: 9px 14px;
  font-size: 13.4px;
  font-weight: 500;
  color: var(--muted);
  border-bottom: 2.5px solid transparent;
  margin-bottom: -1.5px;
  cursor: pointer;
  white-space: nowrap;
  transition: color 0.14s ease;
}

.prof-tab:hover {
  color: var(--text);
}

.prof-tab.active {
  color: var(--primary-hover);
  border-bottom-color: var(--primary);
  font-weight: 700;
}

.tab-section {
  display: flex;
  flex-direction: column;
  gap: 14px;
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

.cls-type-badge {
  margin-left: 8px;
  font-size: 11px;
  padding: 1px 7px;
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
</style>
