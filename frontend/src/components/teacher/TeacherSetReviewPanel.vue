<script setup lang="ts">
import { computed, onMounted, ref, shallowRef, watch } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import type {
  AssignmentLanguage,
  ClassListItemResponse,
  SetSubmissionStatus,
  TeacherAssignmentDetailResponse,
  TeacherQueueItemDTO,
  TeacherReviewReportDetailResponse,
  TeacherSetListItemResponse,
  TeacherSetReviewDetailResponse,
  TeacherSetReviewItemDetailDTO,
  TeacherSetReviewQueueItemDTO,
} from "@/types/api";
import {
  getTeacherAssignmentDetailApi,
  getTeacherSetReviewDetailApi,
  getTeacherSetReviewQueueApi,
  getTeacherSubmissionReportApi,
  listTeacherClassesApi,
  listTeacherSetsApi,
  submitTeacherSetReviewDecisionApi,
} from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { formatShortDateTime, getSetStatusBadge } from "@/utils/format";
import AppIcon from "@/components/AppIcon.vue";
import ReviewWorkspacePanel from "@/components/teacher/ReviewWorkspacePanel.vue";
import VersionDiffModal from "@/components/VersionDiffModal.vue";

type SetQueueTab = "pending_teacher" | "correct" | "returned";

withDefaults(
  defineProps<{
    singlePendingCount?: number;
  }>(),
  {
    singlePendingCount: 0,
  }
);

const emit = defineEmits<{
  (e: "pending-count-change", count: number): void;
  (e: "switch-mode", mode: "single" | "sets"): void;
}>();

const route = useRoute();

const classes = ref<ClassListItemResponse[]>([]);
const sets = ref<TeacherSetListItemResponse[]>([]);
const selectedClassId = ref<string>(
  typeof route.query.class_id === "string" ? route.query.class_id : ""
);
const selectedSetId = ref<string>(
  typeof route.query.set_id === "string" ? route.query.set_id : ""
);
const activeStatus = ref<SetQueueTab>("pending_teacher");
const searchKeyword = ref<string>("");

const loadingQueue = ref<boolean>(false);
const queueError = ref<string>("");
const queueItems = ref<TeacherSetReviewQueueItemDTO[]>([]);
const pendingTotalCount = ref<number>(0);
const selectedSetSubmissionId = ref<string | null>(
  typeof route.query.set_submission_id === "string" ? route.query.set_submission_id : null
);

const loadingDetail = ref<boolean>(false);
const detailError = ref<string>("");
const activeSetDetail = ref<TeacherSetReviewDetailResponse | null>(null);
const activeProblemIndex = ref<number>(0);

// 选中题目的代码/报告加载
const loadingReport = ref<boolean>(false);
const reportError = ref<string>("");
const activeReport = ref<TeacherReviewReportDetailResponse | null>(null);
const activeAssignmentDetail = shallowRef<TeacherAssignmentDetailResponse | null>(null);
const asgDetailCache = new Map<string, TeacherAssignmentDetailResponse>();
let reportSeq = 0;

// 整套终审打分状态
const itemScoreInputs = ref<Record<string, number | string>>({});
const teacherComment = ref<string>("");
const submittingDecision = ref<boolean>(false);

// 打回修改弹窗（支持勾选需要学生重做的具体题目）
const returnDialogOpen = ref<boolean>(false);
const returnRevisionIds = ref<string[]>([]);
const returnComment = ref<string>("");

// 版本 Diff 弹窗
const diffModalOpen = ref<boolean>(false);
const diffBaseId = ref<string | null>(null);
const diffTargetId = ref<string | null>(null);
const diffLanguage = ref<AssignmentLanguage>("python");
const diffTitle = ref<string>("代码历史版本差异对比");
const diffTheme = ref<"vs-dark" | "vs">("vs-dark");

const STATUS_TABS: readonly { key: SetQueueTab; label: string }[] = [
  { key: "pending_teacher", label: "待终审" },
  { key: "correct", label: "已通过" },
  { key: "returned", label: "已退回" },
];

