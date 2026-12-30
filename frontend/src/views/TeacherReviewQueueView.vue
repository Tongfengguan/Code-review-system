<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type {
  AssignmentLanguage,
  AssignmentListItemResponse,
  ClassListItemResponse,
  SubmissionStatus,
  TeacherAssignmentDetailResponse,
  TeacherQueueItemDTO,
  TeacherReviewDecisionRequest,
  TeacherReviewReportDetailResponse,
} from "@/types/api";
import {
  batchApproveTeacherReviewsApi,
  getTeacherAssignmentDetailApi,
  getTeacherReviewQueueApi,
  getTeacherSetReviewQueueApi,
  getTeacherSubmissionReportApi,
  listAssignmentsApi,
  listTeacherClassesApi,
  submitTeacherReviewDecisionApi,
} from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { isAbortError } from "@/api/sseClient";
import { getApiErrorMessage } from "@/utils/browser";
import VersionDiffModal from "@/components/VersionDiffModal.vue";
import ReviewWorkspacePanel from "@/components/teacher/ReviewWorkspacePanel.vue";
import TeacherSetReviewPanel from "@/components/teacher/TeacherSetReviewPanel.vue";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import AppIcon from "@/components/AppIcon.vue";
import { formatLanguageLabel } from "@/utils/format";

type QueueStatusTab = "pending_teacher" | "correct" | "returned";
type ReviewModeKey = "sets" | "single";

const route = useRoute();
const router = useRouter();

const reviewMode = ref<ReviewModeKey>(
  route.query.mode === "single" ||
    Boolean(route.query.assignment_id) ||
    Boolean(route.query.submission_id)
    ? "single"
    : "sets"
);
const setPendingTotalCount = ref<number>(0);
const setReviewPanelRef = ref<InstanceType<typeof TeacherSetReviewPanel> | null>(null);

const assignments = ref<AssignmentListItemResponse[]>([]);
const teacherClasses = ref<ClassListItemResponse[]>([]);
const assignmentDetailCache = new Map<string, TeacherAssignmentDetailResponse>();
const activeAssignmentDetail = shallowRef<TeacherAssignmentDetailResponse | null>(null);

const selectedAssignmentId = ref<string>("");
const selectedClassId = ref<string>("");
const activeStatus = ref<QueueStatusTab>("pending_teacher");
const searchKeyword = ref<string>("");
const sortLowScoreFirst = ref<boolean>(false);
const highConfidenceOnly = ref<boolean>(false);
const selectedBatchIds = ref<string[]>([]);
const batchApproving = ref<boolean>(false);

const page = ref<number>(1);
const pageSize = ref<number>(20);
const totalItems = ref<number>(0);
const pendingTotalCount = ref<number>(0);

const loadingQueue = ref<boolean>(false);
const queueError = ref<string>("");
const queueItems = ref<TeacherQueueItemDTO[]>([]);

// 当从学情页直跳某个不在当前分页内的提交时，保留固定目标项以便右侧精确渲染
const pinnedDirectItem = ref<TeacherQueueItemDTO | null>(null);
const selectedSubmissionId = ref<string | null>(null);

const loadingReport = ref<boolean>(false);
const reportError = ref<string>("");
const activeReport = ref<TeacherReviewReportDetailResponse | null>(null);
let queueFetchSeq = 0;
let reportFetchSeq = 0;
let reportAbortCtrl: AbortController | null = null;
const singleQueueInitialized = ref<boolean>(false);

const submittingDecision = ref<boolean>(false);

// 版本对比弹窗状态
const diffModalOpen = ref<boolean>(false);
const diffBaseId = ref<string | null>(null);
const diffTargetId = ref<string | null>(null);
const diffLanguage = ref<AssignmentLanguage>("python");
const diffTitle = ref<string>("代码历史版本差异对比");
const diffTheme = ref<"vs-dark" | "vs">("vs-dark");

const STATUS_TABS: readonly { key: QueueStatusTab; label: string }[] = [
  { key: "pending_teacher", label: "待终审" },
  { key: "correct", label: "已通过" },
  { key: "returned", label: "已退回" },
];

function isHighConfidenceItem(item: TeacherQueueItemDTO): boolean {
  const totalCases = item.public_total_count + item.hidden_total_count;
  const passedCases = item.public_passed_count + item.hidden_passed_count;
  return (
    item.status === "pending_teacher" &&
    !item.is_degraded &&
    item.ai_score >= 90 &&
    totalCases > 0 &&
    passedCases === totalCases
  );
}

