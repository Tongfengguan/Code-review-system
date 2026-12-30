<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type {
  StudentAssignmentStatRowDTO,
  StudentAssignmentViewStatus,
  TeacherAssignmentStatsResponse,
} from "@/types/api";
import { getTeacherAssignmentStatsApi } from "@/api/endpoints";
import { downloadCsvFile, escapeCsvCell, getApiErrorMessage } from "@/utils/browser";
import AssignmentFormDrawer from "@/components/teacher/AssignmentFormDrawer.vue";
import StudentReportPreviewDialog from "@/components/teacher/StudentReportPreviewDialog.vue";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import SimplePagerBar from "@/components/common/SimplePagerBar.vue";
import AppIcon from "@/components/AppIcon.vue";
import {
  formatDateTime,
  formatLanguageLabel,
  formatPercent,
  formatShortDateTime,
  getStudentStatusBadge,
} from "@/utils/format";

type StatsFilterKey =
  | "all"
  | "pending_teacher"
  | "correct"
  | "returned"
  | "ai_rejected"
  | "unsubmitted"
  | "other";

type SortField = "attempts" | "score" | null;

interface DistributionSegment {
  key: StatsFilterKey;
  label: string;
  count: number;
  percent: number;
  color: string;
}

const route = useRoute();
const router = useRouter();

const assignmentId = computed<string>(() => String(route.params.assignmentId ?? ""));

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const stats = ref<TeacherAssignmentStatsResponse | null>(null);

const selectedClassId = ref<string>("");
const activeFilter = ref<StatsFilterKey>("all");
const searchKeyword = ref<string>("");
const sortField = ref<SortField>(null);
const sortAsc = ref<boolean>(false);

// 编辑配置抽屉 & 学生报告查阅弹窗
const editDrawerOpen = ref<boolean>(false);
const reportDialogOpen = ref<boolean>(false);
const selectedStudentRow = ref<StudentAssignmentStatRowDTO | null>(null);

const distributionSegments = computed<DistributionSegment[]>(() => {
  const dist = stats.value?.status_distribution;
  if (!dist) return [];
  const otherCount = dist.ai_reviewing + dist.failed + dist.superseded;
  const totalBase = Math.max(
    1,
    dist.correct +
      dist.pending_teacher +
      dist.returned +
      dist.ai_rejected +
      dist.unsubmitted +
      otherCount
  );

  const raw: Omit<DistributionSegment, "percent">[] = [
    { key: "correct", label: "已通过", count: dist.correct, color: "#10b981" },
    {
      key: "pending_teacher",
      label: "待教师终审",
      count: dist.pending_teacher,
      color: "#6c618a",
    },
    { key: "returned", label: "已退回", count: dist.returned, color: "#f59e0b" },
    { key: "ai_rejected", label: "AI 需修改", count: dist.ai_rejected, color: "#ef4444" },
    { key: "unsubmitted", label: "未提交", count: dist.unsubmitted, color: "#cbd5e1" },
  ];

  if (otherCount > 0) {
    raw.push({
      key: "other",
      label: "评审中/异常",
      count: otherCount,
      color: "#8b5cf6",
    });
  }

  return raw.map((seg) => ({
    ...seg,
    percent: (seg.count / totalBase) * 100,
  }));
});

const filterPills = computed(() => {
  const list = stats.value?.students ?? [];
  const countBy = (fn: (st: StudentAssignmentViewStatus) => boolean): number =>
    list.filter((r) => fn(r.latest_status)).length;

  const pills: { key: StatsFilterKey; label: string }[] = [
    { key: "all", label: `全部 (${list.length})` },
    {
      key: "pending_teacher",
      label: `待终审 (${countBy((s) => s === "pending_teacher")})`,
    },
    { key: "correct", label: `已通过 (${countBy((s) => s === "correct")})` },
    { key: "returned", label: `已退回 (${countBy((s) => s === "returned")})` },
    {
      key: "ai_rejected",
      label: `AI 需修改 (${countBy((s) => s === "ai_rejected")})`,
    },
    {
      key: "unsubmitted",
      label: `未提交 (${countBy((s) => s === "unsubmitted")})`,
    },
  ];

  const otherCnt = countBy((s) =>
    ["ai_reviewing", "failed", "superseded"].includes(s)
  );
  if (otherCnt > 0) {
    pills.push({ key: "other", label: `其他状态 (${otherCnt})` });
  }
  return pills;
});

