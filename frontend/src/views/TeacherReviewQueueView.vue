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
import { formatLanguageLabel, formatShortDateTime } from "@/utils/format";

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
    if (highConfidenceOnly.value && !isHighConfidenceItem(item)) return false;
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

async function fetchQueue(preferredNextSubmissionId?: string | null): Promise<void> {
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
    queueItems.value = res.items;
    selectedBatchIds.value = [];
    totalItems.value = res.total;
    pendingTotalCount.value = res.pending_total_count;

    const targetId = preferredNextSubmissionId ?? selectedSubmissionId.value;
    if (targetId && res.items.some((x) => x.submission_id === targetId)) {
      pinnedDirectItem.value = null;
      selectSubmission(targetId);
      return;
    }

    if (preferredNextSubmissionId) {
      // 从 URL query 指定直跳但不在当前页，直接拉取该提交报告进行定位
      try {
        const directReport = await getTeacherSubmissionReportApi(preferredNextSubmissionId);
        const tabForReport = parseValidStatusTab(directReport.status);
        if (tabForReport && tabForReport !== activeStatus.value) {
          activeStatus.value = tabForReport;
          const retryRes = await getTeacherReviewQueueApi({
            assignment_id: selectedAssignmentId.value || undefined,
            status: tabForReport,
            page: 1,
            page_size: pageSize.value,
          });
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
        pinnedDirectItem.value = null;
      }
    }

    pinnedDirectItem.value = null;
    if (res.items.length > 0) {
      selectSubmission(res.items[0].submission_id);
    } else {
      selectedSubmissionId.value = null;
      activeReport.value = null;
      activeAssignmentDetail.value = null;
    }
  } catch (err: unknown) {
    queueError.value = getApiErrorMessage(err, "加载待核验队列失败，请检查网络连接");
  } finally {
    loadingQueue.value = false;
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

function handleStatusTabChange(nextTab: QueueStatusTab): void {
  if (activeStatus.value === nextTab) return;
  activeStatus.value = nextTab;
  page.value = 1;
  pinnedDirectItem.value = null;
  selectedSubmissionId.value = null;
  activeReport.value = null;
  activeAssignmentDetail.value = null;
  void syncUrlQueryWithState();
  void fetchQueue();
}

function handleAssignmentFilterChange(): void {
  page.value = 1;
  pinnedDirectItem.value = null;
  selectedSubmissionId.value = null;
  void syncUrlQueryWithState();
  void fetchQueue();
}

function handlePageChange(nextPage: number): void {
  page.value = nextPage;
  pinnedDirectItem.value = null;
  selectedSubmissionId.value = null;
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
    >
      <template #actions>
        <div class="mode-switch" role="tablist" aria-label="核验模式切换">
          <button
            type="button"
            class="ms-btn"
            :class="{ active: reviewMode === 'sets' }"
            @click="reviewMode = 'sets'"
          >
            套题整组核验
            <span v-if="setPendingTotalCount > 0" class="ms-cnt">{{ setPendingTotalCount }}</span>
          </button>
          <button
            type="button"
            class="ms-btn"
            :class="{ active: reviewMode === 'single' }"
            @click="reviewMode = 'single'"
          >
            独立课程题核验
            <span v-if="pendingTotalCount > 0" class="ms-cnt">{{ pendingTotalCount }}</span>
          </button>
        </div>

        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          :disabled="loadingQueue"
          @click="reviewMode === 'sets' ? setReviewPanelRef?.refresh() : fetchQueue()"
        >
          刷新队列
        </button>
      </template>
    </TeacherTopbar>

    <TeacherSetReviewPanel
      v-if="reviewMode === 'sets'"
      ref="setReviewPanelRef"
      @pending-count-change="setPendingTotalCount = $event"
    />

    <main v-else class="review-layout">
      <!-- ==================== 左列：待审 / 已审提交队列面板 ==================== -->
      <aside class="col-list">
        <div class="list-filter">
          <div class="filter-select-stack">
            <select
              v-if="teacherClasses.length > 0"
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
              <span
                v-if="tab.key === 'pending_teacher'"
                class="ltab-cnt"
              >
                {{ pendingTotalCount }}
              </span>
            </button>
          </div>

          <div class="filter-subrow">
            <input
              v-model="searchKeyword"
              class="list-search"
              type="text"
              placeholder="搜索姓名 / 学号..."
            />
            <button
              type="button"
              class="sort-btn"
              :title="sortLowScoreFirst ? '当前按 AI 低分优先排序' : '当前按提交时间排序'"
              @click="sortLowScoreFirst = !sortLowScoreFirst"
            >
              <span>{{ sortLowScoreFirst ? "低分优先" : "时间顺序" }}</span>
              <AppIcon :name="sortLowScoreFirst ? 'arrow-up' : 'arrow-up-down'" :size="12" />
            </button>
          </div>

          <div v-if="activeStatus === 'pending_teacher'" class="batch-toolbar">
            <label class="hc-toggle" title="仅显示全量用例通过、非降级且 AI 建议分 ≥ 90 的高置信提交">
              <input v-model="highConfidenceOnly" type="checkbox" />
              <span>仅看高置信 (≥90全过)</span>
            </label>

            <div class="batch-btns">
              <button
                type="button"
                class="mini-action-btn"
                :disabled="selectablePendingIds.length === 0"
                @click="toggleSelectAllVisiblePending"
              >
                {{ allVisiblePendingSelected ? "取消全选" : "全选本页" }}
              </button>
              <button
                type="button"
                class="mini-action-btn primary"
                :disabled="selectedBatchIds.length === 0 || batchApproving"
                @click="handleBatchApprove"
              >
                {{
                  batchApproving
                    ? "批量处理中..."
                    : `批量通过 (${selectedBatchIds.length})`
                }}
              </button>
            </div>
          </div>

          <div class="superseded-hint">
            <AppIcon name="diff" :size="12" />
            <span>仅展示最新有效版本（已自动隐藏旧版覆盖记录 · Alt+↑/↓ 快速切换）</span>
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
                <span class="si-name">{{ item.student_display_name }}</span>
                <span v-if="item.student_no" class="si-no">{{ item.student_no }}</span>
                <span class="ver-chip">v{{ item.version_no }}</span>
              </div>

              <span
                v-if="item.status === 'correct'"
                class="ec-badge b-green"
              >
                <AppIcon name="check" :size="12" />
                {{ item.final_score ?? item.ai_score }} 分
              </span>
              <span
                v-else-if="item.status === 'returned'"
                class="ec-badge b-amber"
              >
                <AppIcon name="undo" :size="12" />
                已退回
              </span>
              <span
                v-else
                class="ai-score-tag"
                :class="{ low: item.ai_score < item.ai_pass_threshold + 10 }"
              >
                初审 {{ item.ai_score }} 分
              </span>
            </div>

            <div class="si-sub">
              <span class="si-prob" :title="item.assignment_title">
                {{ item.assignment_title }}
              </span>
              <span
                class="si-pass"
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
                通过
              </span>
            </div>

            <div class="si-foot">
              <div class="si-flags">
                <span class="lang-mini ec-mono">{{ formatLanguageLabel(item.language) }}</span>
                <span v-if="item.prev_submission_id" class="flag-mini diff">可对比前版</span>
                <span v-if="item.guardrail_triggered" class="flag-mini warn">护栏触发</span>
                <span v-if="item.is_degraded" class="flag-mini warn">降级</span>
              </div>
              <span class="si-time">{{ formatShortDateTime(item.submitted_at) }}</span>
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
  grid-template-columns: clamp(256px, 22vw, 310px) 1fr;
  background: var(--surface);
  overflow: hidden;
}

.filter-select-stack {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.batch-toolbar {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 7px 9px;
  border-radius: 8px;
  background: var(--primary-soft);
  border: 1px solid var(--primary-border);
}

.hc-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.6px;
  font-weight: 600;
  color: var(--primary-hover);
  cursor: pointer;
}

.batch-btns {
  display: flex;
  align-items: center;
  gap: 6px;
}

.mini-action-btn {
  flex: 1;
  height: 26px;
  border-radius: 6px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  color: var(--text-2);
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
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
  min-height: 0;
  background: #f8fafd;
}

.list-filter {
  padding: 12px 13px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.list-select,
.list-search {
  width: 100%;
  height: 33px;
  padding: 0 10px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  font-size: 12.8px;
  background: #fafbfd;
  color: var(--text);
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s;
}

.list-select:focus,
.list-search:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.status-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background: var(--subtle);
  border: 1px solid var(--border-subtle);
  padding: 3px;
  border-radius: 9px;
  gap: 3px;
}

.ltab {
  border: none;
  background: transparent;
  padding: 5.5px 4px;
  border-radius: 6.5px;
  font-size: 12.2px;
  font-weight: 500;
  color: var(--muted);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  transition: all 0.14s ease;
}

.ltab:hover {
  color: var(--text);
}

.ltab.active {
  background: var(--surface);
  color: var(--text);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.ltab-cnt {
  font-size: 10.8px;
  background: var(--primary-soft);
  color: var(--primary);
  padding: 0 5px;
  border-radius: 99px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.filter-subrow {
  display: flex;
  align-items: center;
  gap: 6px;
}

.sort-btn {
  height: 33px;
  padding: 0 9px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  border-radius: 8px;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-2);
  cursor: pointer;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  transition: background-color 0.14s, color 0.14s, border-color 0.14s;
}

.sort-btn:hover {
  background: var(--subtle);
  border-color: #94a3b8;
  color: var(--text);
}

.superseded-hint {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 11.4px;
  color: var(--muted);
  background: #f4f7fb;
  border: 1px solid var(--border-subtle);
  padding: 6px 9px;
  border-radius: 7px;
  line-height: 1.48;
}

.superseded-hint code {
  font-size: 10.8px;
  padding: 0 4px;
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
  padding: 11px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  cursor: pointer;
  background: var(--surface);
  transition:
    background-color 0.14s ease,
    border-color 0.14s ease,
    box-shadow 0.14s ease;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.stu-item:hover {
  border-color: #cbd5e1;
  background: #fcfdff;
  box-shadow: var(--shadow-xs);
}

.stu-item.active {
  background: #f5f9ff;
  border-color: var(--primary);
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.2), var(--shadow-xs);
}

.si-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
}

.si-stu {
  display: flex;
  align-items: center;
  gap: 5px;
  font-weight: 600;
  font-size: 13.2px;
  color: var(--text);
  min-width: 0;
  overflow: hidden;
}

.si-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.si-no {
  font-weight: 400;
  font-size: 11.2px;
  color: var(--muted);
  font-family: var(--mono);
  white-space: nowrap;
  flex-shrink: 0;
}

.ver-chip {
  font-family: var(--mono);
  font-size: 10.6px;
  font-weight: 700;
  color: var(--primary);
  background: rgba(108, 97, 138, 0.12);
  padding: 0 5px;
  border-radius: 5px;
  white-space: nowrap;
  flex-shrink: 0;
}

.ai-score-tag {
  font-size: 12.4px;
  font-weight: 700;
  color: var(--primary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.ai-score-tag.low {
  color: var(--amber-text);
}

.si-sub {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  color: var(--text-2);
  gap: 6px;
}

.si-prob {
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
  font-weight: 600;
  color: var(--green-text);
}

.si-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 2px;
}

.si-flags {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.lang-mini {
  font-size: 10.8px;
  color: var(--text-2);
  background: var(--subtle);
  padding: 1px 6px;
  border-radius: 4px;
}

.flag-mini {
  font-size: 10.6px;
  padding: 1px 5.5px;
  border-radius: 4px;
  font-weight: 600;
}

.flag-mini.diff {
  background: #e0f2fe;
  color: #0369a1;
}

.flag-mini.warn {
  background: var(--amber-soft);
  color: var(--amber-text);
}

.si-time {
  font-size: 11.2px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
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