const displayedItems = computed<TeacherQueueItemDTO[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase();
  const baseList = [...queueItems.value];

  if (
    pinnedDirectItem.value &&
    !baseList.some((x) => x.submission_id === pinnedDirectItem.value?.submission_id)
  ) {
    baseList.unshift(pinnedDirectItem.value);
  }

  const filtered = baseList.filter((item) => {
    if (
      activeStatus.value === "pending_teacher" &&
      highConfidenceOnly.value &&
      !isHighConfidenceItem(item)
    ) {
      return false;
    }
    if (!kw) return true;
    const matchName = item.student_display_name.toLowerCase().includes(kw);
    const matchNo = (item.student_no ?? "").toLowerCase().includes(kw);
    const matchTitle = item.assignment_title.toLowerCase().includes(kw);
    return matchName || matchNo || matchTitle;
  });

  if (sortLowScoreFirst.value) {
    filtered.sort((a, b) => a.ai_score - b.ai_score);
  }

  return filtered;
});

const selectablePendingIds = computed<string[]>(() =>
  displayedItems.value
    .filter((i) => i.status === "pending_teacher")
    .map((i) => i.submission_id)
);

// 筛选/搜索变化时自动剔除已不可见的勾选项，杜绝误批隐藏记录（M-21）
watch(selectablePendingIds, (visibleIds) => {
  if (selectedBatchIds.value.length === 0) return;
  const visibleSet = new Set(visibleIds);
  const pruned = selectedBatchIds.value.filter((id) => visibleSet.has(id));
  if (pruned.length !== selectedBatchIds.value.length) {
    selectedBatchIds.value = pruned;
  }
});

const allVisiblePendingSelected = computed<boolean>(
  () =>
    selectablePendingIds.value.length > 0 &&
    selectablePendingIds.value.every((id) => selectedBatchIds.value.includes(id))
);

function toggleBatchItem(subId: string): void {
  if (selectedBatchIds.value.includes(subId)) {
    selectedBatchIds.value = selectedBatchIds.value.filter((x) => x !== subId);
  } else {
    selectedBatchIds.value = [...selectedBatchIds.value, subId];
  }
}

function toggleSelectAllVisiblePending(): void {
  if (allVisiblePendingSelected.value) {
    selectedBatchIds.value = [];
  } else {
    selectedBatchIds.value = [...selectablePendingIds.value];
  }
}

async function handleBatchApprove(): Promise<void> {
  if (selectedBatchIds.value.length === 0 || batchApproving.value) return;
  try {
    const promptRes = await ElMessageBox.prompt(
      `确认将已勾选的 ${selectedBatchIds.value.length} 份待终审提交批量采纳 AI 建议分并审核通过吗？可填写统一终审评语：`,
      "批量审核通过确认",
      {
        confirmButtonText: `确认批量通过 (${selectedBatchIds.value.length} 份)`,
        cancelButtonText: "取消",
        inputValue: "AI 初审全量用例通过且代码规范良好，教师复核通过。",
        inputPlaceholder: "输入统一终审评语（可选）",
      }
    );
    batchApproving.value = true;
    const res = await batchApproveTeacherReviewsApi({
      submission_ids: selectedBatchIds.value,
      teacher_comment: promptRes.value?.trim() || "AI 初审通过，教师批量复核通过。",
    });
    if (res.skipped_count > 0) {
      ElMessage.warning(
        `批量审核完成：成功通过 ${res.approved_count} 份，跳过 ${res.skipped_count} 份（状态已变更或存在冲突）`
      );
    } else {
      ElMessage.success(`已成功批量审核通过 ${res.approved_count} 份提交！`);
    }
    selectedBatchIds.value = [];
    await fetchQueue();
  } catch (err: unknown) {
    if (err !== "cancel" && err !== "close") {
      ElMessage.error(getApiErrorMessage(err, "批量审核通过失败，请稍后重试"));
    }
  } finally {
    batchApproving.value = false;
  }
}

const selectedQueueItem = computed<TeacherQueueItemDTO | null>(
  () =>
    displayedItems.value.find((item) => item.submission_id === selectedSubmissionId.value) ??
    null
);

const currentIndexInList = computed<number>(() =>
  displayedItems.value.findIndex((item) => item.submission_id === selectedSubmissionId.value)
);

const canStepPrev = computed<boolean>(() => currentIndexInList.value > 0);
const canStepNext = computed<boolean>(
  () =>
    currentIndexInList.value >= 0 &&
    currentIndexInList.value < displayedItems.value.length - 1
);

function parseValidStatusTab(raw: unknown): QueueStatusTab | null {
  if (raw === "pending_teacher" || raw === "correct" || raw === "returned") {
    return raw;
  }
  return null;
}

async function loadAssignmentOptions(): Promise<void> {
  try {
    const [asgList, clsList] = await Promise.all([
      listAssignmentsApi(),
      listTeacherClassesApi(),
    ]);
    // 公开日常训练免教师核验，筛选下拉仅保留需教师核验的课程作业
    assignments.value = asgList.filter((a) => !a.is_public_training);
    teacherClasses.value = clsList;
  } catch {
    // 下拉加载失败不阻塞待审队列主列表
  }
}

