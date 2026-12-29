<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import type { SetClassBriefDTO, StudentSetListItemResponse } from "@/types/api";
import { listStudentSetsApi } from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import { useLogout } from "@/composables/useLogout";
import { getApiErrorMessage } from "@/utils/browser";
import AppTopbarShell, { type StudentNavKey } from "@/components/common/AppTopbarShell.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";
import mascotPassImg from "@/assets/mascot/mascot-pass.png";
import {
  formatShortDateTime,
  getDeadlineCountdown,
  getSetStatusBadge,
} from "@/utils/format";

type HallFilterKey = "all" | "todo" | "pending" | "passed";

const router = useRouter();
const authStore = useAuthStore();
const { handleLogout } = useLogout();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const sets = ref<StudentSetListItemResponse[]>([]);
const activeFilter = ref<HallFilterKey>("all");
const selectedClassId = ref<string>("");
const searchKeyword = ref<string>("");

const myClasses = computed<SetClassBriefDTO[]>(() => {
  const map = new Map<string, SetClassBriefDTO>();
  for (const s of sets.value) {
    for (const c of s.classes) {
      if (!map.has(c.id)) map.set(c.id, c);
    }
  }
  return Array.from(map.values()).sort((a, b) => a.name.localeCompare(b.name));
});

const passedCount = computed<number>(
  () => sets.value.filter((s) => s.status === "correct").length
);

const todoCount = computed<number>(
  () => sets.value.filter((s) => s.status === "in_progress" || s.status === "returned").length
);

const pendingCount = computed<number>(
  () => sets.value.filter((s) => s.status === "pending_teacher").length
);

const completionPercentage = computed<number>(() => {
  const total = sets.value.length;
  if (total === 0) return 0;
  return Math.round((passedCount.value / total) * 100);
});

const filterTabs = computed(() => [
  { key: "all" as const, label: `全部套题 (${sets.value.length})` },
  { key: "todo" as const, label: `待完成 / 需修改 (${todoCount.value})` },
  { key: "pending" as const, label: `待老师终审 (${pendingCount.value})` },
  { key: "passed" as const, label: `已通过 (${passedCount.value})` },
]);

const filteredSets = computed<StudentSetListItemResponse[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase();
  return sets.value.filter((item) => {
    if (
      activeFilter.value === "todo" &&
      item.status !== "in_progress" &&
      item.status !== "returned"
    ) {
      return false;
    }
    if (activeFilter.value === "pending" && item.status !== "pending_teacher") {
      return false;
    }
    if (activeFilter.value === "passed" && item.status !== "correct") {
      return false;
    }
    if (selectedClassId.value && !item.classes.some((c) => c.id === selectedClassId.value)) {
      return false;
    }
    if (kw) {
      const hitTitle = item.title.toLowerCase().includes(kw);
      const hitCls = item.classes.some(
        (c) => c.name.toLowerCase().includes(kw) || c.class_code.toLowerCase().includes(kw)
      );
      if (!hitTitle && !hitCls) return false;
    }
    return true;
  });
});

async function fetchSets(): Promise<void> {
  loading.value = true;
  errorMsg.value = "";
  try {
    sets.value = await listStudentSetsApi();
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载班级作业套题失败，请检查网络连接");
  } finally {
    loading.value = false;
  }
}

function openSetDetail(setId: string): void {
  void router.push(`/sets/${encodeURIComponent(setId)}`);
}

function handleTopNav(nav: StudentNavKey): void {
  if (nav === "problems") {
    void router.push("/problems");
  } else if (nav === "profile") {
    void router.push({ path: "/profile", query: { tab: "info" } });
  }
}

onMounted(() => {
  void fetchSets();
});
</script>

