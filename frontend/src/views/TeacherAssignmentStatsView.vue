<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  HIDDEN_CASE_REDACTED,
  type CaseExecutionResult,
  type SandboxRunResult,
  type StudentAssignmentStatRowDTO,
  type StudentAssignmentViewStatus,
  type TeacherAssignmentStatsResponse,
  type TeacherReviewReportDetailResponse,
} from "@/types/api";
import {
  getTeacherAssignmentStatsApi,
  getTeacherSubmissionReportApi,
} from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { MonacoAnnotationBridge } from "@/components/editor/MonacoAnnotationBridge";
import AssignmentFormDrawer from "@/components/teacher/AssignmentFormDrawer.vue";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import AppIcon from "@/components/AppIcon.vue";
import {
  formatDateTime,
  formatJsonValue,
  formatLanguageLabel,
  formatPercent,
  formatShortDateTime,
  getStudentStatusBadge,
} from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";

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

const activeFilter = ref<StatsFilterKey>("all");
const searchKeyword = ref<string>("");
const sortField = ref<SortField>(null);
const sortAsc = ref<boolean>(false);

// 编辑配置抽屉
const editDrawerOpen = ref<boolean>(false);

// 学生单份提交报告查阅弹窗
const reportDialogOpen = ref<boolean>(false);
const reportLoading = ref<boolean>(false);
const reportError = ref<string>("");
const selectedStudentRow = ref<StudentAssignmentStatRowDTO | null>(null);
const activeReport = ref<TeacherReviewReportDetailResponse | null>(null);
const previewEditorHostRef = ref<HTMLDivElement | null>(null);
let previewEditorBridge: MonacoAnnotationBridge | null = null;
let previewSeq = 0;
let isUnmounted = false;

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
      color: "#2563eb",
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

const previewCases = computed<CaseExecutionResult[]>(() => {
  const raw = (activeReport.value?.tool_evidence as Record<string, unknown> | undefined)?.[
    "tests"
  ];
  if (
    raw &&
    typeof raw === "object" &&
    Array.isArray((raw as SandboxRunResult).case_results)
  ) {
    return (raw as SandboxRunResult).case_results;
  }
  return [];
});

const safeReportSummaryHtml = computed<string>(() =>
  renderSafeMarkdown(activeReport.value?.summary_markdown ?? "")
);

