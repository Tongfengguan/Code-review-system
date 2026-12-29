<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type {
  AssignmentListItemResponse,
  StudentAssignmentDetailResponse,
  StudentReviewReportDetailResponse,
  SubmissionHistoryItemResponse,
} from "@/types/api";
import {
  getStudentAssignmentDetailApi,
  getStudentSubmissionReportApi,
  listAssignmentsApi,
  listMySubmissionsApi,
} from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import { useMonacoBridge } from "@/composables/useMonacoBridge";
import { useWorkbenchReviewStream } from "@/composables/useWorkbenchReviewStream";
import { getApiErrorMessage } from "@/utils/browser";
import {
  defaultFilenameForLanguage,
  formatEntryModeHint,
  formatLanguageLabel,
  getStudentStatusBadge,
  isPastDeadline,
} from "@/utils/format";
import LeaderboardDrawer from "@/components/LeaderboardDrawer.vue";
import SolutionForumDrawer from "@/components/SolutionForumDrawer.vue";
import VersionDiffModal from "@/components/VersionDiffModal.vue";
import MascotFeedbackPopup, { type MascotPopupKind } from "@/components/MascotFeedbackPopup.vue";
import AppIcon, { type AppIconName } from "@/components/AppIcon.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import EditorToolbar from "@/components/review/EditorToolbar.vue";
import ProblemStatementPane from "@/components/workbench/ProblemStatementPane.vue";
import StudentCustomRunnerDock from "@/components/workbench/StudentCustomRunnerDock.vue";
import WorkbenchFeedbackPane from "@/components/workbench/WorkbenchFeedbackPane.vue";

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();

const assignmentId = computed<string>(() => String(route.params.assignmentId ?? ""));

const loadingPage = ref<boolean>(false);
const pageError = ref<string>("");
const hallAssignments = ref<AssignmentListItemResponse[]>([]);
const assignment = shallowRef<StudentAssignmentDetailResponse | null>(null);
const historyList = ref<SubmissionHistoryItemResponse[]>([]);

const editorHostRef = ref<HTMLDivElement | null>(null);
const editorCode = ref<string>("");
const draftSavedHint = ref<string>("草稿实时自动保存");
const leftProblemCollapsed = ref<boolean>(false);
const rightFeedbackCollapsed = ref<boolean>(true);
const leftPaneTab = ref<"problem" | "std">("problem");

const viewingSubmissionId = ref<string | null>(null);
const loadingReport = ref<boolean>(false);

const diffModalOpen = ref<boolean>(false);
const diffBaseId = ref<string | null>(null);
const diffTargetId = ref<string | null>(null);
const leaderboardOpen = ref<boolean>(false);
const solutionDrawerOpen = ref<boolean>(false);

const mascotPopup = ref<{
  visible: boolean;
  kind: MascotPopupKind;
  title: string;
  subtitle: string;
  scoreBadge: string;
}>({
  visible: false,
  kind: "pass",
  title: "",
  subtitle: "",
  scoreBadge: "",
});

function triggerMascotPopup(
  kind: MascotPopupKind,
  title: string,
  subtitle: string,
  scoreBadge = ""
): void {
  mascotPopup.value.visible = false;
  void nextTick(() => {
    mascotPopup.value = { visible: true, kind, title, subtitle, scoreBadge };
  });
}

function draftStorageKey(asgId: string): string {
  return `educode_student_draft_${authStore.user?.id ?? "anon"}_${asgId}`;
}

function readLocalDraft(asgId: string): string | null {
  return typeof window === "undefined" ? null : window.localStorage.getItem(draftStorageKey(asgId));
}

function saveLocalDraft(asgId: string, code: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(draftStorageKey(asgId), code);
  draftSavedHint.value = "草稿已自动保存";
}

const currentFilename = computed<string>(() =>
  assignment.value ? defaultFilenameForLanguage(assignment.value.language) : "solution.py"
);

const deadlineExpired = computed<boolean>(() =>
  assignment.value ? isPastDeadline(assignment.value.deadline) : false
);

const isPublicTraining = computed<boolean>(() => Boolean(assignment.value?.is_public_training));

const isLockedCorrect = computed<boolean>(() => {
  if (isPublicTraining.value) return false;
  return Boolean(
    assignment.value?.is_locked_correct ||
      assignment.value?.my_latest_status === "correct" ||
      assignment.value?.set_context?.is_set_locked
  );
});

const isPublicTrainingAC = computed<boolean>(
  () =>
    isPublicTraining.value &&
    Boolean(assignment.value?.is_locked_correct || assignment.value?.my_latest_status === "correct")
);

const setContext = computed(() => assignment.value?.set_context ?? null);