const filteredStudents = computed<StudentAssignmentStatRowDTO[]>(() => {
  const rows = stats.value?.students ?? [];
  const kw = searchKeyword.value.trim().toLowerCase();

  const matched = rows.filter((row) => {
    if (activeFilter.value === "other") {
      if (!["ai_reviewing", "failed", "superseded"].includes(row.latest_status)) {
        return false;
      }
    } else if (
      activeFilter.value !== "all" &&
      row.latest_status !== activeFilter.value
    ) {
      return false;
    }

    if (kw) {
      const nameHit = row.display_name.toLowerCase().includes(kw);
      const noHit = (row.student_no ?? "").toLowerCase().includes(kw);
      if (!nameHit && !noHit) return false;
    }
    return true;
  });

  if (sortField.value === "attempts") {
    matched.sort((a, b) =>
      sortAsc.value
        ? a.attempt_count - b.attempt_count
        : b.attempt_count - a.attempt_count
    );
  } else if (sortField.value === "score") {
    const scoreVal = (r: StudentAssignmentStatRowDTO): number =>
      r.final_score ?? r.ai_score ?? -1;
    matched.sort((a, b) =>
      sortAsc.value ? scoreVal(a) - scoreVal(b) : scoreVal(b) - scoreVal(a)
    );
  }

  return matched;
});

const STATS_PAGE_SIZE = 15;
const studentPage = ref<number>(1);

watch([activeFilter, searchKeyword, selectedClassId, sortField, sortAsc], () => {
  studentPage.value = 1;
});

const pagedStudents = computed<StudentAssignmentStatRowDTO[]>(() => {
  const start = (studentPage.value - 1) * STATS_PAGE_SIZE;
  return filteredStudents.value.slice(start, start + STATS_PAGE_SIZE);
});

async function fetchStats(): Promise<void> {
  if (!assignmentId.value) return;
  loading.value = true;
  errorMsg.value = "";
  try {
    stats.value = await getTeacherAssignmentStatsApi(assignmentId.value, {
      class_id: selectedClassId.value || undefined,
    });
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载单题学情统计数据失败，请稍后再试");
  } finally {
    loading.value = false;
  }
}

watch(selectedClassId, () => {
  void fetchStats();
});

function toggleSort(field: Exclude<SortField, null>): void {
  if (sortField.value === field) {
    sortAsc.value = !sortAsc.value;
  } else {
    sortField.value = field;
    sortAsc.value = false;
  }
}

function handleSegmentClick(key: StatsFilterKey): void {
  activeFilter.value = activeFilter.value === key ? "all" : key;
}

function goBackManage(): void {
  void router.push("/teacher/assignments");
}

function jumpToReviewQueue(row?: StudentAssignmentStatRowDTO): void {
  const query: Record<string, string> = {
    assignment_id: assignmentId.value,
  };
  if (row?.latest_submission_id) {
    query.submission_id = row.latest_submission_id;
    if (
      row.latest_status === "pending_teacher" ||
      row.latest_status === "correct" ||
      row.latest_status === "returned"
    ) {
      query.status = row.latest_status;
    }
  }
  void router.push({
    path: "/teacher/queue",
    query,
  });
}

function exportCsv(): void {
  if (!stats.value) return;
  const header = [
    "学生姓名",
    "学号",
    "当前状态",
    "提交次数",
    "最新版本号",
    "测试通过",
    "AI初审分",
    "教师终审分",
    "最近提交时间",
    "终审时间",
  ];
  const lines: string[] = [header.map(escapeCsvCell).join(",")];
  for (const stu of stats.value.students) {
    const testText =
      stu.test_total_count != null && stu.test_passed_count != null
        ? `${stu.test_passed_count} / ${stu.test_total_count}`
        : "—";
    lines.push(
      [
        stu.display_name,
        stu.student_no ?? "",
        getStudentStatusBadge(stu.latest_status).label,
        stu.attempt_count,
        stu.latest_version_no ? `v${stu.latest_version_no}` : "",
        testText,
        stu.ai_score ?? "",
        stu.final_score ?? "",
        formatDateTime(stu.latest_submitted_at),
        formatDateTime(stu.reviewed_at),
      ]
        .map(escapeCsvCell)
        .join(",")
    );
  }

  downloadCsvFile(`\uFEFF${lines.join("\r\n")}`, `${stats.value.title}_学情成绩明细.csv`);
  ElMessage.success("成绩明细 CSV 已导出");
}

function openStudentReportDialog(row: StudentAssignmentStatRowDTO): void {
  if (!row.latest_submission_id) return;
  selectedStudentRow.value = row;
  reportDialogOpen.value = true;
}