async function ensureAssignmentDetailLoaded(assignmentId: string): Promise<void> {
  if (!assignmentId) {
    activeAssignmentDetail.value = null;
    return;
  }
  const cached = assignmentDetailCache.get(assignmentId);
  if (cached) {
    activeAssignmentDetail.value = cached;
    return;
  }
  try {
    const detail = await getTeacherAssignmentDetailApi(assignmentId);
    assignmentDetailCache.set(assignmentId, detail);
    if (
      selectedQueueItem.value?.assignment_id === assignmentId ||
      activeReport.value?.assignment_id === assignmentId
    ) {
      activeAssignmentDetail.value = detail;
    }
  } catch {
    // 详情非强阻塞
  }
}

async function loadSubmissionReport(submissionId: string): Promise<void> {
  if (reportAbortCtrl) {
    reportAbortCtrl.abort();
  }
  const ctrl = new AbortController();
  reportAbortCtrl = ctrl;
  const seq = ++reportFetchSeq;
  loadingReport.value = true;
  reportError.value = "";

  try {
    const detail = await getTeacherSubmissionReportApi(submissionId, ctrl.signal);
    if (seq !== reportFetchSeq) return;
    activeReport.value = detail;
    void ensureAssignmentDetailLoaded(detail.assignment_id);
  } catch (err: unknown) {
    if (isAbortError(err) || ctrl.signal.aborted || seq !== reportFetchSeq) return;
    activeReport.value = null;
    reportError.value = getApiErrorMessage(err, "加载该次提交的评审报告失败，请重试");
  } finally {
    if (seq === reportFetchSeq) {
      loadingReport.value = false;
      reportAbortCtrl = null;
    }
  }
}

function buildFallbackQueueItemFromReport(
  rep: TeacherReviewReportDetailResponse
): TeacherQueueItemDTO {
  const hitAsg = assignments.value.find((a) => a.id === rep.assignment_id);
  return {
    submission_id: rep.submission_id,
    assignment_id: rep.assignment_id,
    assignment_title: hitAsg?.title ?? "目标课程作业",
    language: rep.language,
    ai_pass_threshold: rep.ai_pass_threshold,
    student_id: rep.student_id,
    student_display_name: "定位提交记录",
    student_no: null,
    version_no: rep.version_no,
    prev_submission_id: null,
    status: rep.status,
    ai_score: rep.ai_score,
    test_pass_rate: rep.test_pass_rate,
    public_passed_count: rep.public_passed_count,
    public_total_count: rep.public_total_count,
    hidden_passed_count: rep.hidden_passed_count,
    hidden_total_count: rep.hidden_total_count,
    is_degraded: rep.is_degraded,
    guardrail_triggered: rep.guardrail_audit.l1_l2_triggered,
    final_score: rep.teacher_review?.final_score ?? null,
    teacher_comment: rep.teacher_review?.teacher_comment ?? null,
    submitted_at: rep.created_at,
    reviewed_at: rep.teacher_review?.reviewed_at ?? null,
  };
}

function clearActiveSelection(): void {
  if (reportAbortCtrl) {
    reportAbortCtrl.abort();
    reportAbortCtrl = null;
  }
  reportFetchSeq += 1;
  loadingReport.value = false;
  reportError.value = "";
  selectedSubmissionId.value = null;
  activeReport.value = null;
  activeAssignmentDetail.value = null;
}

