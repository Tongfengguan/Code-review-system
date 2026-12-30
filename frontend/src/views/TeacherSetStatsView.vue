<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type {
  SetSubmissionStatus,
  StudentAssignmentStatRowDTO,
  TeacherSetStatsResponse,
  TeacherSetStudentItemScoreDTO,
  TeacherSetStudentRowDTO,
} from "@/types/api";
import { getTeacherSetStatsApi } from "@/api/endpoints";
import { useDebouncedWatch } from "@/composables/useDebouncedWatch";
import { downloadCsvFile, escapeCsvCell, getApiErrorMessage } from "@/utils/browser";
import {
  formatDateTime,
  formatPercent,
  formatShortDateTime,
  getSetStatusBadge,
} from "@/utils/format";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import StudentReportPreviewDialog from "@/components/teacher/StudentReportPreviewDialog.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";

type SortKey = "ai" | "final" | null;

const route = useRoute();
const router = useRouter();

const setId = computed<string>(() => String(route.params.setId ?? ""));
const selectedClassId = ref<string>(
  typeof route.query.class_id === "string" ? route.query.class_id : ""
);
const statusFilter = ref<"" | SetSubmissionStatus>("");
const keyword = ref<string>("");
const sortKey = ref<SortKey>(null);
const sortAsc = ref<boolean>(false);

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const stats = ref<TeacherSetStatsResponse | null>(null);

// 作答中 / 已提交穿透查看代码与 AI 报告弹窗
const previewDialogOpen = ref<boolean>(false);
const previewStudentRow = ref<StudentAssignmentStatRowDTO | null>(null);
const previewProblemTitle = ref<string>("");

let statsLoadSeq = 0;

async function fetchStats(): Promise<void> {
  const targetId = setId.value;
  if (!targetId) return;
  const seq = ++statsLoadSeq;
  loading.value = true;
  errorMsg.value = "";
  try {
    const res = await getTeacherSetStatsApi(targetId, {
      class_id: selectedClassId.value || undefined,
      status: statusFilter.value || undefined,
      keyword: keyword.value.trim() || undefined,
    });
    if (seq !== statsLoadSeq) return;
    stats.value = res;
  } catch (err: unknown) {
    if (seq !== statsLoadSeq) return;
    errorMsg.value = getApiErrorMessage(err, "加载套题分班学情失败");
  } finally {
    if (seq === statsLoadSeq) {
      loading.value = false;
    }
  }
}

watch(setId, (nextId, prevId) => {
  if (nextId && nextId !== prevId) {
    previewDialogOpen.value = false;
    stats.value = null;
    void fetchStats();
  }
});

watch([selectedClassId, statusFilter], () => {
  void fetchStats();
});

const statusSegments = computed(() => {
  const s = stats.value;
  if (!s) return [];
  const total = Math.max(1, s.total_students);
  return [
    { key: "correct" as const, label: "已通过", count: s.correct_count, color: "#3ea078", pct: (s.correct_count / total) * 100 },
    { key: "pending_teacher" as const, label: "待终审", count: s.pending_teacher_count, color: "#6c618a", pct: (s.pending_teacher_count / total) * 100 },
    { key: "returned" as const, label: "已退回", count: s.returned_count, color: "#e5a93b", pct: (s.returned_count / total) * 100 },
    { key: "in_progress" as const, label: "作答中", count: s.in_progress_count, color: "#cbd5e1", pct: (s.in_progress_count / total) * 100 },
  ];
});

const sortedStudents = computed<TeacherSetStudentRowDTO[]>(() => {
  const rows = [...(stats.value?.students ?? [])];
  if (sortKey.value === "ai") {
    rows.sort((a, b) =>
      sortAsc.value
        ? a.ai_weighted_score - b.ai_weighted_score
        : b.ai_weighted_score - a.ai_weighted_score
    );
  } else if (sortKey.value === "final") {
    const val = (r: TeacherSetStudentRowDTO) => r.final_weighted_score ?? -1;
    rows.sort((a, b) => (sortAsc.value ? val(a) - val(b) : val(b) - val(a)));
  }
  return rows;
});