watch(assignmentId, (nextId) => {
  if (nextId) {
    activeFilter.value = "all";
    searchKeyword.value = "";
    void fetchStats();
  }
});

onMounted(() => {
  void fetchStats();
});
</script>

<template>
  <div class="stats-page">
    <TeacherTopbar active-tab="assignments" />

    <main v-loading="loading" class="page-wrap">
      <div class="page-top">
        <div class="top-title-group">
          <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="goBackManage">
            ← 返回公开题管理
          </button>
          <h1 v-if="stats">{{ stats.title }}</h1>
          <h1 v-else>单题学情统计</h1>

          <template v-if="stats">
            <span class="ec-badge b-gray ec-mono">
              {{ formatLanguageLabel(stats.language) }}
            </span>
            <span v-if="stats.is_public_training" class="ec-badge b-green">
              日常训练 · AC / WA（免核验）
            </span>
            <span v-else class="ec-badge b-blue">
              AI 门槛 ≥ {{ stats.ai_pass_threshold }} 分
            </span>
          </template>
        </div>

        <div class="top-actions">
          <select
            v-if="stats?.classes && stats.classes.length > 0"
            v-model="selectedClassId"
            class="cls-filter-select"
            aria-label="按教学班级筛选学情"
          >
            <option value="">全部学生（不限班级）</option>
            <option v-for="c in stats.classes" :key="c.id" :value="c.id">
              {{ c.name }} ({{ c.class_code }})
            </option>
          </select>
          <button
            type="button"
            class="ec-btn ec-btn-ghost ec-btn-sm"
            :disabled="loading"
            @click="fetchStats"
          >
            <AppIcon name="refresh" :size="13" />
            刷新
          </button>
          <button
            type="button"
            class="ec-btn ec-btn-sm"
            :disabled="!stats"
            @click="exportCsv"
          >
            <AppIcon name="download" :size="13" />
            导出成绩表 (CSV)
          </button>
          <button
            type="button"
            class="ec-btn ec-btn-sm"
            :disabled="!stats"
            @click="editDrawerOpen = true"
          >
            编辑配置
          </button>
          <button
            v-if="!stats?.is_public_training"
            type="button"
            class="ec-btn ec-btn-primary ec-btn-sm"
            :disabled="!stats"
            @click="jumpToReviewQueue()"
          >
            去本题核验台 →
          </button>
        </div>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重试" @retry="fetchStats" />

      <template v-if="stats">
        <!-- ==================== 1. 四大核心指标卡 ==================== -->
        <div class="kpi-row">
          <div class="kpi-box">
            <div class="lbl">全班提交率</div>
            <div class="val">{{ formatPercent(stats.submission_rate) }}</div>
            <div class="sub">
              已提交 <strong>{{ stats.submitted_students }}</strong> / 全班
              {{ stats.total_students }} 人
            </div>
          </div>

          <div class="kpi-box">
            <div class="lbl">终审正确率</div>
            <div class="val green-val">{{ formatPercent(stats.correct_rate) }}</div>
            <div class="sub">
              已核定通过 <strong>{{ stats.correct_students }}</strong> 人
            </div>
          </div>

          <div class="kpi-box">
            <div class="lbl">AI 初审过关率</div>
            <div class="val blue-val">{{ formatPercent(stats.ai_pass_rate) }}</div>
            <div class="sub">
              达门槛 <strong>{{ stats.ai_passed_students }}</strong> 人（门槛
              {{ stats.ai_pass_threshold }} 分）
            </div>
          </div>

          <div class="kpi-box">
            <div class="lbl">通过均分与人均提交</div>
            <div class="val">
              {{
                stats.avg_correct_score !== null && stats.avg_correct_score !== undefined
                  ? `${stats.avg_correct_score.toFixed(1)} 分`
                  : "暂无"
              }}
            </div>
            <div class="sub">
              参评人均提交
              <strong>{{ stats.avg_attempts_per_participant.toFixed(1) }}</strong> 次
            </div>
          </div>
        </div>

        <!-- ==================== 2. 全班状态分布彩色进度条 ==================== -->
        <div class="dist-card">
          <div class="dist-top">
            <strong>全班最新状态分布（点击色块或图例可联动筛选下方名单）</strong>
            <div class="dist-legend">
              <button
                v-for="seg in distributionSegments"
                :key="seg.key"
                type="button"
                class="legend-btn"
                :class="{ active: activeFilter === seg.key }"
                @click="handleSegmentClick(seg.key)"
              >
                <span class="dot" :style="{ background: seg.color }"></span>
                <span>{{ seg.label }} {{ seg.count }}</span>
              </button>
            </div>
          </div>

          <div class="dist-track">
            <div
              v-for="seg in distributionSegments"
              :key="`bar-${seg.key}`"
              class="dist-seg"
              :style="{
                width: `${seg.percent}%`,
                background: seg.color,
              }"
              :title="`${seg.label}：${seg.count} 人（点击筛选）`"
              @click="handleSegmentClick(seg.key)"
            ></div>
          </div>
        </div>

        <!-- ==================== 3. 高频失败用例 Top 3 ==================== -->
        <div class="failed-top-card">
          <div class="ft-header">
            <strong>高频失败测试用例 Top 3（辅助课堂共性薄弱点讲评）</strong>
            <span class="ft-hint">按全班最新提交沙箱跑测失败率降序统计</span>
          </div>

          <div v-if="stats.top_failed_cases.length === 0" class="ft-empty">
            <AppIcon name="check" :size="14" />
            当前暂无失败测试用例记录（尚未产生失败跑测或全员一次通过）。
          </div>

          <div v-else class="ft-grid">
            <div
              v-for="(fc, idx) in stats.top_failed_cases"
              :key="fc.case_id"
              class="ft-item"
            >
              <div class="ft-item-top">
                <div class="ft-name-wrap">
                  <span class="rank-tag">Top {{ idx + 1 }}</span>
                  <strong>{{ fc.name || fc.case_id }}</strong>
                  <code v-if="fc.name">{{ fc.case_id }}</code>
                </div>

                <span class="ec-badge" :class="fc.is_public ? 'b-gray' : 'b-blue'">
                  <AppIcon v-if="!fc.is_public" name="lock" :size="12" />
                  {{ fc.is_public ? "公开示例" : "隐藏测试点" }}
                </span>
              </div>

              <div class="ft-metrics">
                <span>
                  失败 <strong>{{ fc.fail_count }}</strong> / 参评
                  {{ fc.evaluated_count }} 人次
                </span>
                <strong class="fail-rate-num">
                  失败率 {{ formatPercent(fc.fail_rate) }}
                </strong>
              </div>

              <div class="fail-bar-bg">
                <div
                  class="fail-bar-fill"
                  :style="{
                    width: `${Math.min(100, Math.max(0, fc.fail_rate * 100))}%`,
                  }"
                ></div>
              </div>
            </div>
          </div>
        </div>

        <!-- ==================== 4. 全班学生提交明细表格 ==================== -->
        <div class="ec-filter-bar stats-filter-bar">
          <div class="ec-pills">
            <button
              v-for="pill in filterPills"
              :key="pill.key"
              type="button"
              class="ec-pill"
              :class="{ active: activeFilter === pill.key }"
              @click="activeFilter = pill.key"
            >
              {{ pill.label }}
            </button>
          </div>

          <div class="ec-search-wrap">
            <AppIcon name="search" :size="14" class="ec-search-ico" />
            <input
              v-model="searchKeyword"
              class="ec-search-inp"
              type="text"
              placeholder="搜索学生姓名或学号..."
            />
          </div>
        </div>

        <div class="ec-table-card">
          <table class="ec-table stats-tbl">
            <thead>
              <tr>
                <th>学生姓名 / 学号</th>
                <th style="width: 136px">最新状态</th>
                <th
                  class="sortable"
                  style="width: 120px"
                  @click="toggleSort('attempts')"
                >
                  提交次数 <AppIcon name="arrow-up-down" :size="12" />
                </th>
                <th style="width: 112px">测试通过</th>
                <th class="sortable" style="width: 148px" @click="toggleSort('score')">
                  初审分 / 终审分 <AppIcon name="arrow-up-down" :size="12" />
                </th>
                <th style="width: 146px">最近提交时间</th>
                <th style="width: 190px; text-align: right">操作</th>
              </tr>
            </thead>

            <tbody>
              <tr v-if="pagedStudents.length === 0">
                <td colspan="7" class="ec-empty-td">没有找到符合筛选条件的学生记录</td>
              </tr>

              <tr v-for="row in pagedStudents" :key="row.student_id">
                <td>
                  <strong>{{ row.display_name }}</strong>
                  <span v-if="row.student_no" class="stu-no">{{ row.student_no }}</span>
                </td>

                <td>
                  <span
                    class="ec-badge"
                    :class="getStudentStatusBadge(row.latest_status).badgeClass"
                  >
                    <AppIcon :name="getStudentStatusBadge(row.latest_status).icon" :size="12" />
                    {{ getStudentStatusBadge(row.latest_status).label }}
                  </span>
                </td>

                <td class="num-cell">
                  <template v-if="row.attempt_count > 0">
                    {{ row.attempt_count }} 次
                    <span v-if="row.latest_version_no" class="ver-pill">
                      v{{ row.latest_version_no }}
                    </span>
                  </template>
                  <span v-else class="muted-dash">—</span>
                </td>

                <td class="num-cell">
                  <span
                    v-if="
                      row.test_passed_count !== null &&
                      row.test_passed_count !== undefined &&
                      row.test_total_count !== null &&
                      row.test_total_count !== undefined
                    "
                    :class="{
                      'pass-all':
                        row.test_passed_count === row.test_total_count &&
                        row.test_total_count > 0,
                      'pass-partial': row.test_passed_count < row.test_total_count,
                    }"
                  >
                    {{ row.test_passed_count }} / {{ row.test_total_count }}
                  </span>
                  <span v-else class="muted-dash">—</span>
                </td>

                <td class="num-cell">
                  <span>{{ row.ai_score ?? "—" }}</span>
                  <span class="slash-sep">/</span>
                  <strong :class="{ 'final-green': row.final_score != null }">
                    {{ row.final_score ?? "—" }}
                  </strong>
                </td>

                <td class="time-cell">
                  {{ formatShortDateTime(row.latest_submitted_at) }}
                </td>

                <td class="action-td">
                  <div v-if="row.latest_submission_id" class="stats-row-actions">
                    <button
                      v-if="row.latest_status === 'pending_teacher'"
                      type="button"
                      class="ec-btn ec-btn-primary ec-btn-sm"
                      @click="jumpToReviewQueue(row)"
                    >
                      去核验
                    </button>
                    <button
                      v-else-if="
                        row.latest_status === 'correct' ||
                        row.latest_status === 'returned'
                      "
                      type="button"
                      class="ec-btn ec-btn-ghost ec-btn-sm"
                      @click="jumpToReviewQueue(row)"
                    >
                      定位
                    </button>
                    <button
                      type="button"
                      class="ec-btn ec-btn-sm"
                      @click="openStudentReportDialog(row)"
                    >
                      报告
                    </button>
                  </div>
                  <span v-else class="muted-dash">—</span>
                </td>
              </tr>
            </tbody>
          </table>

          <SimplePagerBar
            v-model:page="studentPage"
            :page-size="STATS_PAGE_SIZE"
            :total="filteredStudents.length"
            unit-label="名学生"
          />
        </div>
      </template>
    </main>

    <!-- 编辑本题抽屉 -->
    <AssignmentFormDrawer
      v-model="editDrawerOpen"
      :editing-assignment-id="assignmentId || null"
      @saved="fetchStats"
    />

    <!-- 学生提交报告详情查阅弹窗 -->
    <StudentReportPreviewDialog
      v-model="reportDialogOpen"
      :student-row="selectedStudentRow"
      @jump-queue="jumpToReviewQueue"
    />
  </div>