<template>
  <div class="hall-page">
    <AppTopbarShell
      active-nav="assignments"
      course-tag="班级课程作业"
      :display-name="authStore.user?.display_name"
      :identity-no="authStore.user?.student_no || authStore.user?.username"
      @navigate="handleTopNav"
      @profile-click="handleTopNav('profile')"
      @logout="handleLogout"
    >
      <template #right-actions>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchSets">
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
            <h1>我的班级作业套题</h1>
            <p class="hall-subtitle">
              仅展示你所在班级收到的专属作业套题；套题内全部题目达到 AI 评分要求后，按百分比加权总分整组提交教师终审
            </p>
          </div>
        </div>

        <div class="progress-pill">
          <div class="prog-meta">
            <span class="prog-label">套题通过进度</span>
            <strong class="prog-num">{{ passedCount }} / {{ sets.length }}</strong>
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

        <div class="right-filters">
          <select v-if="myClasses.length > 1" v-model="selectedClassId" class="cls-select">
            <option value="">全部我的班级 ({{ myClasses.length }})</option>
            <option v-for="c in myClasses" :key="c.id" :value="c.id">
              {{ c.name }} ({{ c.class_code }})
            </option>
          </select>

          <div class="ec-search-wrap">
            <AppIcon name="search" :size="14" class="ec-search-ico" />
            <input
              v-model="searchKeyword"
              class="ec-search-inp"
              type="text"
              placeholder="搜索套题或班级名称..."
            />
          </div>
        </div>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchSets" />

      <div v-loading="loading" class="set-grid">
        <div v-if="!loading && filteredSets.length === 0" class="empty-state-card">
          <p class="empty-title">
            {{
              sets.length === 0
                ? "当前所在班级暂无已发布的作业套题"
                : "暂无符合当前筛选条件的作业套题"
            }}
          </p>
          <p class="empty-sub">
            {{
              sets.length === 0
                ? "请联系任课教师将你的学号加入对应班级并发布套题，或先前往「公开题库」进行自由刷题练习。"
                : "请切换筛选标签或清空搜索关键词后重试。"
            }}
          </p>
          <button
            v-if="sets.length === 0"
            type="button"
            class="ec-btn ec-btn-primary ec-btn-sm"
            @click="router.push('/problems')"
          >
            前往公开题库练习 →
          </button>
        </div>

        <article
          v-for="item in filteredSets"
          :key="item.id"
          class="set-card"
          @click="openSetDetail(item.id)"
        >
          <div class="sc-top">
            <div class="sc-badges">
              <span
                v-for="c in item.classes"
                :key="c.id"
                class="ec-badge b-blue"
              >
                {{ c.name }}
              </span>
              <span class="ec-badge" :class="getSetStatusBadge(item.status).badgeClass">
                <AppIcon :name="getSetStatusBadge(item.status).icon" :size="11" />
                {{ getSetStatusBadge(item.status).label }}
              </span>
            </div>

            <span
              class="dl-chip"
              :class="{ urgent: item.deadline ? getDeadlineCountdown(item.deadline).urgent : false }"
            >
              {{
                item.deadline
                  ? `${formatShortDateTime(item.deadline)} (${getDeadlineCountdown(item.deadline).text})`
                  : "长期有效"
              }}
            </span>
          </div>

          <h2 class="sc-title">{{ item.title }}</h2>
          <p class="sc-desc">
            {{ item.description_md || "完成全部题目并达到 AI 初审要求后，即可按权重总分整组提交教师终审。" }}
          </p>

          <div class="sc-metrics">
            <div class="metric-item">
              <span class="m-lbl">AI 达标进度</span>
              <strong class="m-val ec-mono">
                {{ item.ai_passed_count }} / {{ item.item_count }} 题
              </strong>
            </div>

            <div class="metric-item">
              <span class="m-lbl">
                {{ item.final_weighted_score != null ? "最终加权总分" : "当前 AI 加权总分" }}
              </span>
              <strong
                class="m-val ec-mono"
                :class="item.final_weighted_score != null ? 'green' : 'blue'"
              >
                {{
                  item.final_weighted_score != null
                    ? item.final_weighted_score.toFixed(1)
                    : item.current_ai_weighted_score.toFixed(1)
                }}
                <small>/ 100</small>
              </strong>
            </div>

            <div class="metric-item">
              <span class="m-lbl">任课教师</span>
              <strong class="m-val">{{ item.teacher_display_name }}</strong>
            </div>
          </div>

          <div class="sc-prog-wrap">
            <div class="sc-prog-bar">
              <div
                class="sc-prog-fill"
                :class="{ ready: item.ai_passed_count === item.item_count && item.item_count > 0 }"
                :style="{
                  width: `${
                    item.item_count > 0
                      ? Math.round((item.ai_passed_count / item.item_count) * 100)
                      : 0
                  }%`,
                }"
              ></div>
            </div>
          </div>

          <div class="sc-foot">
            <span v-if="item.can_submit" class="ready-tip">
              <AppIcon name="check" :size="12" />
              全部题目已达标，可进入提交整组作业！
            </span>
            <span v-else-if="item.status === 'pending_teacher'" class="muted-tip">
              已整组提交，等待任课教师人工终审
            </span>
            <span v-else-if="item.status === 'correct'" class="ready-tip">
              已通过教师终审并锁定最终加权成绩
            </span>
            <span v-else-if="item.status === 'returned'" class="warn-tip">
              教师已打回修改，请进入查看意见并重交
            </span>
            <span v-else class="muted-tip">
              还差 {{ Math.max(0, item.item_count - item.ai_passed_count) }} 题达到 AI 评分要求
            </span>

            <button
              type="button"
              class="ec-btn ec-btn-sm"
              :class="item.can_submit ? 'ec-btn-green' : 'ec-btn-primary'"
              @click.stop="openSetDetail(item.id)"
            >
              {{
                item.can_submit
                  ? "去提交整组"
                  : item.status === "in_progress" &&
                      item.ai_passed_count === 0 &&
                      item.current_ai_weighted_score === 0
                    ? "开始作答"
                    : getSetStatusBadge(item.status).actionText
              }} →
            </button>
          </div>
        </article>
      </div>
    </main>
  </div>