// 可拖拽三栏宽度持久化（默认左 28% / 右 32%，收起时自动让渡给中间编辑器）
const SPLIT_STORAGE_KEY = "educode_workbench_split_v1";
function readSavedSplit(): { left: number; right: number } {
  if (typeof window === "undefined") return { left: 28, right: 32 };
  try {
    const raw = window.localStorage.getItem(SPLIT_STORAGE_KEY);
    if (!raw) return { left: 28, right: 32 };
    const parsed = JSON.parse(raw) as { left?: number; right?: number };
    const left = Number(parsed.left);
    const right = Number(parsed.right);
    if (Number.isFinite(left) && Number.isFinite(right)) {
      return {
        left: Math.min(44, Math.max(20, left)),
        right: Math.min(46, Math.max(22, right)),
      };
    }
  } catch {
    // ignore
  }
  return { left: 28, right: 32 };
}

const savedSplit = readSavedSplit();
const leftPanePct = ref<number>(savedSplit.left);
const rightPanePct = ref<number>(savedSplit.right);
const wbMainRef = ref<HTMLElement | null>(null);
const draggingSplit = ref<"left" | "right" | null>(null);
let cleanupSplitDrag: (() => void) | null = null;

function saveSplitPrefs(): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(
    SPLIT_STORAGE_KEY,
    JSON.stringify({ left: Math.round(leftPanePct.value), right: Math.round(rightPanePct.value) })
  );
}

function startSplitDrag(side: "left" | "right", ev: MouseEvent): void {
  ev.preventDefault();
  cleanupSplitDrag?.();
  draggingSplit.value = side;
  const onMove = (moveEv: MouseEvent) => {
    const container = wbMainRef.value;
    if (!container) return;
    const rect = container.getBoundingClientRect();
    if (rect.width <= 0) return;
    if (side === "left") {
      const pct = ((moveEv.clientX - rect.left) / rect.width) * 100;
      leftPanePct.value = Math.min(46, Math.max(18, pct));
    } else {
      const pct = ((rect.right - moveEv.clientX) / rect.width) * 100;
      rightPanePct.value = Math.min(46, Math.max(22, pct));
    }
  };
  const detach = () => {
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    if (cleanupSplitDrag === detach) {
      cleanupSplitDrag = null;
    }
  };
  const onUp = () => {
    draggingSplit.value = null;
    saveSplitPrefs();
    detach();
  };
  cleanupSplitDrag = detach;
  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);
}

onBeforeUnmount(() => {
  cleanupSplitDrag?.();
  draggingSplit.value = null;
});

const wbMainGridStyle = computed<Record<string, string>>(() => {
  const showL = !leftProblemCollapsed.value;
  const showR = !rightFeedbackCollapsed.value;
  if (showL && showR) {
    const l = Math.min(40, Math.max(20, leftPanePct.value));
    const r = Math.min(42, Math.max(22, rightPanePct.value));
    const m = Math.max(28, 100 - l - r);
    return {
      gridTemplateColumns: `minmax(220px, ${l}fr) 6px minmax(300px, ${m}fr) 6px minmax(260px, ${r}fr)`,
    };
  }
  if (!showL && showR) {
    const r = Math.min(46, Math.max(24, rightPanePct.value));
    return {
      gridTemplateColumns: `minmax(320px, ${100 - r}fr) 6px minmax(260px, ${r}fr)`,
    };
  }
  if (showL && !showR) {
    const l = Math.min(44, Math.max(22, leftPanePct.value));
    return {
      gridTemplateColumns: `minmax(240px, ${l}fr) 6px minmax(340px, ${100 - l}fr)`,
    };
  }
  return { gridTemplateColumns: "1fr" };
});

const customRunnerDockRef = ref<InstanceType<typeof StudentCustomRunnerDock> | null>(null);

interface SwitcherOptionItem {
  id: string;
  label: string;
}

const navItems = computed<SwitcherOptionItem[]>(() => {
  if (setContext.value && setContext.value.siblings.length > 0) {
    return setContext.value.siblings.map((s, idx) => {
      const mark = s.needs_revision ? " [需修改]" : s.is_ai_passed ? " ✓" : "";
      return {
        id: s.assignment_id,
        label: `题${idx + 1}: ${s.title} (${s.weight_percent}%)${mark}`,
      };
    });
  }
  return hallAssignments.value.map((a) => ({ id: a.id, label: a.title }));
});

const isViewingSnapshot = computed<boolean>(() => viewingSubmissionId.value !== null);

