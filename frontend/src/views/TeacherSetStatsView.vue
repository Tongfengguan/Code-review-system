<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { SetSubmissionStatus, TeacherSetStatsResponse } from "@/types/api";
import { getTeacherSetStatsApi } from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { formatShortDateTime, getSetStatusBadge } from "@/utils/format";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";

const route = useRoute();
const router = useRouter();

const setId = computed<string>(() => String(route.params.setId ?? ""));
const selectedClassId = ref<string>(
  typeof route.query.class_id === "string" ? route.query.class_id : ""
);
const statusFilter = ref<"" | SetSubmissionStatus>("");
const keyword = ref<string>("");

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const stats = ref<TeacherSetStatsResponse | null>(null);

async function fetchStats(): Promise<void> {
  if (!setId.value) return;
  loading.value = true;
  errorMsg.value = "";
  try {
    stats.value = await getTeacherSetStatsApi(setId.value, {
      class_id: selectedClassId.value || undefined,
      status: statusFilter.value || undefined,
      keyword: keyword.value.trim() || undefined,
    });
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载套题分班学情失败");
  } finally {
    loading.value = false;
  }
}

watch([selectedClassId, statusFilter], () => {
  void fetchStats();
});

function goBack(): void {
  void router.push("/teacher/sets");
}

function openSetReview(setSubmissionId: string | null | undefined): void {
  if (!setSubmissionId || !stats.value) return;
  void router.push({
    path: "/teacher/queue",
    query: {
      mode: "sets",
      set_id: stats.value.set_id,
      set_submission_id: setSubmissionId,
    },
  });
}

onMounted(() => {
  void fetchStats();
});
</script>