async function fetchQueue(preferredNextSubmissionId?: string | null): Promise<void> {
  const qSeq = ++queueFetchSeq;
  loadingQueue.value = true;
  queueError.value = "";

  try {
    const query: {
      assignment_id?: string;
      class_id?: string;
      status?: SubmissionStatus;
      page?: number;
      page_size?: number;
    } = {
      status: activeStatus.value,
      page: page.value,
      page_size: pageSize.value,
    };
    if (selectedAssignmentId.value) {
      query.assignment_id = selectedAssignmentId.value;
    }
    if (selectedClassId.value) {
      query.class_id = selectedClassId.value;
    }

    const res = await getTeacherReviewQueueApi(query);
    if (qSeq !== queueFetchSeq) return;

    queueItems.value = res.items;
    selectedBatchIds.value = [];
    totalItems.value = res.total;
    pendingTotalCount.value = res.pending_total_count;

    const targetId = preferredNextSubmissionId ?? selectedSubmissionId.value;
    if (targetId && displayedItems.value.some((x) => x.submission_id === targetId)) {
      pinnedDirectItem.value = null;
      selectSubmission(targetId);
      return;
    }

    if (preferredNextSubmissionId) {
      if (res.items.some((x) => x.submission_id === preferredNextSubmissionId)) {
        searchKeyword.value = "";
        highConfidenceOnly.value = false;
        pinnedDirectItem.value = null;
        selectSubmission(preferredNextSubmissionId);
        return;
      }
      // 从 URL query 指定直跳但不在当前页，直接拉取该提交报告进行定位
      try {
        const directReport = await getTeacherSubmissionReportApi(preferredNextSubmissionId);
        if (qSeq !== queueFetchSeq) return;
        const tabForReport = parseValidStatusTab(directReport.status);
        if (tabForReport && tabForReport !== activeStatus.value) {
          activeStatus.value = tabForReport;
          const retryRes = await getTeacherReviewQueueApi({
            assignment_id: selectedAssignmentId.value || undefined,
            status: tabForReport,
            page: 1,
            page_size: pageSize.value,
          });
          if (qSeq !== queueFetchSeq) return;
          queueItems.value = retryRes.items;
          totalItems.value = retryRes.total;
          pendingTotalCount.value = retryRes.pending_total_count;
          if (retryRes.items.some((x) => x.submission_id === preferredNextSubmissionId)) {
            pinnedDirectItem.value = null;
            selectSubmission(preferredNextSubmissionId);
            return;
          }
        }
        pinnedDirectItem.value = buildFallbackQueueItemFromReport(directReport);
        selectedSubmissionId.value = directReport.submission_id;
        activeReport.value = directReport;
        void ensureAssignmentDetailLoaded(directReport.assignment_id);
        return;
      } catch {
        if (qSeq !== queueFetchSeq) return;
        pinnedDirectItem.value = null;
      }
    }

    pinnedDirectItem.value = null;
    if (displayedItems.value.length > 0) {
      selectSubmission(displayedItems.value[0].submission_id);
    } else {
      clearActiveSelection();
    }
  } catch (err: unknown) {
    if (qSeq !== queueFetchSeq) return;
    queueError.value = getApiErrorMessage(err, "加载待核验队列失败，请检查网络连接");
  } finally {
    if (qSeq === queueFetchSeq) {
      loadingQueue.value = false;
    }
  }
}

function selectSubmission(submissionId: string): void {
  selectedSubmissionId.value = submissionId;
  const hit = displayedItems.value.find((x) => x.submission_id === submissionId);
  if (hit) {
    void ensureAssignmentDetailLoaded(hit.assignment_id);
  }
  void loadSubmissionReport(submissionId);
}

watch(displayedItems, (items) => {
  if (loadingQueue.value) return;
  if (items.length === 0) {
    if (selectedSubmissionId.value !== null || activeReport.value !== null) {
      clearActiveSelection();
    }
    return;
  }
  if (!items.some((x) => x.submission_id === selectedSubmissionId.value)) {
    selectSubmission(items[0].submission_id);
  }
});

function handleStatusTabChange(nextTab: QueueStatusTab): void {
  if (activeStatus.value === nextTab) return;
  activeStatus.value = nextTab;
  if (nextTab !== "pending_teacher") {
    highConfidenceOnly.value = false;
  }
  page.value = 1;
  pinnedDirectItem.value = null;
  clearActiveSelection();
  void syncUrlQueryWithState();
  void fetchQueue();
}

function handleAssignmentFilterChange(): void {
  page.value = 1;
  pinnedDirectItem.value = null;
  clearActiveSelection();
  void syncUrlQueryWithState();
  void fetchQueue();
}

function handlePageChange(nextPage: number): void {
  page.value = nextPage;
  pinnedDirectItem.value = null;
  clearActiveSelection();
  void syncUrlQueryWithState();
  void fetchQueue();
}