</template>

<style scoped>
.stats-page {
  min-height: 100vh;
  background: transparent;
}

.page-wrap {
  max-width: 1180px;
  margin: 0 auto;
  padding: 26px 24px 64px;
}

.page-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 20px;
  flex-wrap: wrap;
}

.top-title-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.top-title-group h1 {
  margin: 0;
  font-size: 21px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.02em;
}

.top-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* KPI 卡片 */
.kpi-row {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 14px;
  margin-bottom: 16px;
}

.kpi-box {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 13px;
  padding: 17px 18px;
  box-shadow: var(--shadow-card);
  transition: transform 0.14s ease, box-shadow 0.14s ease;
}

.kpi-box:hover {
  transform: translateY(-1px);
  box-shadow: var(--shadow-md);
}

.kpi-box .lbl {
  font-size: 12.2px;
  color: var(--muted);
  font-weight: 600;
  margin-bottom: 6px;
}

.kpi-box .val {
  font-size: 26px;
  font-weight: 800;
  color: var(--text);
  letter-spacing: -0.025em;
  line-height: 1.15;
  font-variant-numeric: tabular-nums;
}

.kpi-box .val.green-val {
  color: var(--green-text);
}

.kpi-box .val.blue-val {
  color: var(--primary);
}

.kpi-box .sub {
  font-size: 12px;
  color: var(--muted);
  margin-top: 6px;
}