const displayedQueue = computed<TeacherSetReviewQueueItemDTO[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase();
  if (!kw) return queueItems.value;
  return queueItems.value.filter(
    (it) =>
      it.student_display_name.toLowerCase().includes(kw) ||
      (it.student_no ?? "").toLowerCase().includes(kw) ||
      it.set_title.toLowerCase().includes(kw)
  );
});

const activeSetItem = computed<TeacherSetReviewItemDetailDTO | null>(() => {
  const list = activeSetDetail.value?.items ?? [];
  return list[activeProblemIndex.value] ?? list[0] ?? null;
});

const projectedFinalWeightedScore = computed<number>(() => {
  const det = activeSetDetail.value;
  if (!det || det.items.length === 0) return 0;
  let total = 0;
  for (const it of det.items) {
    const sc = Number(itemScoreInputs.value[it.assignment_id] ?? it.ai_score);
    const clamped = Number.isFinite(sc) ? Math.max(0, Math.min(it.max_score, sc)) : 0;
    total += (clamped / it.max_score) * it.weight_percent;
  }
  return Math.round(Math.min(100, Math.max(0, total)) * 100) / 100;
});

// 适配 ReviewWorkspacePanel 的 queueItem 接口
const adaptedWorkspaceQueueItem = computed<TeacherQueueItemDTO | null>(() => {
  const det = activeSetDetail.value;
  const item = activeSetItem.value;
  if (!det || !item || !item.submission_id) return null;
  return {
    submission_id: item.submission_id,
    assignment_id: item.assignment_id,
    assignment_title: `[权重 ${item.weight_percent}%] ${item.title}`,
    language: item.language,
    ai_pass_threshold: item.ai_pass_threshold,
    student_id: det.student_id,
    student_display_name: det.student_display_name,
    student_no: det.student_no,
    version_no: item.version_no ?? 1,
    prev_submission_id: item.prev_submission_id,
    status: det.status === "correct" ? "correct" : "ai_passed",
    ai_score: item.ai_score,
    test_pass_rate: activeReport.value?.test_pass_rate ?? 1,
    public_passed_count: activeReport.value?.public_passed_count ?? 0,
    public_total_count: activeReport.value?.public_total_count ?? 0,
    hidden_passed_count: activeReport.value?.hidden_passed_count ?? 0,
    hidden_total_count: activeReport.value?.hidden_total_count ?? 0,
    is_degraded: activeReport.value?.is_degraded ?? false,
    guardrail_triggered: activeReport.value?.guardrail_audit?.l1_l2_triggered ?? false,
    final_score: item.final_score,
    teacher_comment: det.teacher_comment,
    submitted_at: det.submitted_at ?? new Date().toISOString(),
    reviewed_at: det.reviewed_at,
  };
});

async function loadFilterOptions(): Promise<void> {
  try {
    const [clsList, setList] = await Promise.all([
      listTeacherClassesApi(),
      listTeacherSetsApi(),
    ]);
    classes.value = clsList;
    sets.value = setList;
  } catch {
    // 筛选选项加载失败不阻塞主队列
  }
}

let queueSeq = 0;

function clearActiveSetSelection(): void {
  detailSeq += 1;
  reportSeq += 1;
  loadingDetail.value = false;
  loadingReport.value = false;
  detailError.value = "";
  reportError.value = "";
  selectedSetSubmissionId.value = null;
  activeSetDetail.value = null;
  activeReport.value = null;
  activeAssignmentDetail.value = null;
}

async function fetchQueue(preferId?: string | null): Promise<void> {
  const qSeq = ++queueSeq;
  loadingQueue.value = true;
  queueError.value = "";
  try {
    const res = await getTeacherSetReviewQueueApi({
      class_id: selectedClassId.value || undefined,
      set_id: selectedSetId.value || undefined,
      status: activeStatus.value as SetSubmissionStatus,
      page: 1,
      page_size: 50,
    });
    if (qSeq !== queueSeq) return;

    queueItems.value = res.items;
    pendingTotalCount.value = res.pending_total_count;
    emit("pending-count-change", res.pending_total_count);

    const visibleItems = displayedQueue.value;
    const target =
      preferId ??
      selectedSetSubmissionId.value ??
      (visibleItems.length > 0 ? visibleItems[0].set_submission_id : null);

    if (target && visibleItems.some((x) => x.set_submission_id === target)) {
      selectedSetSubmissionId.value = target;
      await loadSetDetail(target);
    } else if (visibleItems.length > 0) {
      selectedSetSubmissionId.value = visibleItems[0].set_submission_id;
      await loadSetDetail(visibleItems[0].set_submission_id);
    } else if (preferId) {
      // 从学情页直跳非当前 tab 的提交，直接加载详情
      selectedSetSubmissionId.value = preferId;
      await loadSetDetail(preferId);
    } else {
      clearActiveSetSelection();
    }
  } catch (err: unknown) {
    if (qSeq !== queueSeq) return;
    queueError.value = getApiErrorMessage(err, "加载套题待审队列失败");
  } finally {
    if (qSeq === queueSeq) {
      loadingQueue.value = false;
    }
  }
}