function toggleSort(key: Exclude<SortKey, null>): void {
  if (sortKey.value === key) {
    sortAsc.value = !sortAsc.value;
  } else {
    sortKey.value = key;
    sortAsc.value = false;
  }
}

function toggleStatusSegment(st: SetSubmissionStatus): void {
  statusFilter.value = statusFilter.value === st ? "" : st;
}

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

function getInspectableSubmissionId(sc: TeacherSetStudentItemScoreDTO): string | null {
  return sc.best_submission_id ?? sc.latest_submission_id ?? null;
}

function findFirstInspectableItem(
  stu: TeacherSetStudentRowDTO
): { sc: TeacherSetStudentItemScoreDTO; subId: string } | null {
  for (const sc of stu.item_scores) {
    const sid = getInspectableSubmissionId(sc);
    if (sid) return { sc, subId: sid };
  }
  return null;
}

function openStudentItemReport(
  stu: TeacherSetStudentRowDTO,
  sc: TeacherSetStudentItemScoreDTO
): void {
  const subId = getInspectableSubmissionId(sc);
  if (!subId) return;
  const itemHdr = stats.value?.items.find((x) => x.assignment_id === sc.assignment_id);
  previewProblemTitle.value = itemHdr ? itemHdr.title : "套题子题";
  previewStudentRow.value = {
    student_id: stu.student_id,
    display_name: `${stu.display_name} · ${previewProblemTitle.value}`,
    student_no: stu.student_no ?? null,
    latest_status: sc.latest_status,
    attempt_count: 1,
    latest_submission_id: subId,
    ai_score: sc.best_ai_score ?? null,
    final_score: sc.final_score ?? null,
  };
  previewDialogOpen.value = true;
}

function exportSetCsv(): void {
  if (!stats.value) return;
  const s = stats.value;
  const itemHeaders = s.items.map(
    (it, idx) => `题${idx + 1}:${it.title}(${it.weight_percent}%)`
  );
  const header = [
    "学号",
    "姓名",
    "所属班级",
    "整组状态",
    "AI达标题数",
    ...itemHeaders,
    "AI加权总分",
    "教师终审总分",
    "整组提交时间",
    "终审时间",
  ];
  const lines: string[] = [header.map(escapeCsvCell).join(",")];
  for (const stu of sortedStudents.value) {
    const scoreCols = stu.item_scores.map((sc) => {
      if (sc.final_score != null) return `${sc.final_score}(终)`;
      if (sc.best_ai_score != null) return `${sc.best_ai_score}`;
      return "未达标";
    });
    lines.push(
      [
        stu.student_no ?? "",
        stu.display_name,
        stu.class_names.join(" / "),
        getSetStatusBadge(stu.status).label,
        `${stu.ai_passed_count} / ${stu.item_count}`,
        ...scoreCols,
        stu.ai_weighted_score.toFixed(2),
        stu.final_weighted_score != null ? stu.final_weighted_score.toFixed(2) : "",
        formatDateTime(stu.submitted_at),
        formatDateTime(stu.reviewed_at),
      ]
        .map(escapeCsvCell)
        .join(",")
    );
  }
  const clsLabel = selectedClassId.value
    ? s.classes.find((c) => c.id === selectedClassId.value)?.name ?? "分班"
    : "全部班级";
  downloadCsvFile(`\uFEFF${lines.join("\r\n")}`, `${s.title}_${clsLabel}_加权成绩表.csv`);
  ElMessage.success("套题加权成绩 CSV 已导出");
}

useDebouncedWatch(keyword, () => {
  void fetchStats();
}, 260);

onMounted(() => {
  void fetchStats();
});
</script>