.kpi-box .sub strong {
  color: var(--text-2);
}

/* 状态分布条 */
.dist-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 13px;
  padding: 15px 18px;
  margin-bottom: 16px;
  box-shadow: var(--shadow-card);
}

.dist-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 11px;
  font-size: 12.8px;
}

.dist-legend {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.legend-btn {
  border: 1px solid transparent;
  background: transparent;
  padding: 3px 8px;
  border-radius: 7px;
  font-size: 12.2px;
  color: var(--text-2);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: all 0.14s ease;
}

.legend-btn:hover,
.legend-btn.active {
  background: var(--subtle);
  border-color: var(--border-strong);
  color: var(--text);
  font-weight: 600;
}

.dot {
  width: 9px;
  height: 9px;
  border-radius: 3px;
}

.dist-track {
  height: 12px;
  border-radius: 99px;
  overflow: hidden;
  display: flex;
  background: var(--subtle);
}

.dist-seg {
  height: 100%;
  cursor: pointer;
  transition: opacity 0.15s ease;
}

.dist-seg:hover {
  opacity: 0.82;
}

/* 高频失败用例 Top 3 */
.failed-top-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 13px;
  padding: 16px 18px;
  margin-bottom: 18px;
  box-shadow: var(--shadow-card);
}

.ft-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
  font-size: 13.2px;
  flex-wrap: wrap;
}