async function fetchStats(): Promise<void> {
  if (!assignmentId.value) return;
  loading.value = true;
  errorMsg.value = "";
  try {
    stats.value = await getTeacherAssignmentStatsApi(assignmentId.value);
  } catch (err: unknown) {
    errorMsg.value =
      err instanceof ApiHttpError ? err.detail : "加载单题学情统计数据失败，请稍后再试";
  } finally {
    loading.value = false;
  }
}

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
  const escapeCsvCell = (val: string | number | null | undefined): string => {
    const str = val === null || val === undefined ? "" : String(val);
    if (str.includes(",") || str.includes('"') || str.includes("\n")) {
      return `"${str.replace(/"/g, '""')}"`;
    }
    return str;
  };

  const lines: string[] = [header.join(",")];
  for (const stu of stats.value.students) {
    const testText =
      stu.test_total_count != null && stu.test_passed_count != null
        ? `${stu.test_passed_count}/${stu.test_total_count}`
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

  const blob = new Blob([`\uFEFF${lines.join("\r\n")}`], {
    type: "text/csv;charset=utf-8;",
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${stats.value.title}_学情成绩明细.csv`;
  link.click();
  URL.revokeObjectURL(url);
  ElMessage.success("成绩明细 CSV 已导出");
}

function disposePreviewEditor(): void {
  previewSeq += 1;
  if (previewEditorBridge) {
    previewEditorBridge.dispose();
    previewEditorBridge = null;
  }
}

async function openStudentReportDialog(row: StudentAssignmentStatRowDTO): Promise<void> {
  if (!row.latest_submission_id) return;
  selectedStudentRow.value = row;
  reportDialogOpen.value = true;
  reportLoading.value = true;
  reportError.value = "";
  activeReport.value = null;
  disposePreviewEditor();

  const seq = ++previewSeq;
  try {
    const rep = await getTeacherSubmissionReportApi(row.latest_submission_id);
    if (seq !== previewSeq || !reportDialogOpen.value) return;
    activeReport.value = rep;

    await nextTick();
    const host = previewEditorHostRef.value;
    if (!host || seq !== previewSeq || !reportDialogOpen.value) return;

    const created = await MonacoAnnotationBridge.create(host, {
      initialCode: rep.source_code,
      language: rep.language,
      readOnly: true,
      theme: "vs-dark",
      fontSize: 13,
    });
    if (isUnmounted || seq !== previewSeq || !reportDialogOpen.value) {
      created.dispose();
      return;
    }
    if (previewEditorBridge) {
      previewEditorBridge.dispose();
    }
    previewEditorBridge = created;
    previewEditorBridge.syncAnnotations(rep.annotations);
  } catch (err: unknown) {
    if (seq !== previewSeq) return;
    reportError.value =
      err instanceof ApiHttpError ? err.detail : "读取该学生的评审报告失败，请重试";
  } finally {
    if (seq === previewSeq) {
      reportLoading.value = false;
    }
  }
}

function handleReportDialogClosed(): void {
  activeReport.value = null;
  reportError.value = "";
  disposePreviewEditor();
}

function revealPreviewLine(lineNo: number): void {
  previewEditorBridge?.revealLine(lineNo);
}

function formatPreviewCaseActual(c: CaseExecutionResult): string {
  if (!c.is_public && c.actual === HIDDEN_CASE_REDACTED) {
    return c.error ? c.error : "已按沙箱安全基线脱敏";
  }
  if (c.actual !== undefined && c.actual !== null) {
    return formatJsonValue(c.actual);
  }
  return c.error || "—";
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

onBeforeUnmount(() => {
  isUnmounted = true;
  disposePreviewEditor();
});
</script>

<template>
  <div class="stats-page">
    <TeacherTopbar active-tab="assignments">
      <template #actions>
        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          :disabled="loading"
          @click="fetchStats"
        >
          刷新统计
        </button>
      </template>
    </TeacherTopbar>

    <main v-loading="loading" class="page-wrap">
      <div class="page-top">
        <div class="top-title-group">
          <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="goBackManage">
            ← 返回作业管理
          </button>
          <h1 v-if="stats">{{ stats.title }}</h1>
          <h1 v-else>单题学情统计</h1>

          <template v-if="stats">
            <span class="ec-badge b-gray ec-mono">
              {{ formatLanguageLabel(stats.language) }}
            </span>
            <span class="ec-badge b-blue">
              AI 门槛 ≥ {{ stats.ai_pass_threshold }} 分
            </span>
          </template>
        </div>

        <div class="top-actions">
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
            type="button"
            class="ec-btn ec-btn-primary ec-btn-sm"
            :disabled="!stats"
            @click="jumpToReviewQueue()"
          >
            去本题核验台 →
          </button>
        </div>
      </div>

      <div v-if="errorMsg" class="err-banner">
        <span>{{ errorMsg }}</span>
        <button type="button" class="ec-btn ec-btn-sm" @click="fetchStats">重试</button>
      </div>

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
        <div class="filter-bar">
          <div class="pills">
            <button
              v-for="pill in filterPills"
              :key="pill.key"
              type="button"
              class="pill"
              :class="{ active: activeFilter === pill.key }"
              @click="activeFilter = pill.key"
            >
              {{ pill.label }}
            </button>
          </div>

          <div class="search-wrap">
            <AppIcon name="search" :size="14" class="search-ico" />
            <input
              v-model="searchKeyword"
              class="search-inp"
              type="text"
              placeholder="搜索学生姓名或学号..."
            />
          </div>
        </div>

        <div class="card-table">
          <table class="clean-tbl">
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
              <tr v-if="filteredStudents.length === 0">
                <td colspan="7" class="empty-td">没有找到符合筛选条件的学生记录</td>
              </tr>

              <tr v-for="row in filteredStudents" :key="row.student_id">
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
                  <div v-if="row.latest_submission_id" class="row-actions">
                    <button
                      v-if="row.latest_status === 'pending_teacher'"
                      type="button"
                      class="ec-btn ec-btn-primary ec-btn-sm"
                      @click="jumpToReviewQueue(row)"
                    >
                      去核验 →
                    </button>
                    <button
                      type="button"
                      class="ec-btn ec-btn-sm"
                      @click="openStudentReportDialog(row)"
                    >
                      查看报告
                    </button>
                    <button
                      v-if="
                        row.latest_status === 'correct' ||
                        row.latest_status === 'returned'
                      "
                      type="button"
                      class="ec-btn ec-btn-ghost ec-btn-sm"
                      @click="jumpToReviewQueue(row)"
                    >
                      核验台定位
                    </button>
                  </div>
                  <span v-else class="muted-dash">—</span>
                </td>
              </tr>
            </tbody>
          </table>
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
    <el-dialog
      v-model="reportDialogOpen"
      width="980px"
      top="5vh"
      append-to-body
      @closed="handleReportDialogClosed"
    >
      <template #header>
        <div class="rep-dialog-head">
          <div class="rep-head-left">
            <strong>
              {{ selectedStudentRow?.display_name || "学生提交" }}
              <span v-if="selectedStudentRow?.student_no" class="stu-no">
                （{{ selectedStudentRow.student_no }}）
              </span>
            </strong>
            <span v-if="activeReport" class="ec-badge b-gray ec-mono">
              {{ formatLanguageLabel(activeReport.language) }} · v{{
                activeReport.version_no
              }}
            </span>
            <span
              v-if="activeReport"
              class="ec-badge"
              :class="getStudentStatusBadge(activeReport.status).badgeClass"
            >
              <AppIcon :name="getStudentStatusBadge(activeReport.status).icon" :size="12" />
              {{ getStudentStatusBadge(activeReport.status).label }}
            </span>
          </div>

          <button
            v-if="
              selectedStudentRow?.latest_submission_id &&
              (selectedStudentRow.latest_status === 'pending_teacher' ||
                selectedStudentRow.latest_status === 'correct' ||
                selectedStudentRow.latest_status === 'returned')
            "
            type="button"
            class="ec-btn ec-btn-primary ec-btn-sm"
            @click="
              reportDialogOpen = false;
              jumpToReviewQueue(selectedStudentRow ?? undefined);
            "
          >
            {{
              selectedStudentRow.latest_status === "pending_teacher"
                ? "前往核验台处理 →"
                : "核验台定位 →"
            }}
          </button>
        </div>
      </template>

      <div v-loading="reportLoading" class="rep-dialog-body">
        <div v-if="reportError" class="err-banner">{{ reportError }}</div>

        <div v-if="activeReport" class="rep-split">
          <div class="rep-code-box">
            <div ref="previewEditorHostRef" class="rep-monaco-host"></div>
          </div>

          <div class="rep-detail-box">
            <div class="rep-score-banner">
              <div>
                <div class="rs-lbl">AI 初审得分 / 终审核定分</div>
                <div class="rs-sub">
                  公开 {{ activeReport.public_passed_count }}/{{
                    activeReport.public_total_count
                  }}
                  · 隐藏 {{ activeReport.hidden_passed_count }}/{{
                    activeReport.hidden_total_count
                  }}
                </div>
              </div>
              <div class="rs-nums">
                <span class="ai-n">AI {{ activeReport.ai_score }}</span>
                <span
                  v-if="activeReport.teacher_review?.final_score != null"
                  class="fin-n"
                >
                  终审 {{ activeReport.teacher_review.final_score }}
                </span>
              </div>
            </div>

            <div
              v-if="activeReport.teacher_review"
              class="rep-teacher-comment"
            >
              <strong>教师终审意见：</strong>{{
                activeReport.teacher_review.teacher_comment || "审核通过"
              }}
            </div>

            <div
              v-if="activeReport.summary_markdown"
              class="rep-summary ec-markdown-prose"
              v-html="safeReportSummaryHtml"
            ></div>

            <div v-if="activeReport.annotations.length > 0" class="rep-ann-list">
              <div class="mini-sec-title">
                AI 行级批注（点击定位左侧代码行）
              </div>
              <div
                v-for="ann in activeReport.annotations"
                :key="ann.annotation_id"
                class="mini-ann-card"
                @click="revealPreviewLine(ann.line_start)"
              >
                <div class="mac-top">
                  <strong>第 {{ ann.line_start }} 行 · {{ ann.title }}</strong>
                  <span class="jump-txt">定位 →</span>
                </div>
                <div class="mac-desc">{{ ann.diagnosis }}</div>
              </div>
            </div>

            <div v-if="previewCases.length > 0" class="rep-case-list">
              <div class="mini-sec-title">沙箱全量测试用例结果</div>
              <div
                v-for="c in previewCases"
                :key="c.case_id"
                class="mini-case-row"
                :class="{ failed: !c.passed }"
              >
                <div class="mcr-top">
                  <span>
                    <strong>{{ c.case_id }}</strong>
                    ({{ c.is_public ? "公开" : "隐藏" }})
                  </span>
                  <span class="ec-badge" :class="c.passed ? 'b-green' : 'b-red'">
                    <AppIcon :name="c.passed ? 'check' : 'x'" :size="12" />
                    {{ c.passed ? "通过" : "失败" }}
                  </span>
                </div>
                <div class="mcr-io ec-mono">
                  输入：{{ formatJsonValue(c.input) }} | 期望：{{ formatJsonValue(c.expected) }} | 实际：{{
                    formatPreviewCaseActual(c)
                  }}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </el-dialog>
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

.err-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 15px;
  margin-bottom: 14px;
  border-radius: 10px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 13px;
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
  padding: 13px 14px;
  background: #fafbfd;
  border: 1px solid var(--border-subtle);
  border-radius: 9px;
  font-size: 12.8px;
  color: var(--text-2);
}

.ft-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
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

/* 筛选与表格 */
.filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 13px;
  flex-wrap: wrap;
}

.pills {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  box-shadow: var(--shadow-xs);
  flex-wrap: wrap;
}

.pill {
  border: none;
  background: transparent;
  color: var(--text-2);
  padding: 5px 12px;
  border-radius: 7px;
  font-size: 12.6px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.14s ease;
}

.pill:hover {
  background: var(--subtle);
  color: var(--text);
}

.pill.active {
  background: var(--ink-ribbon);
  color: #fffdf9;
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.search-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.search-ico {
  position: absolute;
  left: 11px;
  color: var(--muted);
  pointer-events: none;
}

.search-inp {
  height: 36px;
  width: 256px;
  padding: 0 13px 0 33px;
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  background: var(--surface);
  font-size: 13px;
  color: var(--text);
  box-shadow: var(--shadow-xs);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.search-inp:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(108, 97, 138, 0.16);
}

.card-table {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  overflow-x: auto;
  box-shadow: var(--shadow-card);
}

.clean-tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: 13.5px;
}

.clean-tbl th {
  text-align: left;
  padding: 12px 16px;
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
  background: var(--subtle-2);
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}

.clean-tbl th.sortable {
  cursor: pointer;
  user-select: none;
}

.clean-tbl th.sortable:hover {
  color: var(--primary);
}

.clean-tbl td {
  padding: 13px 16px;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: middle;
}

.clean-tbl tr:last-child td {
  border-bottom: none;
}

.clean-tbl tbody tr {
  transition: background-color 0.12s ease;
}

.clean-tbl tbody tr:hover {
  background: #f8f4fc;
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

.row-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.empty-td {
  text-align: center;
  padding: 44px 16px !important;
  color: var(--muted);
}

/* 报告查阅弹窗 */
.rep-dialog-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-right: 26px;
  flex-wrap: wrap;
}

.rep-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.rep-dialog-body {
  min-height: 440px;
}

.rep-split {
  display: grid;
  grid-template-columns: 1.25fr 1fr;
  gap: 14px;
  height: 64vh;
  min-height: 420px;
}

.rep-code-box {
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--ed-border);
  background: var(--ed-bg);
}

.rep-monaco-host {
  width: 100%;
  height: 100%;
}

.rep-detail-box {
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 11px;
  padding-right: 4px;
}

.rep-score-banner {
  background: linear-gradient(135deg, var(--subtle-2) 0%, var(--primary-soft) 100%);
  border: 1px solid var(--primary-border);
  border-radius: 10px;
  padding: 11px 13px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.rs-lbl {
  font-size: 12.8px;
  font-weight: 700;
}

.rs-sub {
  font-size: 11.8px;
  color: var(--muted);
}

.rs-nums {
  display: flex;
  align-items: center;
  gap: 9px;
  font-weight: 700;
}

.ai-n {
  color: var(--primary);
}

.fin-n {
  color: var(--green-text);
}

.rep-teacher-comment {
  background: var(--amber-soft);
  border: 1px solid var(--amber-border);
  border-radius: 9px;
  padding: 10px 12px;
  font-size: 12.6px;
  color: #78350f;
}

.rep-summary {
  background: #fafbfd;
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 11px 13px;
  font-size: 12.8px;
}

.mini-sec-title {
  font-size: 12.2px;
  font-weight: 700;
  color: var(--muted);
  margin-bottom: 4px;
}

.rep-ann-list,
.rep-case-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.mini-ann-card {
  border: 1px solid var(--border);
  border-left: 3px solid var(--primary);
  border-radius: 8px;
  padding: 9px 11px;
  font-size: 12.4px;
  cursor: pointer;
  transition: background-color 0.14s, border-color 0.14s;
}

.mini-ann-card:hover {
  background: var(--primary-soft);
  border-color: var(--primary);
}

.mac-top {
  display: flex;
  justify-content: space-between;
  margin-bottom: 3px;
}

.jump-txt {
  color: var(--primary);
  font-size: 11.6px;
  font-weight: 600;
}

.mac-desc {
  color: var(--text-2);
}

.mini-case-row {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 11px;
  font-size: 12.2px;
}

.mini-case-row.failed {
  border-color: var(--red-border);
  background: #fffbfb;
}

.mcr-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 3px;
}

.mcr-io {
  font-size: 11.6px;
  color: var(--text-2);
  word-break: break-all;
}

@media (max-width: 980px) {
  .kpi-row {
    grid-template-columns: 1fr 1fr;
  }
  .ft-grid {
    grid-template-columns: 1fr;
  }
  .rep-split {
    grid-template-columns: 1fr;
    height: auto;
  }
  .rep-code-box {
    height: 300px;
  }
}
</style>