<template>
  <div class="stats-page">
    <TeacherTopbar active-tab="sets" />

    <main v-loading="loading" class="page-wrap">
      <div class="crumb-row">
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="goBack">
          ← 返回作业组卷
        </button>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchStats">
          <AppIcon name="refresh" :size="13" />
          刷新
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
            <select v-model="selectedClassId" class="sel-inp" aria-label="按班级筛选">
              <option value="">全部关联班级 ({{ stats.classes.length }})</option>
              <option v-for="c in stats.classes" :key="c.id" :value="c.id">
                {{ c.name }} ({{ c.class_code }})
              </option>
            </select>

            <select v-model="statusFilter" class="sel-inp" aria-label="按状态筛选">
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

            <button
              type="button"
              class="ec-btn ec-btn-primary ec-btn-sm"
              :disabled="stats.students.length === 0"
              @click="exportSetCsv"
            >
              <AppIcon name="download" :size="13" />
              导出加权成绩 (CSV)
            </button>
          </div>
        </div>

        <!-- 1. 精简 4 张核心 KPI 卡（将原 6 卡收敛，提交/待审内嵌副指标） -->
        <div class="kpi-grid">
          <div class="kpi-card">
            <span class="kpi-label">覆盖学生</span>
            <strong class="kpi-val">{{ stats.total_students }}</strong>
            <span class="kpi-sub">已整组提交 {{ stats.submitted_count }} 人</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">终审已通过</span>
            <strong class="kpi-val green">{{ stats.correct_count }}</strong>
            <span class="kpi-sub">待教师终审 {{ stats.pending_teacher_count }} 份</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">平均 AI 加权分</span>
            <strong class="kpi-val blue">
              {{ stats.avg_ai_weighted_score != null ? stats.avg_ai_weighted_score.toFixed(1) : "—" }}
            </strong>
            <span class="kpi-sub">按题目权重实时汇总</span>
          </div>
          <div class="kpi-card">
            <span class="kpi-label">平均终审总分</span>
            <strong class="kpi-val green">
              {{ stats.avg_final_weighted_score != null ? stats.avg_final_weighted_score.toFixed(1) : "—" }}
            </strong>
            <span class="kpi-sub">已归档核定均分</span>
          </div>
        </div>

        <!-- 2. 本套作业通过率极值洞察（平局/单题自动收合为单行，不再左右重复展示同一题） -->
        <template v-if="stats.highest_pass_rate_item || stats.lowest_pass_rate_item">
          <div
            v-if="
              stats.highest_pass_rate_item &&
              stats.lowest_pass_rate_item &&
              (stats.highest_pass_rate_item.assignment_id === stats.lowest_pass_rate_item.assignment_id ||
                Math.abs(
                  (stats.highest_pass_rate_item.pass_rate ?? 0) -
                    (stats.lowest_pass_rate_item.pass_rate ?? 0)
                ) < 0.0001)
            "
            class="tie-strip"
          >
            <span>
              当前套题内 {{ stats.items.length }} 道题通过率持平（均为
              <strong class="ec-mono">{{ formatPercent(stats.highest_pass_rate_item.pass_rate, 1) }}</strong>，
              {{ stats.highest_pass_rate_item.passed_count }}/{{ stats.highest_pass_rate_item.total_students }} 人达标），暂无明显分化极值。
            </span>
          </div>

          <div v-else class="extremes-grid">
            <div v-if="stats.highest_pass_rate_item" class="extreme-card ext-high">
              <div class="ext-top">
                <span class="ec-badge b-green">通过率最高题目</span>
                <span class="ext-weight ec-mono">
                  权重 {{ stats.highest_pass_rate_item.weight_percent }}%
                </span>
              </div>
              <div class="ext-title">{{ stats.highest_pass_rate_item.title }}</div>
              <div class="ext-metrics">
                <strong class="ext-pct ec-mono">
                  {{ formatPercent(stats.highest_pass_rate_item.pass_rate, 1) }}
                </strong>
                <span class="ext-sub">
                  已达标 <strong>{{ stats.highest_pass_rate_item.passed_count }}</strong> /
                  {{ stats.highest_pass_rate_item.total_students }} 人（尝试
                  {{ stats.highest_pass_rate_item.attempted_count }} 人）
                </span>
              </div>
            </div>

            <div v-if="stats.lowest_pass_rate_item" class="extreme-card ext-low">
              <div class="ext-top">
                <span class="ec-badge b-red">通过率最低题目（重点讲评建议）</span>
                <span class="ext-weight ec-mono">
                  权重 {{ stats.lowest_pass_rate_item.weight_percent }}%
                </span>
              </div>
              <div class="ext-title">{{ stats.lowest_pass_rate_item.title }}</div>
              <div class="ext-metrics">
                <strong class="ext-pct ec-mono">
                  {{ formatPercent(stats.lowest_pass_rate_item.pass_rate, 1) }}
                </strong>
                <span class="ext-sub">
                  已达标 <strong>{{ stats.lowest_pass_rate_item.passed_count }}</strong> /
                  {{ stats.lowest_pass_rate_item.total_students }} 人（尝试
                  {{ stats.lowest_pass_rate_item.attempted_count }} 人）
                </span>
              </div>
            </div>
          </div>
        </template>

        <!-- 3. 状态分布进度条 -->
        <div class="dist-card">
          <div class="dist-head">
            <strong>整组完成状态分布（点击可快速筛选）</strong>
            <div class="dist-legend">
              <button
                v-for="seg in statusSegments"
                :key="seg.key"
                type="button"
                class="legend-chip"
                :class="{ active: statusFilter === seg.key }"
                @click="toggleStatusSegment(seg.key)"
              >
                <span class="dot" :style="{ background: seg.color }"></span>
                <span>{{ seg.label }} {{ seg.count }}</span>
              </button>
            </div>
          </div>
          <div class="dist-track">
            <div
              v-for="seg in statusSegments"
              :key="`bar-${seg.key}`"
              class="dist-seg"
              :style="{ width: `${seg.pct}%`, background: seg.color }"
              :title="`${seg.label}：${seg.count} 人`"
              @click="toggleStatusSegment(seg.key)"
            ></div>
          </div>
        </div>

        <!-- 4. 共性错因分析：无失败用例时收合为 1 行绿条，消除半屏大白洞 -->
        <div
          v-if="!(stats.top_failed_cases?.length) && (stats.rubric_weaknesses?.length ?? 0) > 0"
          class="zero-fail-strip"
        >
          <span>
            <AppIcon name="check" :size="14" />
            跨题沙箱用例全部通过（当前 0 失败记录，无需讲评失败测试点）
          </span>
          <span class="ins-sub">按最新提交统计</span>
        </div>

        <div
          v-if="(stats.top_failed_cases?.length ?? 0) > 0 || (stats.rubric_weaknesses?.length ?? 0) > 0"
          class="analytics-grid"
          :class="{ 'single-col': !(stats.top_failed_cases?.length) || !(stats.rubric_weaknesses?.length) }"
        >
          <div v-if="(stats.top_failed_cases?.length ?? 0) > 0" class="insight-card">
            <div class="ins-head">
              <strong>跨题高频失败用例 Top 5</strong>
              <span class="ins-sub">按最新提交沙箱失败人次统计</span>
            </div>
            <div class="ins-list">
              <div
                v-for="(fc, idx) in stats.top_failed_cases"
                :key="`${fc.assignment_id}-${fc.case_id}`"
                class="ins-row"
              >
                <div class="ins-row-top">
                  <span class="ins-rank">#{{ idx + 1 }}</span>
                  <strong class="ins-prob">{{ fc.assignment_title }}</strong>
                  <code class="ins-cid">{{ fc.name || fc.case_id }}</code>
                  <span class="ec-badge" :class="fc.is_public ? 'b-gray' : 'b-blue'">
                    {{ fc.is_public ? "公开" : "隐藏" }}
                  </span>
                </div>
                <div class="ins-row-bot">
                  <span>失败 {{ fc.fail_count }} / {{ fc.evaluated_count }} 人次</span>
                  <strong class="red-num ec-mono">{{ formatPercent(fc.fail_rate, 0) }}</strong>
                </div>
              </div>
            </div>
          </div>

          <div v-if="(stats.rubric_weaknesses?.length ?? 0) > 0" class="insight-card">
            <div class="ins-head">
              <strong>AI 评分维度得分概览（Rubric 均分率）</strong>
              <span class="ins-sub">辅助习题课定位共性失分点</span>
            </div>
            <div
              class="ins-list"
              :class="{ 'ins-multi-grid': !(stats.top_failed_cases?.length) }"
            >
              <div
                v-for="rw in stats.rubric_weaknesses"
                :key="`${rw.assignment_id}-${rw.item_id}`"
                class="ins-row"
              >
                <div class="ins-row-top">
                  <strong class="ins-prob">{{ rw.assignment_title }}</strong>
                  <span class="ins-dim">{{ rw.title }}</span>
                </div>
                <div class="ins-row-bot">
                  <span class="ec-mono">
                    均分 {{ rw.avg_score.toFixed(1) }} / {{ rw.max_score }}（{{ rw.sample_count }} 份）
                  </span>
                  <strong
                    class="ec-mono"
                    :class="rw.avg_rate < 0.7 ? 'red-num' : rw.avg_rate >= 0.9 ? 'green' : 'amber-num'"
                  >
                    得分率 {{ formatPercent(rw.avg_rate, 0) }}
                  </strong>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 5. 学生分题得分与加权总分矩阵（支持排序与作答中穿透查看） -->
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
                  style="min-width: 128px"
                >
                  <div>题 {{ idx + 1 }} ({{ it.weight_percent }}%)</div>
                  <div class="th-sub" :title="it.title">{{ it.title }}</div>
                  <div class="th-rate ec-mono">
                    通过率 {{ formatPercent(it.pass_rate ?? 0, 0) }} ({{ it.passed_count ?? 0 }}/{{
                      stats.total_students
                    }})
                  </div>
                </th>
                <th class="sortable-th" style="width: 98px" @click="toggleSort('ai')">
                  AI 加权分
                  <span class="sort-mark">{{ sortKey === "ai" ? (sortAsc ? "↑" : "↓") : "⇅" }}</span>
                </th>
                <th class="sortable-th" style="width: 98px" @click="toggleSort('final')">
                  终审总分
                  <span class="sort-mark">{{ sortKey === "final" ? (sortAsc ? "↑" : "↓") : "⇅" }}</span>
                </th>
                <th style="width: 102px; text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="sortedStudents.length === 0">
                <td :colspan="6 + stats.items.length" class="ec-empty-td">
                  当前筛选条件下暂无学生记录
                </td>
              </tr>
              <tr v-for="stu in sortedStudents" :key="stu.student_id">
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
                  <button
                    v-if="getInspectableSubmissionId(sc)"
                    type="button"
                    class="score-pill clickable"
                    :class="sc.is_ai_passed ? 'pass' : 'miss'"
                    title="点击穿透查看该生本题代码与 AI 评审报告"
                    @click="openStudentItemReport(stu, sc)"
                  >
                    {{
                      sc.final_score != null
                        ? `${sc.final_score} (终)`
                        : sc.best_ai_score != null
                          ? `${sc.best_ai_score}`
                          : "查看作答"
                    }}
                  </button>
                  <span v-else class="score-pill miss">未提交</span>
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
                  <button
                    v-else-if="findFirstInspectableItem(stu)"
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm"
                    title="学生尚未整组提交，点击穿透查看其最新单题代码与报告"
                    @click="
                      () => {
                        const first = findFirstInspectableItem(stu);
                        if (first) openStudentItemReport(stu, first.sc);
                      }
                    "
                  >
                    查看代码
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

    <StudentReportPreviewDialog
      v-model="previewDialogOpen"
      :student-row="previewStudentRow"
      @jump-queue="
        () => {
          previewDialogOpen = false;
          void router.push({
            path: '/teacher/queue',
            query: {
              mode: 'sets',
              set_id: setId,
              ...(selectedClassId ? { class_id: selectedClassId } : {}),
            },
          });
        }
      "
    />
  </div>