function handleStep(delta: -1 | 1): void {
  const nextIdx = currentIndexInList.value + delta;
  const target = displayedItems.value[nextIdx];
  if (target) {
    selectSubmission(target.submission_id);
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

let internalQueryUpdating = false;

async function syncUrlQueryWithState(): Promise<void> {
  const nextQuery: Record<string, string> = {};
  if (selectedAssignmentId.value) {
    nextQuery.assignment_id = selectedAssignmentId.value;
  }
  if (activeStatus.value !== "pending_teacher") {
    nextQuery.status = activeStatus.value;
  }

  const curAsg =
    typeof route.query.assignment_id === "string" ? route.query.assignment_id : "";
  const curSt = parseValidStatusTab(route.query.status) ?? "pending_teacher";
  const curSub =
    typeof route.query.submission_id === "string" ? route.query.submission_id : "";

  if (
    curAsg === selectedAssignmentId.value &&
    curSt === activeStatus.value &&
    curSub === ""
  ) {
    return;
  }

  internalQueryUpdating = true;
  try {
    await router.replace({ path: route.path, query: nextQuery });
  } finally {
    internalQueryUpdating = false;
  }
}

async function handleSubmitDecision(payload: TeacherReviewDecisionRequest): Promise<void> {
  const currentItem = selectedQueueItem.value;
  const targetSubmissionId = currentItem?.submission_id ?? activeReport.value?.submission_id;
  if (!targetSubmissionId || submittingDecision.value) return;

  // 记录当前队列中的下一条候选待审记录，以便终审完成后平滑自动切换
  const curIdx = currentIndexInList.value;
  const nextCandidate =
    displayedItems.value[curIdx + 1]?.submission_id ??
    displayedItems.value[curIdx - 1]?.submission_id ??
    null;

  submittingDecision.value = true;
  try {
    const res = await submitTeacherReviewDecisionApi(targetSubmissionId, payload);
    const stuName = currentItem?.student_display_name ?? "该学生";
    if (res.decision === "correct") {
      ElMessage.success(
        `已核定通过 ${stuName}（${res.final_score ?? 0} 分），成绩已锁定并计入排行榜`
      );
    } else {
      ElMessage.success(`已退回 ${stuName} 修改，学生端工作台可即时查看您的指导意见`);
    }

    pinnedDirectItem.value = null;
    await syncUrlQueryWithState();
    selectedSubmissionId.value = nextCandidate;
    await fetchQueue(nextCandidate);
  } catch (err: unknown) {
    if (err instanceof ApiHttpError && err.status === 409) {
      ElMessage.warning(
        "该提交已被学生重交的新版本覆盖（superseded）或状态已变更，正在为您自动刷新最新队列..."
      );
      pinnedDirectItem.value = null;
      await syncUrlQueryWithState();
      selectedSubmissionId.value = null;
      await fetchQueue();
      return;
    }
    ElMessage.error(getApiErrorMessage(err, "提交人工终审裁决失败，请稍后再试"));
  } finally {
    submittingDecision.value = false;
  }
}

function syncFiltersFromRouteQuery(): string | null {
  const qAssignmentId =
    typeof route.query.assignment_id === "string" ? route.query.assignment_id : "";
  const qSubmissionId =
    typeof route.query.submission_id === "string" ? route.query.submission_id : null;
  const qStatus = parseValidStatusTab(route.query.status);

  selectedAssignmentId.value = qAssignmentId;
  if (qStatus) {
    activeStatus.value = qStatus;
  } else {
    activeStatus.value = "pending_teacher";
  }
  page.value = 1;
  return qSubmissionId;
}

watch(
  () => [route.query.assignment_id, route.query.submission_id, route.query.status] as const,
  ([newAsg, newSub, newSt], [oldAsg, oldSub, oldSt]) => {
    if (internalQueryUpdating) return;
    if (newAsg === oldAsg && newSub === oldSub && newSt === oldSt) return;
    const targetSubId = syncFiltersFromRouteQuery();
    void fetchQueue(targetSubId);
  }
);

async function loadSinglePendingCountOnly(): Promise<void> {
  try {
    const [singleRes, setRes] = await Promise.all([
      getTeacherReviewQueueApi({
        status: "pending_teacher",
        page: 1,
        page_size: 1,
      }),
      getTeacherSetReviewQueueApi({
        status: "pending_teacher",
        page: 1,
        page_size: 1,
      }),
    ]);
    pendingTotalCount.value = singleRes.pending_total_count;
    setPendingTotalCount.value = setRes.pending_total_count;
    // 若用户未显式锁定套题模式，且套题待审为 0 而单题有积压，自动定位至有积压的视图
    const explicitMode = route.query.mode === "sets" || Boolean(route.query.set_id);
    if (!explicitMode && setRes.pending_total_count === 0 && singleRes.pending_total_count > 0) {
      reviewMode.value = "single";
    }
  } catch {
    // 计数加载失败不阻塞主视图
  }
}

function handleQueueKeyNav(ev: KeyboardEvent): void {
  if (reviewMode.value !== "single") return;
  if (ev.altKey && ev.key === "ArrowUp") {
    ev.preventDefault();
    handleStep(-1);
  } else if (ev.altKey && ev.key === "ArrowDown") {
    ev.preventDefault();
    handleStep(1);
  }
}

watch(reviewMode, async (nextMode) => {
  if (nextMode === "single" && !singleQueueInitialized.value) {
    singleQueueInitialized.value = true;
    await loadAssignmentOptions();
    await fetchQueue();
  }
});

onMounted(async () => {
  window.addEventListener("keydown", handleQueueKeyNav);
  const targetSubId = syncFiltersFromRouteQuery();
  if (reviewMode.value === "single") {
    singleQueueInitialized.value = true;
    await loadAssignmentOptions();
    await fetchQueue(targetSubId);
  } else {
    void loadSinglePendingCountOnly();
  }
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", handleQueueKeyNav);
  if (reportAbortCtrl) {
    reportAbortCtrl.abort();
    reportAbortCtrl = null;
  }
});
</script>

<template>
  <div class="queue-page">
    <TeacherTopbar
      active-tab="queue"
      :pending-count="pendingTotalCount + setPendingTotalCount"
    />

    <TeacherSetReviewPanel
      v-if="reviewMode === 'sets'"
      ref="setReviewPanelRef"
      :single-pending-count="pendingTotalCount"
      @pending-count-change="setPendingTotalCount = $event"
      @switch-mode="reviewMode = $event"
    />

    <main v-else class="review-layout">
      <!-- ==================== 左列：精简 3 行筛选 + 防压扁 2 行卡片 ==================== -->
      <aside class="col-list">
        <div class="list-filter">
          <!-- 行 1：核验模式切换（由全局顶栏下沉至此） -->
          <div class="seg-mode-switch" role="tablist" aria-label="核验模式切换">
            <button
              type="button"
              class="seg-btn active"
              @click="reviewMode = 'single'"
            >
              独立题 ({{ pendingTotalCount }})
            </button>
            <button
              type="button"
              class="seg-btn"
              @click="reviewMode = 'sets'"
            >
              套题整组 ({{ setPendingTotalCount }})
            </button>
          </div>

          <!-- 行 2：状态切换 Tab -->
          <div class="status-tabs" role="tablist">
            <button
              v-for="tab in STATUS_TABS"
              :key="tab.key"
              type="button"
              class="ltab"
              :class="{ active: activeStatus === tab.key }"
              @click="handleStatusTabChange(tab.key)"
            >
              <span>{{ tab.label }}</span>
              <span v-if="tab.key === 'pending_teacher'" class="ltab-cnt">
                {{ pendingTotalCount }}
              </span>
            </button>
          </div>

          <!-- 行 3：搜索 + 筛选浮层（收纳班级/作业/高置信/排序）+ 刷新图标 -->
          <div class="filter-subrow">
            <input
              v-model="searchKeyword"
              class="list-search"
              type="text"
              placeholder="搜姓名 / 学号..."
            />

            <el-popover trigger="click" placement="bottom-start" :width="256">
              <template #reference>
                <button
                  type="button"
                  class="filter-pop-btn"
                  :class="{
                    'has-filter': Boolean(
                      selectedClassId || selectedAssignmentId || highConfidenceOnly || sortLowScoreFirst
                    ),
                  }"
                >
                  <span>筛选</span>
                  <AppIcon name="chevron-down" :size="11" />
                </button>
              </template>

              <div class="filter-popover-body">
                <div v-if="teacherClasses.length > 0" class="fp-field">
                  <label>教学班级</label>
                  <select
                    v-model="selectedClassId"
                    class="list-select"
                    aria-label="按教学班级筛选"
                    @change="handleAssignmentFilterChange"
                  >
                    <option value="">全部班级学生</option>
                    <option v-for="cls in teacherClasses" :key="cls.id" :value="cls.id">
                      {{ cls.name }} ({{ cls.class_code }})
                    </option>
                  </select>
                </div>

                <div class="fp-field">
                  <label>课程作业</label>
                  <select
                    v-model="selectedAssignmentId"
                    class="list-select"
                    aria-label="按课程作业筛选"
                    @change="handleAssignmentFilterChange"
                  >
                    <option value="">全部课程作业</option>
                    <option v-for="asg in assignments" :key="asg.id" :value="asg.id">
                      {{ asg.title }} ({{ formatLanguageLabel(asg.language) }})
                    </option>
                  </select>
                </div>

                <label
                  v-if="activeStatus === 'pending_teacher'"
                  class="hc-toggle"
                  title="仅显示全量用例通过、非降级且 AI 建议分 ≥ 90 的高置信提交"
                >
                  <input v-model="highConfidenceOnly" type="checkbox" />
                  <span>仅看高置信（≥90 且全过）</span>
                </label>

                <div class="fp-footer">
                  <button
                    type="button"
                    class="sort-btn"
                    @click="sortLowScoreFirst = !sortLowScoreFirst"
                  >
                    <span>{{ sortLowScoreFirst ? "低分优先" : "时间顺序" }}</span>
                    <AppIcon :name="sortLowScoreFirst ? 'arrow-up' : 'arrow-up-down'" :size="12" />
                  </button>
                  <button
                    v-if="activeStatus === 'pending_teacher'"
                    type="button"
                    class="mini-action-btn"
                    :disabled="selectablePendingIds.length === 0"
                    @click="toggleSelectAllVisiblePending"
                  >
                    {{ allVisiblePendingSelected ? "取消全选" : "全选本页" }}
                  </button>
                </div>
              </div>
            </el-popover>

            <button
              type="button"
              class="refresh-icon-btn"
              title="刷新队列（Alt+↑/↓ 切换学生）"
              :disabled="loadingQueue"
              @click="fetchQueue()"
            >
              <AppIcon name="refresh" :size="13" />
            </button>
          </div>
        </div>

        <!-- 仅勾选后按需浮现的批量通过条（默认不占垂直空间） -->
        <div
          v-if="activeStatus === 'pending_teacher' && selectedBatchIds.length > 0"
          class="batch-slide-bar"
        >
          <span class="bs-cnt">已选 <strong>{{ selectedBatchIds.length }}</strong> 份</span>
          <div class="bs-acts">
            <button
              type="button"
              class="mini-action-btn"
              @click="toggleSelectAllVisiblePending"
            >
              {{ allVisiblePendingSelected ? "清空" : "全选" }}
            </button>
            <button
              type="button"
              class="mini-action-btn primary"
              :disabled="batchApproving"
              @click="handleBatchApprove"
            >
              {{ batchApproving ? "处理中..." : "批量通过" }}
            </button>
          </div>
        </div>

        <div v-if="queueError" class="queue-err-box">
          <span>{{ queueError }}</span>
          <button type="button" class="ec-btn ec-btn-sm" @click="fetchQueue()">重试</button>
        </div>

        <div v-loading="loadingQueue" class="stu-items">
          <div
            v-if="!loadingQueue && displayedItems.length === 0"
            class="empty-queue-box"
          >
            当前筛选条件下暂无提交记录
          </div>

          <div
            v-for="item in displayedItems"
            :key="item.submission_id"
            class="stu-item"
            :class="{ active: item.submission_id === selectedSubmissionId }"
            @click="selectSubmission(item.submission_id)"
          >
            <!-- 第 1 行：复选框 + 姓名(flex:1 绝不压扁) + 分数 -->
            <div class="si-top">
              <div class="si-stu">
                <input
                  v-if="item.status === 'pending_teacher'"
                  type="checkbox"
                  class="batch-chk"
                  :checked="selectedBatchIds.includes(item.submission_id)"
                  @click.stop
                  @change="toggleBatchItem(item.submission_id)"
                />
                <span class="si-name" :title="item.student_display_name">
                  {{ item.student_display_name }}
                </span>
              </div>

              <span v-if="item.status === 'correct'" class="ec-badge b-green si-badge">
                {{ item.final_score ?? item.ai_score }} 分
              </span>
              <span v-else-if="item.status === 'returned'" class="ec-badge b-amber si-badge">
                已退回
              </span>
              <span
                v-else
                class="ai-score-tag ec-mono"
                :class="{ low: item.ai_score < item.ai_pass_threshold + 10 }"
              >
                {{ item.ai_score }}
              </span>
            </div>

            <!-- 第 2 行：学号 · 版本 · 题名 + 通过率 -->
            <div class="si-sub">
              <span
                class="si-prob"
                :title="`${item.student_no || ''} · v${item.version_no} · ${item.assignment_title}`"
              >
                <span v-if="item.student_no" class="ec-mono">{{ item.student_no }} · </span>
                <span class="ec-mono">v{{ item.version_no }} · </span>
                {{ item.assignment_title }}
              </span>
              <span
                class="si-pass ec-mono"
                :class="{
                  all:
                    item.public_passed_count + item.hidden_passed_count ===
                      item.public_total_count + item.hidden_total_count &&
                    item.public_total_count + item.hidden_total_count > 0,
                }"
              >
                {{ item.public_passed_count + item.hidden_passed_count }}/{{
                  item.public_total_count + item.hidden_total_count
                }}
              </span>
            </div>
          </div>
        </div>

        <div v-if="totalItems > pageSize" class="queue-pagination">
          <el-pagination
            v-model:current-page="page"
            size="small"
            background
            layout="prev, pager, next"
            :page-size="pageSize"
            :total="totalItems"
            :pager-count="5"
            @change="handlePageChange"
          />
        </div>
      </aside>

      <!-- ==================== 右侧双栏同屏核验工作区 ==================== -->
      <ReviewWorkspacePanel
        :queue-item="selectedQueueItem"
        :report="activeReport"
        :assignment-detail="activeAssignmentDetail"
        :loading-report="loadingReport"
        :report-error="reportError"
        :submitting-decision="submittingDecision"
        :can-prev="canStepPrev"
        :can-next="canStepNext"
        @step="handleStep"
        @open-diff="handleOpenDiff"
        @theme-change="(nextTheme) => (diffTheme = nextTheme)"
        @submit-decision="handleSubmitDecision"
        @retry-report="
          selectedSubmissionId ? loadSubmissionReport(selectedSubmissionId) : undefined
        "
      />
    </main>

    <!-- 历史版本代码对比弹窗（关闭时严格释放 DiffEditor 与临时 ITextModel） -->
    <VersionDiffModal
      v-model="diffModalOpen"
      :title="diffTitle"
      :language="diffLanguage"
      :theme="diffTheme"
      :base-submission-id="diffBaseId"
      :target-submission-id="diffTargetId"
    />
  </div>
