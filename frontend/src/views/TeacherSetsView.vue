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
import { formatShortDateTime, getDeadlineCountdown } from "@/utils/format";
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
    <TeacherTopbar active-tab="sets" />

    <main class="page-wrap">
      <div class="page-top">
        <div>
          <h1>作业组卷与班级发布</h1>
          <p class="page-subtitle">
            从私有题库拉取题目组成套题并配置每题百分比权重（合计 100%），支持勾选多班发布
          </p>
        </div>

        <div class="top-acts">
          <button
            type="button"
            class="ec-btn ec-btn-ghost ec-btn-sm"
            :disabled="loading"
            @click="fetchData"
          >
            <AppIcon name="refresh" :size="13" />
            刷新
          </button>
          <button type="button" class="ec-btn ec-btn-primary" @click="openCreateSet">
            + 新建作业组卷
          </button>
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

      <!-- 9 列精简为 6 列，消除 245px 极值列挤压与 2x2 操作按钮换行 -->
      <div v-loading="loading" class="ec-table-card">
        <table class="ec-table">
          <thead>
            <tr>
              <th>套题名称与说明</th>
              <th style="width: 195px">发布班级</th>
              <th style="width: 124px">状态 · 待审</th>
              <th style="width: 130px">通过 / 提交 / 总人</th>
              <th style="width: 124px">截止时间</th>
              <th style="width: 144px; text-align: right">操作</th>
            </tr>
          </thead>

          <tbody>
            <tr v-if="!loading && filteredSets.length === 0">
              <td colspan="6" class="ec-empty-td">
                暂无匹配的作业套题，点击右上角「+ 新建作业组卷」从私有题库拉题组卷
              </td>
            </tr>

            <tr v-for="item in filteredSets" :key="item.id">
              <td>
                <div class="set-title-row">
                  <span class="set-title" @click="goSetStats(item.id)">{{ item.title }}</span>
                  <span class="ec-badge b-gray ec-mono cnt-mini">{{ item.item_count }} 题</span>
                </div>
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
                <div class="status-cell">
                  <span class="ec-badge" :class="item.is_published ? 'b-green' : 'b-gray'">
                    {{ item.is_published ? "已发布" : "草稿" }}
                  </span>
                  <span
                    v-if="item.pending_teacher_count > 0"
                    class="ec-badge b-blue ec-mono"
                    style="cursor: pointer"
                    @click="goSetReviewQueue(item.id)"
                  >
                    待审 {{ item.pending_teacher_count }}
                  </span>
                </div>
              </td>
              <td class="ec-mono">
                <strong>{{ item.correct_count }}</strong> / {{ item.submitted_count }} / {{ item.total_students }}
              </td>
              <td>
                <div class="dl-col">
                  <span class="ec-mono">{{ item.deadline ? formatShortDateTime(item.deadline) : "长期有效" }}</span>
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
                    class="ec-btn ec-btn-primary ec-btn-sm"
                    @click="goSetStats(item.id)"
                  >
                    分班学情
                  </button>
                  <el-dropdown trigger="click" placement="bottom-end">
                    <button type="button" class="ec-btn ec-btn-sm more-icon-btn" title="更多操作">
                      <AppIcon name="ellipsis" :size="14" />
                    </button>
                    <template #dropdown>
                      <el-dropdown-menu>
                        <el-dropdown-item @click="goSetReviewQueue(item.id)">
                          去核验台
                        </el-dropdown-item>
                        <el-dropdown-item @click="openEditSet(item.id)">
                          编辑组卷
                        </el-dropdown-item>
                        <el-dropdown-item divided @click="handleDeleteSet(item)">
                          <span class="danger-text">删除套题</span>
                        </el-dropdown-item>
                      </el-dropdown-menu>
                    </template>
                  </el-dropdown>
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

.top-acts {
  display: flex;
  align-items: center;
  gap: 8px;
}

.set-title-row {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.cnt-mini {
  font-size: 11px;
  padding: 1px 6px;
}

.status-cell {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.row-actions {
  display: inline-flex;
  flex-wrap: nowrap;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
  white-space: nowrap;
}

.more-icon-btn {
  width: 29px;
  padding: 0;
}

.muted {
  color: var(--muted);
}

.danger-text {
  color: var(--red-text);
}
</style>