</template>

<style scoped>
.stats-page {
  min-height: 100vh;
  background: var(--bg);
}

.page-wrap {
  max-width: 1280px;
  margin: 0 auto;
  padding: 16px 22px 48px;
}

.crumb-row {
  margin-bottom: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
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
  font-weight: 700;
}

.page-subtitle {
  margin: 0;
  font-size: 12.8px;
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
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  padding: 0 10px;
  background: var(--surface);
  color: var(--text);
  font-size: 12.8px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

@media (max-width: 960px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.kpi-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 13px 16px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  box-shadow: var(--shadow-xs);
}

.kpi-sub {
  font-size: 11.8px;
  color: var(--muted);
}

.tie-strip {
  padding: 10px 15px;
  border-radius: 11px;
  background: var(--primary-soft);
  border: 1px solid var(--primary-border);
  color: var(--primary-hover);
  font-size: 12.8px;
  margin-bottom: 14px;
}

.zero-fail-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 15px;
  border-radius: 11px;
  background: var(--green-soft);
  border: 1px solid var(--green-border);
  color: var(--green-text);
  font-size: 12.8px;
  font-weight: 600;
  margin-bottom: 14px;
}

.zero-fail-strip > span:first-child {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.analytics-grid.single-col {
  grid-template-columns: 1fr;
}

.ins-list.ins-multi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 9px;
}