const monaco = useMonacoBridge(editorHostRef, {
  initialTheme: "vs-dark",
  initialFontSize: 13.5,
  onChange: (nextCode) => {
    editorCode.value = nextCode;
    if (!isViewingSnapshot.value && assignment.value) {
      saveLocalDraft(assignment.value.id, nextCode);
    }
  },
  onCtrlEnter: () => {
    if (canDryRun.value) {
      void review.handleDryRun(canDryRun.value);
    }
  },
});
const editorTheme = monaco.editorTheme;

async function refreshHistoryList(targetAssignmentId: string): Promise<void> {
  const [mySubs, latestDetail] = await Promise.all([
    listMySubmissionsApi(targetAssignmentId),
    getStudentAssignmentDetailApi(targetAssignmentId),
  ]);
  historyList.value = [...mySubs].sort((a, b) => b.version_no - a.version_no);
  assignment.value = latestDetail;
}

const review = useWorkbenchReviewStream({
  assignment,
  currentFilename,
  getSourceCode: () => monaco.getValue() ?? editorCode.value,
  syncAnnotations: (anns) => monaco.syncAnnotations(anns),
  clearAnnotations: () => monaco.clearAnnotations(),
  onExpandFeedback: () => {
    rightFeedbackCollapsed.value = false;
  },
  onTriggerMascot: triggerMascotPopup,
  onRefreshHistory: refreshHistoryList,
  onConflictReload: () => {
    void loadWorkbenchData(assignmentId.value);
  },
});

const editorReadOnly = computed<boolean>(
  () => isLockedCorrect.value || isViewingSnapshot.value || review.isStreaming.value
);

const canDryRun = computed<boolean>(
  () =>
    Boolean(assignment.value) &&
    !isViewingSnapshot.value &&
    !review.isDryRunning.value &&
    !review.isStreaming.value
);

const canSubmitReview = computed<boolean>(
  () =>
    Boolean(assignment.value) &&
    !isLockedCorrect.value &&
    !deadlineExpired.value &&
    !isViewingSnapshot.value &&
    !review.isDryRunning.value &&
    !review.isStreaming.value
);

const lockOrDeadlineBanner = computed<{
  type: "correct" | "expired" | "snapshot";
  icon: AppIconName;
  text: string;
} | null>(() => {
  if (isViewingSnapshot.value) {
    const hit = historyList.value.find((h) => h.id === viewingSubmissionId.value);
    return {
      type: "snapshot",
      icon: "clock",
      text: `正在回看历史提交版本 v${hit?.version_no ?? "?"}（只读快照模式）`,
    };
  }
  if (setContext.value?.is_set_locked) {
    return {
      type: "correct",
      icon: "lock",
      text:
        setContext.value.set_status === "correct"
          ? `所属套题《${setContext.value.set_title}》已通过教师人工终审，本题代码已锁定归档`
          : `所属套题《${setContext.value.set_title}》已整组提交待教师终审，审核完成前不可修改提交`,
    };
  }
  if (isPublicTrainingAC.value) {
    return {
      type: "correct",
      icon: "check",
      text: "本题已通过全部样例（AC），参考答案与题解区已解锁，你仍可继续优化代码重新评测",
    };
  }
  if (isLockedCorrect.value) {
    const fs = assignment.value?.my_final_score ?? review.activeFinalScore.value;
    return {
      type: "correct",
      icon: "lock",
      text: `本题已通过教师人工终审${fs != null ? `（核定成绩 ${fs} 分）` : ""}，代码已锁定归档`,
    };
  }
  if (deadlineExpired.value) {
    return {
      type: "expired",
      icon: "alarm-clock",
      text: "本题已过截止时间，现仅支持在线自测公开用例，不可提交正式初审",
    };
  }
  return null;
});

const currentNavIndex = computed<number>(() =>
  navItems.value.findIndex((a) => a.id === assignmentId.value)
);

let workbenchLoadSeq = 0;