</template>

<style scoped>
.queue-page {
  height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--bg);
  overflow: hidden;
}

.review-layout {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: clamp(238px, 21vw, 290px) minmax(0, 1fr);
  background: var(--surface);
  overflow: hidden;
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
  transition: all 0.14s ease;
}

.seg-btn.active {
  background: var(--ink-ribbon);
  color: #fffdf9;
  font-weight: 600;
}

.filter-pop-btn {
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: var(--surface);
  color: var(--text-2);
  font-size: 12px;
  font-weight: 500;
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

.refresh-icon-btn:hover:not(:disabled) {
  background: var(--subtle-2);
  color: var(--text);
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

.fp-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
}

.batch-slide-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 10px;
  background: var(--primary-soft);
  border-bottom: 1px solid var(--primary-border);
  font-size: 12px;
  color: var(--primary-hover);
}

.bs-acts {
  display: flex;
  align-items: center;
  gap: 5px;
}

.hc-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--primary-hover);
  cursor: pointer;
}

.mini-action-btn {
  height: 26px;
  padding: 0 9px;
  border-radius: 6px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text-2);
  font-size: 11.6px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.mini-action-btn.primary {
  background: var(--green);
  border-color: var(--green-text);
  color: #ffffff;
}

.mini-action-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.batch-chk {
  flex-shrink: 0;
  width: 14px;
  height: 14px;
  accent-color: var(--primary);
  cursor: pointer;
}