.ft-hint {
  font-size: 12px;
  color: var(--muted);
}

.ft-empty {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 11px 14px;
  background: var(--green-soft);
  border: 1px solid var(--green-border);
  border-radius: 9px;
  font-size: 12.6px;
  color: var(--green-text);
  font-weight: 600;
}

.ft-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
}

.stats-row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: nowrap;
  white-space: nowrap;
  gap: 6px;
}

.ft-item {
  border: 1px solid rgba(239, 68, 68, 0.18);
  background: linear-gradient(180deg, #fffcfc 0%, #fff7f7 100%);
  border-radius: 11px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ft-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.ft-name-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  min-width: 0;
  flex-wrap: wrap;
}

.rank-tag {
  background: var(--red-soft);
  border: 1px solid rgba(239, 68, 68, 0.22);
  color: var(--red-text);
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6.5px;
  border-radius: 5px;
  font-family: var(--mono);
}

.ft-metrics {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.2px;
  color: var(--text-2);
}

.fail-rate-num {
  color: var(--red-text);
  font-variant-numeric: tabular-nums;
}

.fail-bar-bg {
  height: 6px;
  border-radius: 99px;
  background: rgba(239, 68, 68, 0.14);
  overflow: hidden;
}

.fail-bar-fill {
  height: 100%;
  background: linear-gradient(90deg, #f87171 0%, #ef4444 100%);
  border-radius: 99px;
}

.stats-filter-bar {
  --ec-search-w: 256px;
}

.stats-tbl {
  --ec-tbl-fs: 13.5px;
  --ec-td-py: 13px;
}

.stats-tbl th.sortable {
  cursor: pointer;
  user-select: none;
}

.stats-tbl th.sortable:hover {
  color: var(--primary);
}

.stu-no {
  color: var(--muted);
  font-size: 12.2px;
  margin-left: 6px;
  font-family: var(--mono);
}

.num-cell {
  font-variant-numeric: tabular-nums;
}

.ver-pill {
  margin-left: 4px;
  font-family: var(--mono);
  font-size: 11px;
  color: var(--primary);
  background: var(--primary-soft);
  padding: 1px 6px;
  border-radius: 5px;
}

.pass-all {
  color: var(--green-text);
  font-weight: 600;
}

.pass-partial {
  color: var(--red-text);
  font-weight: 600;
}

.slash-sep {
  margin: 0 5px;
  color: var(--muted);
}

.final-green {
  color: var(--green-text);
}

.time-cell {
  color: var(--muted);
  font-size: 12.4px;
  font-variant-numeric: tabular-nums;
}

.muted-dash {
  color: var(--muted);
}

.action-td {
  text-align: right;
}

@media (max-width: 980px) {
  .kpi-row {
    grid-template-columns: 1fr 1fr;
  }
  .ft-grid {
    grid-template-columns: 1fr;
  }
}
.cls-filter-select {
  height: 30px;
  padding: 0 9px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: var(--surface);
  color: var(--text);
  font-size: 12.4px;
}
</style>
