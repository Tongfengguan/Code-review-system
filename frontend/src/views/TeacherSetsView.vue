<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type { ClassListItemResponse, TeacherSetListItemResponse } from "@/types/api";
import {
  deleteTeacherSetApi,
  listTeacherClassesApi,
  listTeacherSetsApi,
} from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { formatPercent, formatShortDateTime, getDeadlineCountdown } from "@/utils/format";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import SetComposeDrawer from "@/components/teacher/SetComposeDrawer.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";

type SetFilterKey = "all" | "published" | "draft" | "has_pending";

const router = useRouter();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const sets = ref<TeacherSetListItemResponse[]>([]);
const classes = ref<ClassListItemResponse[]>([]);
const activeFilter = ref<SetFilterKey>("all");
const selectedClassFilter = ref<string>("");
const searchKeyword = ref<string>("");

const composeDrawerOpen = ref<boolean>(false);
const editingSetId = ref<string | null>(null);

const publishedCount = computed<number>(() => sets.value.filter((s) => s.is_published).length);
const draftCount = computed<number>(() => sets.value.filter((s) => !s.is_published).length);
const pendingSetsCount = computed<number>(
  () => sets.value.filter((s) => s.pending_teacher_count > 0).length
);

const filterTabs = computed(() => [
  { key: "all" as const, label: `全部套题 (${sets.value.length})` },
  { key: "published" as const, label: `已发布 (${publishedCount.value})` },
  { key: "draft" as const, label: `草稿 (${draftCount.value})` },
  { key: "has_pending" as const, label: `有待终审 (${pendingSetsCount.value})` },
]);

const filteredSets = computed<TeacherSetListItemResponse[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase();
  return sets.value.filter((s) => {
    if (activeFilter.value === "published" && !s.is_published) return false;
    if (activeFilter.value === "draft" && s.is_published) return false;
    if (activeFilter.value === "has_pending" && s.pending_teacher_count <= 0) return false;
    if (
      selectedClassFilter.value &&
      !s.classes.some((c) => c.id === selectedClassFilter.value)
    ) {
      return false;
    }
    if (kw) {
      const hitTitle = s.title.toLowerCase().includes(kw);
      const hitClass = s.classes.some(
        (c) => c.name.toLowerCase().includes(kw) || c.class_code.toLowerCase().includes(kw)
      );
      if (!hitTitle && !hitClass) return false;
    }
    return true;
  });
});

async function fetchData(): Promise<void> {
  loading.value = true;
  errorMsg.value = "";
  try {
    const [setList, clsList] = await Promise.all([
      listTeacherSetsApi(),
      listTeacherClassesApi(),
    ]);
    sets.value = setList;
    classes.value = clsList;
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载作业套题列表失败");
  } finally {
    loading.value = false;
  }
}

function openCreateSet(): void {
  editingSetId.value = null;
  composeDrawerOpen.value = true;
}

function openEditSet(setId: string): void {
  editingSetId.value = setId;
  composeDrawerOpen.value = true;
}

function goSetStats(setId: string): void {
  void router.push(`/teacher/sets/${encodeURIComponent(setId)}/stats`);
}

function goSetReviewQueue(setId: string): void {
  void router.push({
    path: "/teacher/queue",
    query: { mode: "sets", set_id: setId },
  });
}