async function loadWorkbenchData(targetAssignmentId: string): Promise<void> {
  if (!targetAssignmentId) return;
  const seq = ++workbenchLoadSeq;
  if (review.isStreaming.value) {
    review.handleAbortReview(true);
  }

  loadingPage.value = true;
  pageError.value = "";
  viewingSubmissionId.value = null;
  rightFeedbackCollapsed.value = true;
  mascotPopup.value.visible = false;
  review.resetFeedbackState();

  try {
    const [detail, mySubs, allList] = await Promise.all([
      getStudentAssignmentDetailApi(targetAssignmentId),
      listMySubmissionsApi(targetAssignmentId),
      hallAssignments.value.length > 0
        ? Promise.resolve(hallAssignments.value)
        : listAssignmentsApi(),
    ]);
    if (seq !== workbenchLoadSeq) return;

    assignment.value = detail;
    hallAssignments.value = allList.filter((a) => a.is_published);
    historyList.value = [...mySubs].sort((a, b) => b.version_no - a.version_no);

    let initialSource = readLocalDraft(targetAssignmentId);
    let latestReport: StudentReviewReportDetailResponse | null = null;
    const latestWithReport = historyList.value.find(
      (h) => h.status !== "failed" && h.status !== "ai_reviewing"
    );

    if (latestWithReport) {
      try {
        const fetchedLatest = await getStudentSubmissionReportApi(latestWithReport.id);
        if (seq !== workbenchLoadSeq) return;
        latestReport = fetchedLatest;
        if (detail.is_locked_correct || initialSource === null) {
          initialSource = latestReport.source_code;
        }
      } catch {
        if (seq !== workbenchLoadSeq) return;
        // 若历史记录无报告，回退草稿或 starter_code
      }
    }

    const codeToLoad = initialSource ?? detail.starter_code;
    editorCode.value = codeToLoad;
    await monaco.mountOrLoad(codeToLoad, detail.language, undefined, editorReadOnly.value);
    if (seq !== workbenchLoadSeq) return;

    const requestedSubId =
      typeof route.query.submission_id === "string" ? route.query.submission_id.trim() : "";
    if (requestedSubId) {
      try {
        const targetRep = await getStudentSubmissionReportApi(requestedSubId);
        if (seq !== workbenchLoadSeq) return;
        viewingSubmissionId.value = targetRep.submission_id;
        rightFeedbackCollapsed.value = false;
        monaco.loadSource(targetRep.source_code, targetRep.language);
        review.applyReportToFeedbackState(targetRep);
      } catch {
        if (seq !== workbenchLoadSeq) return;
        if (latestReport) {
          review.applyReportToFeedbackState(latestReport);
        }
      }
    } else if (latestReport) {
      review.applyReportToFeedbackState(latestReport);
    }
  } catch (err: unknown) {
    if (seq !== workbenchLoadSeq) return;
    pageError.value = getApiErrorMessage(err, "加载作业工作台失败，请稍后重试");
  } finally {
    if (seq === workbenchLoadSeq) {
      loadingPage.value = false;
    }
  }
}

watch(editorReadOnly, (ro) => {
  monaco.setReadOnly(ro);
});

watch(assignmentId, (nextId) => {
  leftPaneTab.value = "problem";
  if (nextId) {
    void loadWorkbenchData(nextId);
  }
});

function handleSwitchAssignment(nextId: string): void {
  if (nextId && nextId !== assignmentId.value) {
    void router.push(`/workbench/${encodeURIComponent(nextId)}`);
  }
}

function stepNeighborAssignment(delta: number): void {
  const idx = currentNavIndex.value;
  if (idx < 0) return;
  const target = navItems.value[idx + delta];
  if (target) handleSwitchAssignment(target.id);
}

const backParentMeta = computed<{ label: string; path: string }>(() => {
  if (setContext.value) {
    return {
      label: "← 返回套题",
      path: `/sets/${encodeURIComponent(setContext.value.set_id)}`,
    };
  }
  const fromQuery = typeof route.query.from === "string" ? route.query.from : "";
  if (fromQuery === "profile") {
    return { label: "← 个人中心", path: "/profile?tab=submissions" };
  }
  if (fromQuery === "problems" || assignment.value?.is_public_training || !setContext.value) {
    return { label: "← 公开题库", path: "/problems" };
  }
  return { label: "← 作业大厅", path: "/hall" };
});

function goBackParent(): void {
  void router.push(backParentMeta.value.path);
}

async function handleResetStarter(): Promise<void> {
  if (!assignment.value || editorReadOnly.value) return;
  try {
    await ElMessageBox.confirm(
      "确定恢复为本题初始代码模板吗？当前编辑器中的草稿将被覆盖。",
      "恢复初始模板",
      { confirmButtonText: "确认恢复", cancelButtonText: "取消", type: "warning" }
    );
    const tpl = assignment.value.starter_code;
    editorCode.value = tpl;
    saveLocalDraft(assignment.value.id, tpl);
    monaco.loadSource(tpl, assignment.value.language);
    ElMessage.success("已恢复为初始代码模板");
  } catch {
    // 用户取消
  }
}

async function handleInspectHistoryVersion(item: SubmissionHistoryItemResponse): Promise<void> {
  if (review.isStreaming.value || !assignment.value) return;
  rightFeedbackCollapsed.value = false;
  loadingReport.value = true;
  try {
    const report = await getStudentSubmissionReportApi(item.id);
    viewingSubmissionId.value = item.id;
    monaco.loadSource(report.source_code, report.language);
    review.applyReportToFeedbackState(report);
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "该历史提交暂无可回看的评审报告"));
  } finally {
    loadingReport.value = false;
  }
}