let detailSeq = 0;

async function loadSetDetail(setSubmissionId: string): Promise<void> {
  const seq = ++detailSeq;
  loadingDetail.value = true;
  detailError.value = "";
  try {
    const det = await getTeacherSetReviewDetailApi(setSubmissionId);
    if (seq !== detailSeq) return;
    activeSetDetail.value = det;
    activeProblemIndex.value = 0;

    const scoreMap: Record<string, number> = {};
    for (const it of det.items) {
      scoreMap[it.assignment_id] = it.final_score ?? it.ai_score;
    }
    itemScoreInputs.value = scoreMap;
    teacherComment.value = det.teacher_comment || "";

    if (det.items.length > 0) {
      await loadActiveProblemReport(det.items[0]);
    } else {
      activeReport.value = null;
    }
  } catch (err: unknown) {
    if (seq !== detailSeq) return;
    detailError.value = getApiErrorMessage(err, "加载整套作业详情失败");
    activeSetDetail.value = null;
  } finally {
    if (seq === detailSeq) {
      loadingDetail.value = false;
    }
  }
}

async function loadActiveProblemReport(item: TeacherSetReviewItemDetailDTO): Promise<void> {
  const seq = ++reportSeq;
  if (!item.submission_id) {
    loadingReport.value = false;
    reportError.value = "";
    activeReport.value = null;
    return;
  }
  loadingReport.value = true;
  reportError.value = "";
  try {
    const cachedAsg = asgDetailCache.get(item.assignment_id);
    const [rep, asgDet] = await Promise.all([
      getTeacherSubmissionReportApi(item.submission_id),
      cachedAsg ? Promise.resolve(cachedAsg) : getTeacherAssignmentDetailApi(item.assignment_id),
    ]);
    if (seq !== reportSeq) return;
    asgDetailCache.set(item.assignment_id, asgDet);
    activeAssignmentDetail.value = asgDet;
    activeReport.value = rep;
  } catch (err: unknown) {
    if (seq !== reportSeq) return;
    reportError.value = getApiErrorMessage(err, "加载本题代码与评审报告失败");
    activeReport.value = null;
  } finally {
    if (seq === reportSeq) {
      loadingReport.value = false;
    }
  }
}

function selectQueueItem(id: string): void {
  if (selectedSetSubmissionId.value === id && activeSetDetail.value) return;
  selectedSetSubmissionId.value = id;
  void loadSetDetail(id);
}

function selectProblemTab(idx: number): void {
  activeProblemIndex.value = idx;
  const target = activeSetDetail.value?.items[idx];
  if (target) {
    void loadActiveProblemReport(target);
  }
}

function resetScoresToAi(): void {
  if (!activeSetDetail.value) return;
  const next: Record<string, number> = {};
  for (const it of activeSetDetail.value.items) {
    next[it.assignment_id] = it.ai_score;
  }
  itemScoreInputs.value = next;
}