</template>

<style scoped>
.hall-page {
  min-height: 100vh;
  background: var(--bg);
}

.hall-main {
  max-width: 1180px;
  margin: 0 auto;
  padding: 24px 22px 48px;
}

.hall-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  margin-bottom: 18px;
  flex-wrap: wrap;
}

.hall-header-l {
  display: flex;
  align-items: center;
  gap: 14px;
}

.hall-mascot-badge {
  width: 50px;
  height: 50px;
  border-radius: 14px;
  background: var(--surface);
  border: 1px solid var(--border);
  display: grid;
  place-items: center;
  overflow: hidden;
  flex-shrink: 0;
}

.hall-mascot-img {
  width: 44px;
  height: 44px;
  object-fit: contain;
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
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 10px 14px;
  min-width: 220px;
}

.prog-meta {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  font-size: 12.4px;
  margin-bottom: 6px;
}

.prog-label {
  color: var(--muted);
}

.prog-num {
  color: var(--text);
}

.prog-pct {
  color: var(--primary);
  font-weight: 700;
}

.prog-bar {
  height: 6px;
  background: var(--subtle);
  border-radius: 999px;
  overflow: hidden;
}

.prog-fill {
  height: 100%;
  background: var(--primary);
  border-radius: 999px;
  transition: width 0.25s ease;
}

.right-filters {
  display: flex;
  align-items: center;
  gap: 8px;
}

.cls-select {
  height: 34px;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0 10px;
  background: var(--surface);
  color: var(--text);
  font-size: 12.8px;
}

.set-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(480px, 1fr));
  gap: 14px;
}

.empty-state-card {
  grid-column: 1 / -1;
  background: var(--surface);
  border: 1px dashed var(--border-strong);
  border-radius: 12px;
  padding: 46px 24px;
  text-align: center;
}

.empty-title {
  margin: 0 0 6px;
  font-size: 15.5px;
  font-weight: 600;
  color: var(--text);
}

.empty-sub {
  margin: 0 0 16px;
  font-size: 13px;
  color: var(--muted);
}

.set-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px 18px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease;
}

.set-card:hover {
  border-color: var(--primary);
  box-shadow: var(--shadow-sm);
  transform: translateY(-1px);
}

.sc-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.sc-badges {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.dl-chip {
  font-size: 11.8px;
  color: var(--muted);
}

.dl-chip.urgent {
  color: #dc2626;
  font-weight: 600;
}

.sc-title {
  margin: 0;
  font-size: 16.5px;
  font-weight: 700;
  color: var(--text);
}

.sc-desc {
  margin: 0;
  font-size: 12.6px;
  color: var(--muted);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.sc-metrics {
  margin-top: auto;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
  padding: 10px 12px;
  border-radius: 9px;
  background: var(--subtle-2);
  border: 1px solid var(--border-subtle);
}

.metric-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.m-lbl {
  font-size: 11.5px;
  color: var(--muted);
}

.m-val {
  font-size: 14.5px;
  color: var(--text);
}

.m-val small {
  font-size: 11px;
  font-weight: 400;
  color: var(--muted);
}

.m-val.blue {
  color: var(--primary);
}

.m-val.green {
  color: #16a34a;
}

.sc-prog-bar {
  height: 5px;
  background: var(--subtle);
  border-radius: 999px;
  overflow: hidden;
}

.sc-prog-fill {
  height: 100%;
  background: var(--primary);
  border-radius: 999px;
  transition: width 0.25s ease;
}

.sc-prog-fill.ready {
  background: #16a34a;
}

.sc-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 4px;
}

.ready-tip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.2px;
  color: #15803d;
  font-weight: 600;
}

.warn-tip {
  font-size: 12.2px;
  color: #b45309;
  font-weight: 600;
}

.muted-tip {
  font-size: 12.2px;
  color: var(--muted);
}

@media (max-width: 640px) {
  .set-grid {
    grid-template-columns: 1fr;
  }
}
</style>