async function handleBackToDraft(): Promise<void> {
  if (!assignment.value) return;
  viewingSubmissionId.value = null;
  const savedDraft = readLocalDraft(assignment.value.id) ?? assignment.value.starter_code;
  editorCode.value = savedDraft;
  monaco.loadSource(savedDraft, assignment.value.language);

  const latestWithReport = historyList.value.find(
    (h) => h.status !== "failed" && h.status !== "ai_reviewing"
  );
  if (latestWithReport) {
    try {
      const latestReport = await getStudentSubmissionReportApi(latestWithReport.id);
      review.applyReportToFeedbackState(latestReport);
      return;
    } catch {
      // fall through
    }
  }
  review.resetFeedbackState();
}

function openHistoryDiff(baseId?: string, targetId?: string): void {
  if (historyList.value.length < 2) {
    ElMessage.info("至少需要 2 次历史提交记录才能对比代码差异");
    return;
  }
  diffBaseId.value = baseId ?? historyList.value[1].id;
  diffTargetId.value = targetId ?? historyList.value[0].id;
  diffModalOpen.value = true;
}

onMounted(() => {
  if (assignmentId.value) {
    void loadWorkbenchData(assignmentId.value);
  }
});
</script>

<template>
  <div class="wb-shell">
    <!-- 顶部工作台导航栏 -->
    <header class="wb-topbar">
      <div class="wb-top-l">
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="goBackParent">
          {{ backParentMeta.label }}
        </button>

        <button
          type="button"
          class="nav-arrow"
          :disabled="currentNavIndex <= 0"
          title="上一题"
          @click="stepNeighborAssignment(-1)"
        >
          &lt;
        </button>

        <el-select
          :model-value="navItems.some((n) => n.id === assignmentId) ? assignmentId : ''"
          size="small"
          class="prob-switcher"
          :placeholder="assignment?.title || '加载题目...'"
          @change="handleSwitchAssignment"
        >
          <el-option
            v-for="item in navItems"
            :key="item.id"
            :label="item.label"
            :value="item.id"
          />
        </el-select>

        <button
          type="button"
          class="nav-arrow"
          :disabled="currentNavIndex < 0 || currentNavIndex >= navItems.length - 1"
          title="下一题"
          @click="stepNeighborAssignment(1)"
        >
          &gt;
        </button>

        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          @click="leftProblemCollapsed = !leftProblemCollapsed"
        >
          <template v-if="leftProblemCollapsed">
            展开题面
            <AppIcon name="chevron-right" :size="13" />
          </template>
          <template v-else>
            <AppIcon name="chevron-left" :size="13" />
            收起题面
          </template>
        </button>
      </div>

      <div class="wb-top-c">
        <button
          type="button"
          class="ec-btn"
          :disabled="!canDryRun"
          title="快捷键 Ctrl + Enter：仅在加固沙箱跑公开用例，0 AI Token 消耗，不计提交次数"
          @click="review.handleDryRun(canDryRun)"
        >
          <AppIcon v-if="!review.isDryRunning.value" name="play" :size="12" />
          {{ review.isDryRunning.value ? "试运行中..." : "一键试运行公开用例 (0 AI)" }}
          <span class="kbd-hint">Ctrl+↵</span>
        </button>

        <button
          v-if="!review.isStreaming.value"
          type="button"
          class="ec-btn ec-btn-green"
          :disabled="!canSubmitReview"
          @click="review.handleSubmitStreamReview(canSubmitReview)"
        >
          <AppIcon name="cloud-upload" :size="14" />
          {{ isPublicTraining ? "提交评测 (AC / WA)" : "提交 AI 初审" }}
        </button>

        <button
          v-else
          type="button"
          class="ec-btn ec-btn-danger"
          @click="review.handleAbortReview(false)"
        >
          <AppIcon name="x" :size="14" />
          中止初审
        </button>

        <button
          type="button"
          class="ec-btn ec-btn-sm"
          :disabled="historyList.length < 2"
          @click="openHistoryDiff()"
        >
          <AppIcon name="diff" :size="13" />
          历史版本与 Diff
        </button>
      </div>

      <div class="wb-top-r">
        <span v-if="draftSavedHint" class="draft-tip">
          <AppIcon name="dot" :size="10" />
          {{ draftSavedHint }}
        </span>
        <span
          v-if="setContext"
          class="ec-badge"
          :class="setContext.needs_revision ? 'b-amber' : setContext.is_ai_passed ? 'b-green' : 'b-blue'"
          :title="`所属套题：${setContext.set_title}（权重 ${setContext.weight_percent}%）`"
        >
          权重 {{ setContext.weight_percent }}% ·
          {{
            setContext.needs_revision
              ? "需修改"
              : setContext.is_ai_passed && setContext.best_ai_passed_score != null
                ? `最高 ${setContext.best_ai_passed_score.toFixed(1)} 分`
                : "未达标"
          }}
        </span>
        <span
          v-if="assignment"
          class="ec-badge"
          :class="
            isPublicTraining
              ? assignment.my_latest_status === 'correct'
                ? 'b-green'
                : assignment.my_latest_status === 'unsubmitted'
                  ? 'b-gray'
                  : 'b-red'
              : getStudentStatusBadge(assignment.my_latest_status).badgeClass
          "
        >
          <template v-if="isPublicTraining">
            {{
              assignment.my_latest_status === "correct"
                ? "AC · 已通过"
                : assignment.my_latest_status === "unsubmitted"
                  ? "未作答"
                  : "WA · 未通过"
            }}
          </template>
          <template v-else>
            <AppIcon
              :name="
                assignment.my_latest_status === 'correct' && assignment.my_final_score != null
                  ? 'check'
                  : getStudentStatusBadge(assignment.my_latest_status).icon
              "
              :size="12"
            />
            {{
              assignment.my_latest_status === "correct" && assignment.my_final_score != null
                ? `已通过 · ${assignment.my_final_score} 分`
                : getStudentStatusBadge(assignment.my_latest_status).label
            }}
          </template>
        </span>
        <button
          v-if="assignment"
          type="button"
          class="ec-btn ec-btn-sm"
          @click="solutionDrawerOpen = true"
        >
          题解区
        </button>
        <button
          v-if="assignment"
          type="button"
          class="ec-btn ec-btn-sm"
          @click="leaderboardOpen = true"
        >
          <AppIcon name="trophy" :size="13" />
          排行榜
        </button>
        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          @click="rightFeedbackCollapsed = !rightFeedbackCollapsed"
        >
          <template v-if="rightFeedbackCollapsed">
            <AppIcon name="chevron-left" :size="13" />
            展开反馈
          </template>
          <template v-else>
            收起反馈
            <AppIcon name="chevron-right" :size="13" />
          </template>
        </button>
      </div>
    </header>

    <ErrorBanner
      :message="pageError"
      retry-text="重试"
      variant="bar"
      @retry="loadWorkbenchData(assignmentId)"
    />

    <!-- 主工作区：左题面 + 可拖拽分割条 + 中 IDE 编辑器（含自定义输入自测） + 可拖拽分割条 + 右反馈面板 -->
    <main
      ref="wbMainRef"
      v-loading="loadingPage"
      class="wb-main"
      :class="{
        'is-dragging': draggingSplit !== null,
        'collapsed-left': leftProblemCollapsed && !rightFeedbackCollapsed,
        'collapsed-right': !leftProblemCollapsed && rightFeedbackCollapsed,
        'collapsed-both': leftProblemCollapsed && rightFeedbackCollapsed,
      }"
      :style="wbMainGridStyle"
    >
      <ProblemStatementPane
        v-show="!leftProblemCollapsed"
        v-model:active-tab="leftPaneTab"
        :assignment="assignment"
        :is-locked-correct="isLockedCorrect || isPublicTrainingAC"
      />

      <div
        v-show="!leftProblemCollapsed"
        class="wb-splitter"
        :class="{ active: draggingSplit === 'left' }"
        title="左右拖拽调节题面与编辑器宽度"
        @mousedown="startSplitDrag('left', $event)"
      ></div>

      <!-- 中栏：暗色 IDE 工具栏 + 懒加载 Monaco 代码编辑器 + 学生自定义输入自测坞 -->
      <section class="pane-editor" :class="{ 'ed-theme-light': editorTheme === 'vs' }">
        <EditorToolbar
          variant="student"
          :theme="editorTheme"
          @adjust-font="(delta) => monaco.adjustFontSize(delta)"
          @toggle-theme="monaco.toggleTheme()"
        >
          <template #left>
            <span v-if="assignment" class="lang-tag">
              {{ formatLanguageLabel(assignment.language) }}
            </span>
            <span class="file-tag">{{ currentFilename }}</span>
            <span v-if="assignment" class="mode-mini">
              {{ formatEntryModeHint(assignment.language, assignment.entry_signature) }}
            </span>
          </template>
          <template #actions-after>
            <button
              type="button"
              class="ec-ed-tool-btn"
              :disabled="editorReadOnly"
              @click="handleResetStarter"
            >
              <AppIcon name="rotate-ccw" :size="13" />
              恢复初始模板
            </button>
          </template>
        </EditorToolbar>

        <div
          v-if="lockOrDeadlineBanner"
          class="lock-banner"
          :class="`lb-${lockOrDeadlineBanner.type}`"
        >
          <span class="lock-banner-text">
            <AppIcon :name="lockOrDeadlineBanner.icon" :size="14" />
            {{ lockOrDeadlineBanner.text }}
          </span>
          <button
            v-if="isViewingSnapshot"
            type="button"
            class="ec-btn ec-btn-sm"
            @click="handleBackToDraft"
          >
            返回当前草稿继续编辑
          </button>
        </div>

        <div class="monaco-viewport">
          <div ref="editorHostRef" class="monaco-host"></div>
        </div>

        <StudentCustomRunnerDock
          v-if="assignment"
          ref="customRunnerDockRef"
          :assignment-id="assignment.id"
          :language="assignment.language"
          :filename="currentFilename"
          :public-test-cases="assignment.public_test_cases"
          :disabled="isViewingSnapshot || review.isStreaming.value"
          :get-source-code="() => monaco.getValue() ?? editorCode"
          @jump-line="(lineNo) => monaco.revealLine(lineNo)"
        />
      </section>

      <div
        v-show="!rightFeedbackCollapsed"
        class="wb-splitter"
        :class="{ active: draggingSplit === 'right' }"
        title="左右拖拽调节编辑器与反馈面板宽度"
        @mousedown="startSplitDrag('right', $event)"
      ></div>

      <WorkbenchFeedbackPane
        v-show="!rightFeedbackCollapsed"
        :loading-report="loadingReport"
        :assignment="assignment"
        :history-list="historyList"
        :viewing-submission-id="viewingSubmissionId"
        :feedback-mode="review.feedbackMode.value"
        :is-streaming="review.isStreaming.value"
        :stream-progress-msg="review.streamProgressMsg.value"
        :stream-guardrail-notice="review.streamGuardrailNotice.value"
        :dry-run-result="review.dryRunResult.value"
        :active-report-status="review.activeReportStatus.value"
        :active-version-no="review.activeVersionNo.value"
        :active-ai-score="review.activeAiScore.value"
        :active-final-score="review.activeFinalScore.value"
        :active-rubric-scores="review.activeRubricScores.value"
        :active-annotations="review.activeAnnotations.value"
        :active-summary-markdown="review.activeSummaryMarkdown.value"
        :active-static-result="review.activeStaticResult.value"
        :active-short-circuited="review.activeShortCircuited.value"
        :active-signature-gated="review.activeSignatureGated.value"
        :active-is-degraded="review.activeIsDegraded.value"
        :active-guardrail-audit="review.activeGuardrailAudit.value"
        :active-teacher-review="review.activeTeacherReview.value"
        :active-latency-ms="review.activeLatencyMs.value"
        :pipeline-steps="review.pipelineSteps.value"
        :displayed-public-cases="review.displayedPublicCases.value"
        :hidden-status-meta="review.hiddenStatusMeta.value"
        :displayed-sandbox-status="review.displayedSandboxStatus.value"
        :displayed-sandbox-stderr="review.displayedSandboxStderr.value"
        :displayed-public-summary="review.displayedPublicSummary.value"
        @collapse="rightFeedbackCollapsed = true"
        @jump-line="(lineNo) => monaco.revealLine(lineNo)"
        @inspect-history="handleInspectHistoryVersion"
        @open-diff="openHistoryDiff()"
      />
    </main>

    <VersionDiffModal
      v-model="diffModalOpen"
      :title="assignment ? `${assignment.title} · 历史版本差异对比` : '历史版本差异对比'"
      :language="assignment?.language ?? 'python'"
      :base-submission-id="diffBaseId"
      :target-submission-id="diffTargetId"
      :versions="historyList"
      :theme="editorTheme"
    />

    <LeaderboardDrawer
      v-model="leaderboardOpen"
      :assignment-id="assignment?.id ?? null"
      :assignment-title="assignment?.title"
    />

    <SolutionForumDrawer
      v-if="assignment"
      v-model="solutionDrawerOpen"
      :assignment-id="assignment.id"
      :assignment-title="assignment.title"
      :language="assignment.language"
      :default-code="editorCode"
    />

    <MascotFeedbackPopup
      :visible="mascotPopup.visible"
      :kind="mascotPopup.kind"
      :title="mascotPopup.title"
      :subtitle="mascotPopup.subtitle"
      :score-badge="mascotPopup.scoreBadge"
      @close="mascotPopup.visible = false"
    />
  </div>