async function handleApproveSet(): Promise<void> {
  const det = activeSetDetail.value;
  if (!det || submittingDecision.value) return;

  // 严格前端边界与非空校验（H-10）：杜绝空串变 0 分或超上限裸露 422
  const itemScores: Array<{ assignment_id: string; final_score: number }> = [];
  for (let i = 0; i < det.items.length; i += 1) {
    const it = det.items[i];
    const raw = itemScoreInputs.value[it.assignment_id];
    const numVal =
      raw === undefined || raw === null
        ? it.ai_score
        : typeof raw === "string" && raw.trim() === ""
          ? Number.NaN
          : Number(raw);
    if (!Number.isFinite(numVal) || numVal < 0 || numVal > it.max_score) {
      ElMessage.warning(
        `题 ${i + 1}《${it.title}》的核定得分需在 0 ~ ${it.max_score} 分之间，请检查后重试`
      );
      return;
    }
    itemScores.push({
      assignment_id: it.assignment_id,
      final_score: numVal,
    });
  }

  submittingDecision.value = true;
  try {
    const res = await submitTeacherSetReviewDecisionApi(det.set_submission_id, {
      decision: "correct",
      item_scores: itemScores,
      teacher_comment: teacherComment.value.trim(),
    });
    ElMessage.success(
      `已核定通过 ${det.student_display_name} 的整组作业，最终加权总分 ${res.final_weighted_score?.toFixed(2) ?? "—"} 分`
    );
    selectedSetSubmissionId.value = null;
    await fetchQueue();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "提交整套终审通过失败"));
  } finally {
    submittingDecision.value = false;
  }
}

function openReturnDialog(): void {
  const det = activeSetDetail.value;
  if (!det) return;
  returnRevisionIds.value = activeSetItem.value ? [activeSetItem.value.assignment_id] : [];
  returnComment.value = teacherComment.value.trim();
  returnDialogOpen.value = true;
}

function toggleRevisionItem(asgId: string): void {
  const idx = returnRevisionIds.value.indexOf(asgId);
  if (idx >= 0) {
    returnRevisionIds.value.splice(idx, 1);
  } else {
    returnRevisionIds.value.push(asgId);
  }
}

async function handleConfirmReturn(): Promise<void> {
  const det = activeSetDetail.value;
  if (!det || submittingDecision.value) return;
  if (returnRevisionIds.value.length === 0) {
    ElMessage.warning("请至少勾选 1 道需要学生修改重做的题目");
    return;
  }
  if (!returnComment.value.trim()) {
    ElMessage.warning("请填写打回修改意见，以便学生明确改进方向");
    return;
  }
  submittingDecision.value = true;
  try {
    await submitTeacherSetReviewDecisionApi(det.set_submission_id, {
      decision: "returned",
      revision_assignment_ids: returnRevisionIds.value,
      teacher_comment: returnComment.value.trim(),
    });
    ElMessage.success(`已打回 ${det.student_display_name} 的整组作业修改重交`);
    returnDialogOpen.value = false;
    selectedSetSubmissionId.value = null;
    await fetchQueue();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "打回操作失败"));
  } finally {
    submittingDecision.value = false;
  }
}

function handleOpenDiff(payload: {
  baseId: string;
  targetId: string;
  language: AssignmentLanguage;
  title: string;
  theme: "vs-dark" | "vs";
}): void {
  diffBaseId.value = payload.baseId;
  diffTargetId.value = payload.targetId;
  diffLanguage.value = payload.language;
  diffTitle.value = payload.title;
  diffTheme.value = payload.theme;
  diffModalOpen.value = true;
}

watch([selectedClassId, selectedSetId, activeStatus], () => {
  clearActiveSetSelection();
  void fetchQueue(null);
});

watch(displayedQueue, (items) => {
  if (loadingQueue.value) return;
  if (items.length === 0) {
    if (selectedSetSubmissionId.value !== null || activeSetDetail.value !== null) {
      clearActiveSetSelection();
    }
    return;
  }
  if (!items.some((x) => x.set_submission_id === selectedSetSubmissionId.value)) {
    selectedSetSubmissionId.value = items[0].set_submission_id;
    void loadSetDetail(items[0].set_submission_id);
  }
});

defineExpose({
  refresh: () => fetchQueue(selectedSetSubmissionId.value),
});

onMounted(async () => {
  await loadFilterOptions();
  await fetchQueue(selectedSetSubmissionId.value);
});
</script>