.kpi-label {
  font-size: 12px;
  color: var(--muted);
}

.kpi-val {
  font-size: 22px;
  font-family: var(--mono);
  color: var(--text);
}

.kpi-val.blue {
  color: var(--primary);
}

.kpi-val.green,
.green {
  color: var(--green-text);
}

.extremes-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.extreme-card {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: 13px;
  padding: 13px 16px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  box-shadow: var(--shadow-xs);
}

.extreme-card.ext-high {
  border-left: 4px solid var(--green);
  background: linear-gradient(135deg, #fffdf9 0%, #f3faf6 100%);
}

.extreme-card.ext-low {
  border-left: 4px solid var(--red);
  background: linear-gradient(135deg, #fffdf9 0%, #fef4f2 100%);
}

.ext-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ext-weight {
  font-size: 11.6px;
  color: var(--muted);
}

.ext-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--text);
}

.ext-metrics {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.ext-pct {
  font-size: 22px;
  font-weight: 800;
}

.ext-high .ext-pct {
  color: var(--green-text);
}

.ext-low .ext-pct {
  color: var(--red-text);
}

.ext-sub {
  font-size: 12.2px;
  color: var(--text-2);
}

.dist-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px 15px;
  margin-bottom: 14px;
}

.dist-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 9px;
  font-size: 12.8px;
}