<template>
  <div class="stats-page">
    <TeacherTopbar active-tab="sets">
      <template #actions>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchStats">
          刷新学情
        </button>
      </template>
    </TeacherTopbar>

    <main v-loading="loading" class="page-wrap">
      <div class="crumb-row">
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="goBack">
          ← 返回作业组卷
        </button>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchStats" />

      <template v-if="stats">
        <div class="page-top">
          <div>
            <h1>{{ stats.title }} · 分班学情与加权成绩</h1>
            <p class="page-subtitle">
              共 {{ stats.items.length }} 道题（加权 100%） · 截止时间：{{
                stats.deadline ? formatShortDateTime(stats.deadline) : "长期有效"
              }}
            </p>
          </div>

          <div class="top-filters">
            <select v-model="selectedClassId" class="sel-inp">
              <option value="">全部关联班级 ({{ stats.classes.length }})</option>
              <option v-for="c in stats.classes" :key="c.id" :value="c.id">
                {{ c.name }} ({{ c.class_code }})
              </option>
            </select>

            <select v-model="statusFilter" class="sel-inp">
              <option value="">全部状态</option>
              <option value="in_progress">作答中</option>
              <option value="pending_teacher">待教师终审</option>
              <option value="correct">已通过</option>
              <option value="returned">已退回</option>
            </select>

            <div class="ec-search-wrap" style="width: 200px">
              <AppIcon name="search" :size="13" class="ec-search-ico" />
              <input
                v-model="keyword"
                class="ec-search-inp"
                type="text"
                placeholder="搜学号或姓名回车..."
                @keyup.enter="fetchStats"
              />
            </div>
          </div>
        </div>

        <!-- KPI 卡 -->
        <div class="kpi-grid">
          <div class="kpi-card">
            <span class="kpi-label">覆盖学生</span>
            <strong class="kpi-val">{{ stats.total_students }}</strong>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">已整组提交</span>
            <strong class="kpi-val">{{ stats.submitted_count }}</strong>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">待教师终审</span>
            <strong class="kpi-val blue">{{ stats.pending_teacher_count }}</strong>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">终审已通过</span>
            <strong class="kpi-val green">{{ stats.correct_count }}</strong>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">平均 AI 加权分</span>
            <strong class="kpi-val">
              {{ stats.avg_ai_weighted_score != null ? stats.avg_ai_weighted_score.toFixed(1) : "—" }}
            </strong>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">平均终审总分</span>
            <strong class="kpi-val green">
              {{ stats.avg_final_weighted_score != null ? stats.avg_final_weighted_score.toFixed(1) : "—" }}
            </strong>
          </div>
        </div>

        <!-- 学生分题得分与加权总分矩阵 -->
        <div class="ec-table-card" style="overflow-x: auto">
          <table class="ec-table set-stats-table">
            <thead>
              <tr>
                <th style="min-width: 126px">学生（学号）</th>
                <th style="min-width: 112px">所属班级</th>
                <th style="width: 96px">整组状态</th>
                <th
                  v-for="(it, idx) in stats.items"
                  :key="it.assignment_id"
                  style="min-width: 106px"
                >
                  <div>题 {{ idx + 1 }} ({{ it.weight_percent }}%)</div>
                  <div class="th-sub">{{ it.title }}</div>
                </th>
                <th style="width: 92px">AI 加权分</th>
                <th style="width: 92px">终审总分</th>
                <th style="width: 82px; text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="stats.students.length === 0">
                <td :colspan="6 + stats.items.length" class="ec-empty-td">
                  当前筛选条件下暂无学生记录
                </td>
              </tr>
              <tr v-for="stu in stats.students" :key="stu.student_id">
                <td>
                  <strong>{{ stu.display_name }}</strong>
                  <div class="ec-mono muted small">{{ stu.student_no || "—" }}</div>
                </td>
                <td>
                  <div class="cls-tags">
                    <span v-for="cn in stu.class_names" :key="cn" class="ec-badge b-gray">
                      {{ cn }}
                    </span>
                  </div>
                </td>
                <td>
                  <span class="ec-badge" :class="getSetStatusBadge(stu.status).badgeClass">
                    {{ getSetStatusBadge(stu.status).label }}
                  </span>
                </td>
                <td v-for="sc in stu.item_scores" :key="sc.assignment_id" class="ec-mono">
                  <span
                    class="score-pill"
                    :class="sc.is_ai_passed ? 'pass' : 'miss'"
                  >
                    {{
                      sc.final_score != null
                        ? `${sc.final_score} (终)`
                        : sc.best_ai_score != null
                          ? `${sc.best_ai_score}`
                          : "未达标"
                    }}
                  </span>
                </td>
                <td class="ec-mono">
                  <strong>{{ stu.ai_weighted_score.toFixed(1) }}</strong>
                </td>
                <td class="ec-mono">
                  <strong v-if="stu.final_weighted_score != null" class="green">
                    {{ stu.final_weighted_score.toFixed(1) }}
                  </strong>
                  <span v-else class="muted">—</span>
                </td>
                <td style="text-align: right">
                  <button
                    v-if="stu.set_submission_id && stu.status !== 'in_progress'"
                    type="button"
                    class="ec-btn ec-btn-sm"
                    @click="openSetReview(stu.set_submission_id)"
                  >
                    核验
                  </button>
                  <span v-else class="muted small">
                    {{ stu.ai_passed_count }}/{{ stu.item_count }} 达标
                  </span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </main>
  </div>
</template>

<style scoped>
.stats-page {
  min-height: 100vh;
  background: var(--bg);
}

.page-wrap {
  max-width: 1320px;
  margin: 0 auto;
  padding: 18px 20px 40px;
}

.set-stats-table {
  --ec-tbl-fs: 12.8px;
  --ec-th-px: 10px;
  --ec-td-px: 10px;
  --ec-td-py: 11px;
}

.crumb-row {
  margin-bottom: 10px;
}

.page-top {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.page-top h1 {
  margin: 0 0 4px;
  font-size: 20px;
  color: var(--text);
}

.page-subtitle {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}

.top-filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sel-inp {
  height: 34px;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0 10px;
  background: var(--surface);
  color: var(--text);
  font-size: 12.8px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 10px;
  margin-bottom: 16px;
}

.kpi-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.kpi-label {
  font-size: 12px;
  color: var(--muted);
}

.kpi-val {
  font-size: 22px;
  font-weight: 700;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}

.kpi-val.blue {
  color: var(--primary);
}

.kpi-val.green,
.green {
  color: #16a34a;
}

.th-sub {
  font-size: 11px;
  font-weight: 400;
  color: var(--muted);
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cls-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.score-pill {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 12px;
}

.score-pill.pass {
  background: #dcfce7;
  color: #166534;
}

.score-pill.miss {
  background: var(--subtle);
  color: var(--muted);
}

.muted {
  color: var(--muted);
}

.small {
  font-size: 11.8px;
}

@media (max-width: 980px) {
  .kpi-grid {
    grid-template-columns: repeat(3, 1fr);
  }
}
</style>