<template>
  <div class="set-review-layout">
    <!-- 左栏：统一 3 行紧凑筛选 + 2 行学生套题卡 -->
    <aside class="col-list">
      <div class="list-filter">
        <div class="seg-mode-switch" role="tablist" aria-label="核验模式切换">
          <button
            type="button"
            class="seg-btn"
            @click="emit('switch-mode', 'single')"
          >
            独立题 ({{ singlePendingCount }})
          </button>
          <button type="button" class="seg-btn active">
            套题整组 ({{ pendingTotalCount }})
          </button>
        </div>

        <div class="status-tabs">
          <button
            v-for="tab in STATUS_TABS"
            :key="tab.key"
            type="button"
            class="ltab"
            :class="{ active: activeStatus === tab.key }"
            @click="activeStatus = tab.key"
          >
            <span>{{ tab.label }}</span>
            <span v-if="tab.key === 'pending_teacher'" class="ltab-cnt">
              {{ pendingTotalCount }}
            </span>
          </button>
        </div>

        <div class="filter-subrow">
          <input
            v-model="searchKeyword"
            class="list-search"
            type="text"
            placeholder="搜姓名 / 学号 / 套题..."
          />

          <el-popover trigger="click" placement="bottom-start" :width="250">
            <template #reference>
              <button
                type="button"
                class="filter-pop-btn"
                :class="{ 'has-filter': Boolean(selectedClassId || selectedSetId) }"
              >
                <span>筛选</span>
                <AppIcon name="chevron-down" :size="11" />
              </button>
            </template>
            <div class="filter-popover-body">
              <div class="fp-field">
                <label>教学班级</label>
                <select v-model="selectedClassId" class="list-select" aria-label="按班级筛选">
                  <option value="">全部教学班级</option>
                  <option v-for="c in classes" :key="c.id" :value="c.id">
                    {{ c.name }} ({{ c.class_code }})
                  </option>
                </select>
              </div>
              <div class="fp-field">
                <label>作业套题</label>
                <select v-model="selectedSetId" class="list-select" aria-label="按作业套题筛选">
                  <option value="">全部作业套题</option>
                  <option v-for="s in sets" :key="s.id" :value="s.id">
                    {{ s.title }}
                  </option>
                </select>
              </div>
            </div>
          </el-popover>

          <button
            type="button"
            class="refresh-icon-btn"
            title="刷新队列"
            :disabled="loadingQueue"
            @click="fetchQueue(selectedSetSubmissionId)"
          >
            <AppIcon name="refresh" :size="13" />
          </button>
        </div>
      </div>

      <div v-if="queueError" class="queue-err-box">
        <span>{{ queueError }}</span>
        <button type="button" class="ec-btn ec-btn-sm" @click="fetchQueue()">重试</button>
      </div>

      <div v-loading="loadingQueue" class="stu-items">
        <div v-if="!loadingQueue && displayedQueue.length === 0" class="empty-queue-box">
          当前筛选条件下暂无整组提交记录
        </div>

        <div
          v-for="item in displayedQueue"
          :key="item.set_submission_id"
          class="stu-item"
          :class="{ active: item.set_submission_id === selectedSetSubmissionId }"
          @click="selectQueueItem(item.set_submission_id)"
        >
          <div class="si-top">
            <strong class="si-name" :title="item.student_display_name">
              {{ item.student_display_name }}
            </strong>
            <span
              class="ec-badge si-badge"
              :class="getSetStatusBadge(item.status).badgeClass"
            >
              {{
                item.status === "correct" && item.final_weighted_score != null
                  ? `终审 ${item.final_weighted_score.toFixed(1)}`
                  : `AI ${item.ai_weighted_score.toFixed(1)}`
              }}
            </span>
          </div>

          <div class="si-sub-row">
            <span class="si-title" :title="`${item.student_no || ''} · ${item.set_title}`">
              <span v-if="item.student_no" class="ec-mono">{{ item.student_no }} · </span>
              {{ item.set_title }}
            </span>
            <span class="si-cnt ec-mono">{{ item.item_count }}题</span>
          </div>
        </div>
      </div>
    </aside>

    <!-- 右栏：整套核验工作区（合并原 2 层学生/切题条为单行 42px 切换条，释放代码区高度） -->
    <section v-loading="loadingDetail" class="set-workspace">
      <div v-if="!activeSetDetail && !loadingDetail" class="empty-ws">
        {{ detailError || "请从左侧队列选择一份学生整组作业提交进行人工核验" }}
      </div>

      <template v-else-if="activeSetDetail">
        <!-- 单行紧凑套题切题与加权汇总条 -->
        <div class="ws-top-strip">
          <div class="prob-tabs">
            <button
              v-for="(it, idx) in activeSetDetail.items"
              :key="it.assignment_id"
              type="button"
              class="ptab"
              :class="{ active: activeProblemIndex === idx }"
              :title="`题 ${idx + 1}：${it.title}（权重 ${it.weight_percent}% · AI ${it.ai_score} 分）`"
              @click="selectProblemTab(idx)"
            >
              <span class="ptab-num">题 {{ idx + 1 }}</span>
              <span class="ptab-title">{{ it.title }}</span>
              <span class="ptab-w ec-mono">{{ it.weight_percent }}%</span>
            </button>
          </div>

          <div class="ws-score-pill">
            <span>AI <strong class="ec-mono">{{ activeSetDetail.ai_weighted_score.toFixed(1) }}</strong></span>
            <span class="sep">·</span>
            <span>
              核定
              <strong class="ec-mono final-hl">
                {{
                  activeSetDetail.status === "correct" && activeSetDetail.final_weighted_score != null
                    ? activeSetDetail.final_weighted_score.toFixed(1)
                    : projectedFinalWeightedScore.toFixed(1)
                }}
              </strong>
            </span>
          </div>
        </div>

        <!-- 中部：复用单题 ReviewWorkspacePanel 查看代码、AI批注、隐藏用例与自定义运行 -->
        <div class="ws-middle">
          <ReviewWorkspacePanel
            :queue-item="adaptedWorkspaceQueueItem"
            :report="activeReport"
            :assignment-detail="activeAssignmentDetail"
            :loading-report="loadingReport"
            :report-error="reportError"
            :hide-grading-bar="true"
            @open-diff="handleOpenDiff"
            @theme-change="(nextTheme) => (diffTheme = nextTheme)"
            @retry-report="activeSetItem && loadActiveProblemReport(activeSetItem)"
          />
        </div>

        <!-- 底部：整套加权打分与终审决策条 -->
        <div class="ws-bottom-bar">
          <template v-if="activeSetDetail.status === 'pending_teacher'">
            <div class="score-inputs-row">
              <div
                v-for="(it, idx) in activeSetDetail.items"
                :key="it.assignment_id"
                class="item-score-chip"
                :class="{ current: activeProblemIndex === idx }"
                @click="selectProblemTab(idx)"
              >
                <span class="isc-lbl">题{{ idx + 1 }} ({{ it.weight_percent }}%)</span>
                <input
                  v-model.number="itemScoreInputs[it.assignment_id]"
                  type="number"
                  min="0"
                  :max="it.max_score"
                  step="0.5"
                  class="isc-inp ec-mono"
                  @click.stop
                />
                <span class="isc-ai muted">AI:{{ it.ai_score }}</span>
              </div>

              <button
                type="button"
                class="ec-btn ec-btn-ghost ec-btn-sm"
                @click="resetScoresToAi"
              >
                恢复 AI 建议分
              </button>
            </div>

            <div class="decision-row">
              <input
                v-model="teacherComment"
                class="comment-inp"
                type="text"
                maxlength="500"
                placeholder="填写整套作业教师总评（选填，通过后展示给学生）..."
              />
              <button
                type="button"
                class="ec-btn ec-btn-sm warn-btn"
                :disabled="submittingDecision"
                @click="openReturnDialog"
              >
                打回修改
              </button>
              <button
                type="button"
                class="ec-btn ec-btn-green ec-btn-sm"
                :disabled="submittingDecision"
                @click="handleApproveSet"
              >
                {{
                  submittingDecision
                    ? "提交中..."
                    : `确认通过（加权总分 ${projectedFinalWeightedScore.toFixed(2)} 分）`
                }}
              </button>
            </div>
          </template>

          <div v-else class="reviewed-banner">
            <span
              class="ec-badge"
              :class="getSetStatusBadge(activeSetDetail.status).badgeClass"
            >
              {{ getSetStatusBadge(activeSetDetail.status).label }}
            </span>
            <span v-if="activeSetDetail.final_weighted_score != null">
              最终加权总分：<strong class="ec-mono">{{ activeSetDetail.final_weighted_score.toFixed(2) }} 分</strong>
            </span>
            <span v-if="activeSetDetail.teacher_comment" class="muted">
              评语：{{ activeSetDetail.teacher_comment }}
            </span>
            <span v-if="activeSetDetail.reviewed_at" class="muted">
              审阅时间：{{ formatShortDateTime(activeSetDetail.reviewed_at) }}
            </span>
          </div>
        </div>
      </template>
    </section>

    <!-- 打回修改弹窗：支持精准勾选哪些题目需重做 -->
    <el-dialog
      v-model="returnDialogOpen"
      title="打回整组作业修改重交"
      width="min(500px, 92vw)"
      append-to-body
    >
      <div class="ret-shell">
        <div class="ret-tip">
          勾选「需重做的题目」后，对应题目的旧 AI 达标状态将被清除，学生须修改代码并重新达到 AI 评分要求后才可再次整组提交；未勾选的题目将保留原有达标成绩。
        </div>

        <div v-if="activeSetDetail" class="ret-checks">
          <label
            v-for="(it, idx) in activeSetDetail.items"
            :key="it.assignment_id"
            class="ret-chk-row"
            :class="{ checked: returnRevisionIds.includes(it.assignment_id) }"
          >
            <input
              type="checkbox"
              :checked="returnRevisionIds.includes(it.assignment_id)"
              @change="toggleRevisionItem(it.assignment_id)"
            />
            <span>
              <strong>题 {{ idx + 1 }}：{{ it.title }}</strong>
              （权重 {{ it.weight_percent }}% · AI {{ it.ai_score }} 分）
            </span>
          </label>
        </div>

        <div class="ret-fg">
          <label>修改意见（必填）</label>
          <textarea
            v-model="returnComment"
            rows="3"
            maxlength="1000"
            placeholder="请指出问题所在及需要修改的要点..."
          ></textarea>
        </div>
      </div>

      <template #footer>
        <button type="button" class="ec-btn" @click="returnDialogOpen = false">取消</button>
        <button
          type="button"
          class="ec-btn ec-btn-primary"
          :disabled="submittingDecision"
          @click="handleConfirmReturn"
        >
          {{ submittingDecision ? "提交中..." : "确认打回修改" }}
        </button>
      </template>
    </el-dialog>

    <VersionDiffModal
      v-model="diffModalOpen"
      :base-submission-id="diffBaseId"
      :target-submission-id="diffTargetId"
      :language="diffLanguage"
      :title="diffTitle"
      :theme="diffTheme"
    />
  </div>