.col-list {
  border-right: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--subtle-2);
}

.list-filter {
  padding: 9px 10px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.list-select,
.list-search {
  width: 100%;
  height: 30px;
  padding: 0 9px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  font-size: 12.4px;
  background: var(--subtle-2);
  color: var(--text);
  min-width: 0;
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s;
}

.list-select:focus,
.list-search:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(108, 97, 138, 0.16);
}

.status-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background: var(--subtle-2);
  border: 1px solid var(--border-subtle);
  padding: 2px;
  border-radius: 8px;
  gap: 2px;
}

.ltab {
  border: none;
  background: transparent;
  height: 26px;
  padding: 0 4px;
  border-radius: 6px;
  font-size: 11.8px;
  font-weight: 500;
  color: var(--muted);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  white-space: nowrap;
  transition: all 0.14s ease;
}

.ltab:hover {
  color: var(--text);
}

.ltab.active {
  background: var(--surface);
  color: var(--primary-hover);
  font-weight: 700;
  box-shadow: var(--shadow-xs);
}

.ltab-cnt {
  font-size: 10.4px;
  background: var(--primary-soft);
  color: var(--primary-hover);
  padding: 0 5px;
  border-radius: 99px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.filter-subrow {
  display: flex;
  align-items: center;
  gap: 5px;
}

.sort-btn {
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  border-radius: 6px;
  font-size: 11.6px;
  font-weight: 500;
  color: var(--text-2);
  cursor: pointer;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.sort-btn:hover {
  background: var(--subtle);
  color: var(--text);
}

.queue-err-box {
  margin: 8px 10px 0;
  padding: 9px 11px;
  border-radius: 8px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.2px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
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
  padding: 44px 16px;
  text-align: center;
  color: var(--muted);
  font-size: 13px;
}

.stu-item {
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: 9px;
  cursor: pointer;
  background: var(--surface);
  transition:
    background-color 0.14s ease,
    border-color 0.14s ease,
    box-shadow 0.14s ease;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.stu-item:hover {
  border-color: var(--primary-border);
  background: #fcfafe;
  box-shadow: var(--shadow-xs);
}

.stu-item.active {
  background: var(--primary-soft);
  border-color: var(--primary);
  box-shadow: 0 0 0 1px rgba(108, 97, 138, 0.2), var(--shadow-xs);
}

.si-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.si-stu {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
  overflow: hidden;
}

.si-name {
  flex: 1;
  min-width: 0;
  font-weight: 700;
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

.ai-score-tag {
  font-size: 12.6px;
  font-weight: 700;
  color: var(--primary-hover);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  flex-shrink: 0;
}

.ai-score-tag.low {
  color: var(--amber-text);
}

.si-sub {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 11.6px;
  color: var(--muted);
  gap: 6px;
  min-width: 0;
}

.si-prob {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.si-pass {
  flex-shrink: 0;
  font-weight: 600;
  color: var(--red-text);
  font-variant-numeric: tabular-nums;
}

.si-pass.all {
  color: var(--green-text);
}

.queue-pagination {
  padding: 9px 10px;
  border-top: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  justify-content: center;
}

.mode-switch {
  display: inline-flex;
  background: var(--subtle);
  padding: 2px;
  border-radius: 8px;
  border: 1px solid var(--border-subtle);
  gap: 2px;
}

.ms-btn {
  border: none;
  background: transparent;
  color: var(--text-2);
  height: 28px;
  padding: 0 10px;
  border-radius: 6px;
  font-size: 12.2px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.ms-btn.active {
  background: var(--surface);
  color: var(--primary);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.ms-cnt {
  background: var(--primary);
  color: #fff;
  font-size: 10.5px;
  padding: 0 5px;
  border-radius: 999px;
  line-height: 15px;
}

@media (max-width: 960px) {
  .queue-page {
    height: auto;
    overflow: visible;
  }
  .review-layout {
    grid-template-columns: 1fr;
    height: auto;
    overflow: visible;
  }
  .col-list {
    max-height: 360px;
  }
}
</style>