</template>

<style scoped>
.wb-shell {
  height: 100vh;
  display: flex;
  flex-direction: column;
  background-color: var(--bg-deep);
  background-image:
    linear-gradient(to right, rgba(108, 97, 138, 0.045) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(108, 97, 138, 0.045) 1px, transparent 1px);
  background-size: 32px 32px;
  overflow: hidden;
}

.wb-topbar {
  min-height: 48px;
  height: auto;
  background: var(--topbar-bg);
  backdrop-filter: saturate(180%) blur(12px);
  border-bottom: 1.5px solid var(--border);
  padding: 5px 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 5px 6px;
  flex-shrink: 0;
  z-index: 20;
}

.wb-top-l {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 4px;
  min-width: 0;
  flex-shrink: 1;
}

.prob-switcher {
  width: clamp(110px, 11vw, 185px);
}

.nav-arrow {
  width: 29px;
  height: 29px;
  border: 1px solid var(--border-strong);
  background: var(--surface);
  border-radius: 7px;
  cursor: pointer;
  color: var(--text-2);
  display: grid;
  place-items: center;
  font-size: 13px;
  box-shadow: var(--shadow-xs);
  transition: background-color 0.14s, color 0.14s, border-color 0.14s;
}

.nav-arrow:hover:not(:disabled) {
  background: var(--subtle);
  border-color: #94a3b8;
  color: var(--text);
}