</template>

<style scoped>
.set-review-layout {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: clamp(238px, 21vw, 290px) minmax(0, 1fr);
  overflow: hidden;
}

.col-list {
  border-right: 1px solid var(--border);
  background: var(--subtle-2);
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}

.list-filter {
  padding: 9px 10px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.seg-mode-switch {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 3px;
  padding: 3px;
  background: var(--subtle);
  border-radius: 8px;
}

.seg-btn {
  border: none;
  background: transparent;
  height: 27px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-2);
  cursor: pointer;
  white-space: nowrap;
}

.seg-btn.active {
  background: var(--ink-ribbon);
  color: #fffdf9;
  font-weight: 600;
}

.filter-subrow {
  display: flex;
  align-items: center;
  gap: 5px;
}

.filter-pop-btn {
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: var(--surface);
  color: var(--text-2);
  font-size: 12px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  white-space: nowrap;
  flex-shrink: 0;
}

.filter-pop-btn.has-filter {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-weight: 600;
}

.refresh-icon-btn {
  width: 30px;
  height: 30px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: var(--surface);
  color: var(--text-2);
  display: grid;
  place-items: center;
  cursor: pointer;
  flex-shrink: 0;
}

.filter-popover-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.fp-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.fp-field label {
  font-size: 11.8px;
  font-weight: 600;
  color: var(--text-2);
}