.dist-legend {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.legend-chip {
  border: 1px solid var(--border);
  background: var(--subtle-2);
  color: var(--text-2);
  border-radius: 999px;
  padding: 2px 9px;
  font-size: 11.6px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.legend-chip.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-weight: 600;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
}

.dist-track {
  height: 9px;
  background: var(--subtle);
  border-radius: 999px;
  overflow: hidden;
  display: flex;
}

.dist-seg {
  height: 100%;
  cursor: pointer;
  transition: opacity 0.14s;
}

.dist-seg:hover {
  opacity: 0.85;
}

.analytics-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}

.insight-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 13px 15px;
}

.ins-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 13px;
}

.ins-sub {
  font-size: 11.5px;
  color: var(--muted);
}

.ins-empty {
  font-size: 12.4px;
  color: var(--muted);
  padding: 14px 0;
  text-align: center;
}

.ins-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.ins-row {
  background: var(--subtle-2);
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  padding: 7px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ins-row-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12.2px;
}

.ins-rank {
  font-family: var(--mono);
  font-weight: 700;
  color: var(--primary);
}

.ins-prob {
  color: var(--text);
}

.ins-dim {
  color: var(--text-2);
}

.ins-cid {
  font-size: 11.2px;
}

.ins-row-bot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11.8px;
  color: var(--muted);
}

.red-num {
  color: var(--red-text);
}

.amber-num {
  color: var(--amber-text);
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

.th-rate {
  font-size: 10.8px;
  color: var(--primary);
  margin-top: 2px;
}

.sortable-th {
  cursor: pointer;
  user-select: none;
}

.sortable-th:hover {
  color: var(--primary);
}

.sort-mark {
  margin-left: 3px;
  font-size: 11px;
  opacity: 0.7;
}

.cls-tags {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.score-pill {
  display: inline-block;
  padding: 2.5px 8px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid transparent;
}

.score-pill.pass {
  background: var(--green-soft);
  color: var(--green-text);
  border-color: var(--green-border);
}

.score-pill.miss {
  background: var(--subtle);
  color: var(--muted);
  border-color: var(--border);
}

.score-pill.clickable {
  cursor: pointer;
  transition: transform 0.1s ease, box-shadow 0.12s ease;
}

.score-pill.clickable:hover {
  transform: translateY(-1px);
  box-shadow: var(--shadow-xs);
  border-color: var(--primary);
}

.muted {
  color: var(--muted);
}

.small {
  font-size: 11.6px;
}
</style>