.nav-arrow:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.wb-top-c {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 6px;
  min-width: 0;
  flex-shrink: 0;
}

.kbd-hint {
  font-family: var(--mono);
  font-size: 10.8px;
  opacity: 0.78;
  padding: 1px 5px;
  border-radius: 4px;
  background: rgba(15, 23, 42, 0.06);
}

.wb-top-r {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 5px;
  font-size: 12.6px;
  min-width: 0;
  flex-shrink: 0;
  margin-left: auto;
}

.draft-tip {
  font-size: 11.8px;
  color: var(--muted);
  white-space: nowrap;
  padding-right: 4px;
}

.wb-main {
  flex: 1;
  min-height: 0;
  min-width: 0;
  width: 100%;
  padding: 8px;
  display: grid;
  gap: 0;
  overflow: hidden;
}

.wb-main > * {
  min-width: 0;
}

.wb-main.is-dragging {
  user-select: none;
  cursor: col-resize;
}

.wb-splitter {
  width: 6px;
  cursor: col-resize;
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.wb-splitter::after {
  content: "";
  width: 2px;
  height: 36px;
  border-radius: 999px;
  background: var(--border-strong);
  opacity: 0.45;
  transition: opacity 0.14s, background-color 0.14s, height 0.14s;
}

.wb-splitter:hover::after,
.wb-splitter.active::after {
  opacity: 1;
  height: 64px;
  background: var(--primary);
}

@media (max-width: 1460px) {
  .kbd-hint,
  .draft-tip {
    display: none;
  }

  .wb-topbar :deep(.ec-btn) {
    padding: 0 7px;
    font-size: 11.8px;
    height: 29px;
  }

  .wb-topbar :deep(.ec-btn-sm) {
    padding: 0 6px;
    font-size: 11.5px;
    height: 27px;
  }
}

@media (max-width: 1140px) {
  .wb-topbar {
    flex-wrap: wrap;
  }

  .wb-top-l,
  .wb-top-c,
  .wb-top-r {
    flex-wrap: wrap;
  }
}

/* 中栏：暗色代码编辑器 */
.pane-editor {
  background: var(--ed-bg);
  border: 1px solid var(--ed-border);
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
  box-shadow: 0 4px 16px -4px rgba(15, 23, 42, 0.18);
}

.lang-tag {
  font-family: var(--mono);
  font-weight: 700;
  color: #c4b5e8;
  white-space: nowrap;
}

.file-tag {
  font-family: var(--mono);
  opacity: 0.92;
  white-space: nowrap;
}

.mode-mini {
  font-size: 11.4px;
  color: var(--ed-ln);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lock-banner {
  padding: 7px 13px;
  font-size: 12.2px;
  font-weight: 500;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-shrink: 0;
}

.lock-banner.lb-correct {
  background: var(--green-soft);
  color: var(--green-text);
  border-bottom: 1px solid var(--green-border);
}

.lock-banner.lb-expired {
  background: var(--red-soft);
  color: var(--red-text);
  border-bottom: 1px solid var(--red-border);
}

.lock-banner.lb-snapshot {
  background: var(--amber-soft);
  color: var(--amber-text);
  border-bottom: 1px solid var(--amber-border);
}

.monaco-viewport {
  flex: 1;
  min-height: 0;
  position: relative;
}

.monaco-host {
  width: 100%;
  height: 100%;
}

@media (max-width: 1024px) {
  .wb-shell {
    height: auto;
    overflow: visible;
  }
  .wb-main {
    grid-template-columns: 1fr !important;
    gap: 10px;
  }
  .wb-splitter {
    display: none;
  }
  .pane-editor {
    height: 480px;
  }
}
</style>