async function handleDeleteSet(item: TeacherSetListItemResponse): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除作业套题「${item.title}」吗？该套题下的学生提交记录将同步清除，但私有题库中的原题不会被删除。`,
      "删除套题确认",
      { confirmButtonText: "确认删除", cancelButtonText: "取消", type: "warning" }
    );
    await deleteTeacherSetApi(item.id);
    ElMessage.success("套题已删除");
    await fetchData();
  } catch (err: unknown) {
    if (err !== "cancel") {
      ElMessage.error(getApiErrorMessage(err, "删除套题失败"));
    }
  }
}

onMounted(() => {
  void fetchData();
});
</script>

<template>
  <div class="sets-page">
    <TeacherTopbar active-tab="sets">
      <template #actions>
        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          :disabled="loading"
          @click="fetchData"
        >
          刷新
        </button>
      </template>
    </TeacherTopbar>

    <main class="page-wrap">
      <div class="page-top">
        <div>
          <h1>作业组卷与班级发布</h1>
          <p class="page-subtitle">
            从私有题库拉取题目组成套题并配置每题百分比权重（合计 100%），支持勾选多班发布；学生全题达标后整组提交进核验台
          </p>
        </div>

        <button type="button" class="ec-btn ec-btn-primary" @click="openCreateSet">
          + 新建作业组卷
        </button>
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
          <select v-model="selectedClassFilter" class="cls-select">
            <option value="">全部班级</option>
            <option v-for="c in classes" :key="c.id" :value="c.id">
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

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchData" />

      <div v-loading="loading" class="ec-table-card">
        <table class="ec-table">
          <thead>
            <tr>
              <th>作业套题名称</th>
              <th style="width: 150px">发布班级</th>
              <th style="width: 245px">单题通过率极值（最高 / 最低）</th>
              <th style="width: 60px">题数</th>
              <th style="width: 72px">状态</th>
              <th style="width: 78px">待终审</th>
              <th style="width: 110px">通过/提交/总人</th>
              <th style="width: 112px">截止时间</th>
              <th style="width: 214px; text-align: right">操作</th>
            </tr>
          </thead>

          <tbody>
            <tr v-if="!loading && filteredSets.length === 0">
              <td colspan="9" class="ec-empty-td">
                暂无匹配的作业套题，点击右上角「+ 新建作业组卷」从私有题库拉题组卷
              </td>
            </tr>

            <tr v-for="item in filteredSets" :key="item.id">
              <td>
                <div class="set-title" @click="goSetStats(item.id)">{{ item.title }}</div>
                <div v-if="item.description_md" class="set-sub">{{ item.description_md }}</div>
              </td>
              <td>
                <div class="cls-tags">
                  <span v-if="item.classes.length === 0" class="muted">未指定班级</span>
                  <span
                    v-for="c in item.classes"
                    :key="c.id"
                    class="ec-badge b-blue"
                  >
                    {{ c.name }}
                  </span>
                </div>
              </td>
              <td>
                <div v-if="item.highest_pass_rate_item || item.lowest_pass_rate_item" class="rate-extremes">
                  <div
                    v-if="item.highest_pass_rate_item"
                    class="re-line re-high"
                    :title="`最高通过率：${item.highest_pass_rate_item.title} (${item.highest_pass_rate_item.passed_count}/${item.highest_pass_rate_item.total_students})`"
                  >
                    <span class="re-tag">最高</span>
                    <span class="re-name">{{ item.highest_pass_rate_item.title }}</span>
                    <strong class="re-pct ec-mono">
                      {{ formatPercent(item.highest_pass_rate_item.pass_rate, 0) }}
                    </strong>
                  </div>
                  <div
                    v-if="item.lowest_pass_rate_item"
                    class="re-line re-low"
                    :title="`最低通过率：${item.lowest_pass_rate_item.title} (${item.lowest_pass_rate_item.passed_count}/${item.lowest_pass_rate_item.total_students})`"
                  >
                    <span class="re-tag">最低</span>
                    <span class="re-name">{{ item.lowest_pass_rate_item.title }}</span>
                    <strong class="re-pct ec-mono">
                      {{ formatPercent(item.lowest_pass_rate_item.pass_rate, 0) }}
                    </strong>
                  </div>
                </div>
                <span v-else class="muted">—</span>
              </td>
              <td class="ec-mono">{{ item.item_count }} 题</td>
              <td>
                <span class="ec-badge" :class="item.is_published ? 'b-green' : 'b-gray'">
                  {{ item.is_published ? "已发布" : "草稿" }}
                </span>
              </td>
              <td>
                <span
                  class="ec-badge"
                  :class="item.pending_teacher_count > 0 ? 'b-blue' : 'b-gray'"
                >
                  {{ item.pending_teacher_count }} 份
                </span>
              </td>
              <td class="ec-mono">
                {{ item.correct_count }} / {{ item.submitted_count }} / {{ item.total_students }}
              </td>
              <td>
                <div class="dl-col">
                  <span>{{ item.deadline ? formatShortDateTime(item.deadline) : "长期有效" }}</span>
                  <span
                    v-if="item.deadline"
                    class="dl-sub"
                    :class="{ urgent: getDeadlineCountdown(item.deadline).urgent }"
                  >
                    {{ getDeadlineCountdown(item.deadline).text }}
                  </span>
                </div>
              </td>
              <td style="text-align: right">
                <div class="row-actions">
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    @click="goSetStats(item.id)"
                  >
                    分班学情
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-primary ec-btn-sm"
                    @click="goSetReviewQueue(item.id)"
                  >
                    去核验
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    @click="openEditSet(item.id)"
                  >
                    编辑
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm danger-text"
                    @click="handleDeleteSet(item)"
                  >
                    删除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </main>

    <SetComposeDrawer
      v-model="composeDrawerOpen"
      :editing-set-id="editingSetId"
      @saved="fetchData"
    />
  </div>
</template>

<style scoped>
.sets-page {
  min-height: 100vh;
  background: var(--bg);
}

.page-wrap {
  max-width: 1280px;
  margin: 0 auto;
  padding: 22px 24px 40px;
}

.page-top {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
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

.set-title {
  font-weight: 600;
  color: var(--text);
  cursor: pointer;
}

.set-title:hover {
  color: var(--primary);
}

.set-sub {
  margin-top: 2px;
  font-size: 12px;
  color: var(--muted);
  display: -webkit-box;
  -webkit-line-clamp: 1;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.cls-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.dl-col {
  display: flex;
  flex-direction: column;
  font-size: 12.4px;
}

.dl-sub {
  font-size: 11.4px;
  color: var(--muted);
}

.dl-sub.urgent {
  color: #dc2626;
}

.row-actions {
  display: inline-flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 5px;
}

.muted {
  color: var(--muted);
}

.danger-text {
  color: #dc2626;
}
.rate-extremes {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.re-line {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11.8px;
  min-width: 0;
}

.re-tag {
  flex-shrink: 0;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 10.8px;
  font-weight: 700;
  line-height: 17px;
}

.re-high .re-tag {
  background: var(--green-soft);
  color: var(--green-text);
  border: 1px solid var(--green-border);
}

.re-low .re-tag {
  background: var(--red-soft);
  color: var(--red-text);
  border: 1px solid var(--red-border);
}

.re-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-2);
}

.re-pct {
  flex-shrink: 0;
  font-size: 11.6px;
}

.re-high .re-pct {
  color: var(--green-text);
}

.re-low .re-pct {
  color: var(--red-text);
}
</style>