.list-select,
.list-search {
  width: 100%;
  height: 30px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  padding: 0 9px;
  font-size: 12.4px;
  color: var(--text);
  background: var(--subtle-2);
  min-width: 0;
}

.list-search:focus,
.list-select:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
}

.status-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 2px;
  background: var(--subtle-2);
  border: 1px solid var(--border-subtle);
  padding: 2px;
  border-radius: 8px;
}

.ltab {
  border: none;
  background: transparent;
  border-radius: 6px;
  height: 26px;
  font-size: 11.8px;
  color: var(--muted);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  white-space: nowrap;
}

.ltab.active {
  background: var(--surface);
  color: var(--primary-hover);
  font-weight: 700;
  box-shadow: var(--shadow-xs);
}

.ltab-cnt {
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-size: 10.4px;
  padding: 0 5px;
  border-radius: 999px;
  font-weight: 700;
}

.queue-err-box {
  padding: 10px 12px;
  background: var(--red-soft);
  color: var(--red-text);
  font-size: 12px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.stu-items {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.empty-queue-box {
  padding: 36px 12px;
  text-align: center;
  color: var(--muted);
  font-size: 12.6px;
}

.stu-item {
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 9px 10px;
  cursor: pointer;
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: all 0.14s ease;
}

.stu-item:hover {
  border-color: var(--primary-border);
  background: #fcfafe;
}

.stu-item.active {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.si-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
}

.si-name {
  flex: 1;
  min-width: 0;
  font-size: 13.2px;
  color: var(--text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.si-badge {
  font-size: 11px;
  padding: 1px 6px;
  flex-shrink: 0;
}

.si-sub-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 11.6px;
  color: var(--muted);
  min-width: 0;
}

.si-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.si-cnt {
  flex-shrink: 0;
  font-weight: 600;
  color: var(--primary-hover);
}

.set-workspace {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--bg);
}

.empty-ws {
  flex: 1;
  display: grid;
  place-items: center;
  color: var(--muted);
  font-size: 13.5px;
}

.ws-top-strip {
  height: 42px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  padding: 0 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-shrink: 0;
}

.sep {
  color: var(--border-strong);
}

.ws-score-pill {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--subtle);
  border: 1px solid var(--border-subtle);
  font-size: 12px;
  white-space: nowrap;
  flex-shrink: 0;
}

.final-hl {
  color: var(--green-text);
  font-size: 13px;
}

.prob-tabs {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 6px;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: none;
}

.prob-tabs::-webkit-scrollbar {
  display: none;
}

.ptab {
  height: 28px;
  border: 1px solid var(--border);
  background: var(--subtle-2);
  border-radius: 7px;
  padding: 0 10px;
  font-size: 12px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  flex-shrink: 0;
  color: var(--text-2);
}

.ptab-title {
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ptab.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-weight: 700;
}

.ptab-num {
  font-weight: 700;
}

.ptab-w {
  font-size: 11px;
  color: var(--muted);
}

.ws-middle {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

.ws-bottom-bar {
  background: var(--surface);
  border-top: 1.5px solid var(--border);
  padding: 10px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex-shrink: 0;
}

.score-inputs-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.item-score-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--subtle-2);
  font-size: 12px;
  cursor: pointer;
}

.item-score-chip.current {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.isc-lbl {
  font-weight: 600;
}

.isc-inp {
  width: 60px;
  height: 26px;
  border: 1px solid var(--border-strong);
  border-radius: 5px;
  padding: 0 5px;
  text-align: right;
  font-size: 12.5px;
  background: var(--surface);
}

.isc-ai {
  font-size: 11px;
}

.decision-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.comment-inp {
  flex: 1;
  height: 34px;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0 10px;
  font-size: 12.8px;
  background: var(--surface);
  color: var(--text);
}

.warn-btn {
  border-color: #f59e0b;
  color: #b45309;
  background: #fffbeb;
}

.reviewed-banner {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 13px;
}

.muted {
  color: var(--muted);
}

.ret-shell {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.ret-tip {
  font-size: 12.4px;
  color: var(--text-2);
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 8px;
  padding: 9px 11px;
  line-height: 1.55;
}

.ret-checks {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ret-chk-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: 12.8px;
  cursor: pointer;
}

.ret-chk-row.checked {
  border-color: #f59e0b;
  background: #fffbeb;
}

.ret-fg {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ret-fg label {
  font-size: 12.5px;
  font-weight: 600;
}

.ret-fg textarea {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 13px;
  font-family: inherit;
}
</style>
