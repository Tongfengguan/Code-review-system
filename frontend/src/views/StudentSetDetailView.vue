<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type { StudentSetDetailResponse } from "@/types/api";
import { getStudentSetDetailApi, submitStudentSetApi } from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import { useLogout } from "@/composables/useLogout";
import { getApiErrorMessage } from "@/utils/browser";
import {
  formatDateTime,
  formatEntryModeHint,
  formatLanguageLabel,
  getDeadlineCountdown,
  getSetStatusBadge,
  getStudentStatusBadge,
} from "@/utils/format";
import AppTopbarShell, { type StudentNavKey } from "@/components/common/AppTopbarShell.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";

const WEIGHT_COLORS = [
  "#2563eb",
  "#0891b2",
  "#7c3aed",
  "#d97706",
  "#059669",
  "#db2777",
];

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const { handleLogout } = useLogout();

const setId = computed<string>(() => String(route.params.setId ?? ""));

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const detail = ref<StudentSetDetailResponse | null>(null);
const submitting = ref<boolean>(false);

const isLocked = computed<boolean>(
  () =>
    detail.value?.status === "pending_teacher" || detail.value?.status === "correct"
);

let detailLoadSeq = 0;

async function fetchDetail(): Promise<void> {
  const targetId = setId.value;
  if (!targetId) return;
  const seq = ++detailLoadSeq;
  loading.value = true;
  errorMsg.value = "";
  try {
    const res = await getStudentSetDetailApi(targetId);
    if (seq !== detailLoadSeq) return;
    detail.value = res;
  } catch (err: unknown) {
    if (seq !== detailLoadSeq) return;
    errorMsg.value = getApiErrorMessage(err, "加载作业套题详情失败");
  } finally {
    if (seq === detailLoadSeq) {
      loading.value = false;
    }
  }
}

function openProblemWorkbench(assignmentId: string): void {
  void router.push(`/workbench/${encodeURIComponent(assignmentId)}`);
}

async function handleSubmitSet(): Promise<void> {
  if (!detail.value || !detail.value.can_submit || submitting.value) return;

  const lines = detail.value.items
    .map(
      (it, idx) =>
        `题 ${idx + 1}《${it.title}》（权重 ${it.weight_percent}%）：历史最高 AI 分 ${
          it.best_ai_score?.toFixed(1) ?? "0"
        } → 折算 ${it.weighted_ai_score.toFixed(2)} 分`
    )
    .join("\n");

  try {
    await ElMessageBox.confirm(
      `确认提交整组作业《${detail.value.title}》进入教师人工核验台吗？\n\n${lines}\n\n当前按百分比加权总分：${detail.value.current_ai_weighted_score.toFixed(
        2
      )} / 100 分。\n提交后本套题将锁定直至教师终审完成。`,
      "确认提交整组作业",
      {
        confirmButtonText: "确认整组提交",
        cancelButtonText: "再检查一下",
        type: "info",
      }
    );
  } catch {
    return;
  }

  submitting.value = true;
  try {
    const res = await submitStudentSetApi(detail.value.id);
    ElMessage.success(res.message);
    await fetchDetail();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "提交整组作业失败，请确认所有题目均已达标"));
  } finally {
    submitting.value = false;
  }
}

function handleTopNav(nav: StudentNavKey): void {
  if (nav === "assignments") {
    void router.push("/hall");
  } else if (nav === "problems") {
    void router.push("/problems");
  } else if (nav === "profile") {
    void router.push({ path: "/profile", query: { tab: "info" } });
  }
}

watch(setId, (nextId, prevId) => {
  if (nextId && nextId !== prevId) {
    detail.value = null;
    void fetchDetail();
  }
});

onMounted(() => {
  void fetchDetail();
});
</script>

<template>
  <div class="set-detail-page">
    <AppTopbarShell
      active-nav="assignments"
      course-tag="班级套题作答"
      brand-clickable
      :display-name="authStore.user?.display_name"
      :identity-no="authStore.user?.student_no || authStore.user?.username"
      @brand-click="router.push('/hall')"
      @navigate="handleTopNav"
      @profile-click="handleTopNav('profile')"
      @logout="handleLogout"
    >
      <template #right-actions>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchDetail">
          <AppIcon name="refresh" :size="13" />
          刷新进度
        </button>
      </template>
    </AppTopbarShell>

    <main v-loading="loading" class="set-main">
      <div class="back-row">
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="router.push('/hall')">
          ← 返回班级作业大厅
        </button>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchDetail" />

      <template v-if="detail">
        <!-- 顶部看板：套题信息 + 加权总分实时计算卡片 -->
        <section class="hero-card">
          <div class="hero-left">
            <div class="hero-badges">
              <span v-for="c in detail.classes" :key="c.id" class="ec-badge b-blue">
                {{ c.name }} ({{ c.class_code }})
              </span>
              <span class="ec-badge" :class="getSetStatusBadge(detail.status).badgeClass">
                <AppIcon :name="getSetStatusBadge(detail.status).icon" :size="11" />
                {{ getSetStatusBadge(detail.status).label }}
              </span>
            </div>

            <h1>{{ detail.title }}</h1>
            <p class="hero-desc">
              {{ detail.description_md || "逐题进入工作台完成编码与 AI 初审；每题自动取历次 AI 达标最高分按百分比加权汇总。" }}
            </p>
            <div class="hero-meta">
              <span>任课教师：<strong>{{ detail.teacher_display_name }}</strong></span>
              <span>·</span>
              <span>共 <strong>{{ detail.item_count }}</strong> 道题</span>
              <span>·</span>
              <span>
                截止时间：
                <strong>
                  {{ detail.deadline ? formatDateTime(detail.deadline) : "长期有效" }}
                </strong>
                <span
                  v-if="detail.deadline"
                  class="dl-tag"
                  :class="{ urgent: getDeadlineCountdown(detail.deadline).urgent }"
                >
                  ({{ getDeadlineCountdown(detail.deadline).text }})
                </span>
              </span>
            </div>
          </div>

          <div class="score-board">
            <div class="sb-top">
              <span class="sb-label">
                {{ detail.final_weighted_score != null ? "教师核定最终加权总分" : "当前 AI 加权总分（实时）" }}
              </span>
              <strong
                class="sb-big ec-mono"
                :class="detail.final_weighted_score != null ? 'green' : 'blue'"
              >
                {{
                  detail.final_weighted_score != null
                    ? detail.final_weighted_score.toFixed(2)
                    : detail.current_ai_weighted_score.toFixed(2)
                }}
                <small>/ 100</small>
              </strong>
            </div>

            <div class="sb-sub">
              <span>AI 达标进度：<strong>{{ detail.ai_passed_count }} / {{ detail.item_count }}</strong> 题</span>
              <span v-if="detail.final_weighted_score != null">
                AI 原加权分：{{ detail.current_ai_weighted_score.toFixed(2) }}
              </span>
            </div>

            <!-- 权重占比条 -->
            <div class="weight-bar" title="各题百分比权重分布">
              <div
                v-for="(it, idx) in detail.items"
                :key="it.set_item_id"
                class="wb-seg"
                :style="{
                  width: `${it.weight_percent}%`,
                  background: WEIGHT_COLORS[idx % WEIGHT_COLORS.length],
                  opacity: it.is_ai_passed ? 1 : 0.3,
                }"
                :title="`题 ${idx + 1}《${it.title}》：权重 ${it.weight_percent}%`"
              ></div>
            </div>
          </div>
        </section>

        <!-- 教师终审评语提示（打回或通过时展示） -->
        <div
          v-if="detail.teacher_comment && (detail.status === 'returned' || detail.status === 'correct')"
          class="comment-banner"
          :class="detail.status === 'returned' ? 'warn' : 'ok'"
        >
          <strong>
            {{ detail.status === "returned" ? "教师退回修改意见：" : "教师终审评语：" }}
          </strong>
          <span>{{ detail.teacher_comment }}</span>
        </div>

        <!-- 套题题目明细与加权折算表 -->
        <section class="ec-table-card">
          <table class="ec-table">
            <thead>
              <tr>
                <th style="width: 64px">题号</th>
                <th>题目名称与规格</th>
                <th style="width: 92px">语言</th>
                <th style="width: 84px">权重</th>
                <th style="width: 112px">AI 要求</th>
                <th style="width: 120px">本题状态</th>
                <th style="width: 130px">最高 AI 达标分</th>
                <th style="width: 120px">折算加权分</th>
                <th style="width: 132px; text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(it, idx) in detail.items" :key="it.set_item_id">
                <td>
                  <span
                    class="idx-dot"
                    :style="{ background: WEIGHT_COLORS[idx % WEIGHT_COLORS.length] }"
                  >
                    {{ idx + 1 }}
                  </span>
                </td>
                <td>
                  <div class="item-title" @click="openProblemWorkbench(it.assignment_id)">
                    {{ it.title }}
                  </div>
                  <div class="item-sub">
                    {{ formatEntryModeHint(it.language, it.entry_signature) }}
                  </div>
                </td>
                <td>
                  <span class="ec-badge b-gray">{{ formatLanguageLabel(it.language) }}</span>
                </td>
                <td class="ec-mono">
                  <strong>{{ it.weight_percent }}%</strong>
                </td>
                <td class="ec-mono muted">≥ {{ it.ai_pass_threshold }} 分</td>
                <td>
                  <span v-if="it.needs_revision" class="ec-badge b-amber">
                    教师打回需修改
                  </span>
                  <span v-else-if="it.is_ai_passed" class="ec-badge b-green">
                    <AppIcon name="check" :size="11" />
                    AI 已达标
                  </span>
                  <span
                    v-else
                    class="ec-badge"
                    :class="getStudentStatusBadge(it.latest_status).badgeClass"
                  >
                    {{ getStudentStatusBadge(it.latest_status).label }}
                  </span>
                </td>
                <td class="ec-mono">
                  <template v-if="it.final_score != null">
                    <strong class="green">{{ it.final_score.toFixed(1) }}</strong>
                    <span class="muted small"> (终审)</span>
                  </template>
                  <template v-else-if="it.best_ai_score != null">
                    <strong class="blue">{{ it.best_ai_score.toFixed(1) }}</strong>
                    <span class="muted small"> (v{{ it.best_version_no }})</span>
                  </template>
                  <template v-else-if="it.latest_ai_score != null">
                    <span class="muted">{{ it.latest_ai_score.toFixed(1) }} (未达标)</span>
                  </template>
                  <span v-else class="muted">—</span>
                </td>
                <td class="ec-mono">
                  <strong v-if="it.weighted_final_score != null" class="green">
                    +{{ it.weighted_final_score.toFixed(2) }}
                  </strong>
                  <strong v-else-if="it.is_ai_passed" class="blue">
                    +{{ it.weighted_ai_score.toFixed(2) }}
                  </strong>
                  <span v-else class="muted">0.00</span>
                </td>
                <td style="text-align: right">
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm"
                    :class="isLocked ? '' : it.is_ai_passed ? '' : 'ec-btn-primary'"
                    @click="openProblemWorkbench(it.assignment_id)"
                  >
                    {{
                      isLocked
                        ? "查看代码"
                        : it.needs_revision
                          ? "去修改"
                          : it.is_ai_passed
                            ? "优化刷分"
                            : "去编码"
                    }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </section>

        <!-- 底部：整组提交门控栏 -->
        <section class="submit-gate-card">
          <div class="gate-left">
            <template v-if="detail.status === 'correct'">
              <div class="gate-title ok">
                <AppIcon name="check" :size="16" />
                <span>本套作业已通过教师人工终审，最终加权总分 {{ detail.final_weighted_score?.toFixed(2) }} 分</span>
              </div>
              <p class="gate-sub">
                审阅时间：{{ formatDateTime(detail.reviewed_at) }}
              </p>
            </template>

            <template v-else-if="detail.status === 'pending_teacher'">
              <div class="gate-title blue">
                <AppIcon name="clock" :size="16" />
                <span>整组作业已提交教师人工核验台（AI 加权总分 {{ detail.submitted_ai_weighted_score?.toFixed(2) }} 分）</span>
              </div>
              <p class="gate-sub">
                提交时间：{{ formatDateTime(detail.submitted_at) }} · 审核完成前套题内代码已锁定
              </p>
            </template>

            <template v-else-if="detail.can_submit">
              <div class="gate-title ok">
                <AppIcon name="check" :size="16" />
                <span>全部 {{ detail.item_count }} 道题均已完成并达到 AI 评分要求！</span>
              </div>
              <p class="gate-sub">
                系统将自动选取每道题历次 AI 达标最高分提交给任课教师，当前预计加权总分
                <strong>{{ detail.current_ai_weighted_score.toFixed(2) }} 分</strong>（提交前仍可继续优化单题刷高分）。
              </p>
            </template>

            <template v-else>
              <div class="gate-title warn">
                <AppIcon name="alert-circle" :size="16" />
                <span>尚未满足整组提交条件（已完成达标 {{ detail.ai_passed_count }} / {{ detail.item_count }} 题）</span>
              </div>
              <ul class="missing-list">
                <li v-for="(reason, idx) in detail.missing_requirements" :key="idx">
                  {{ reason }}
                </li>
              </ul>
            </template>
          </div>

          <div v-if="!isLocked" class="gate-right">
            <button
              type="button"
              class="ec-btn submit-set-btn"
              :class="detail.can_submit ? 'ec-btn-green' : ''"
              :disabled="!detail.can_submit || submitting"
              @click="handleSubmitSet"
            >
              <AppIcon name="cloud-upload" :size="15" />
              {{
                submitting
                  ? "正在提交整组作业..."
                  : detail.can_submit
                    ? `提交整组作业（${detail.current_ai_weighted_score.toFixed(2)} 分）`
                    : "全部题目 AI 达标后可提交"
              }}
            </button>
          </div>
        </section>
      </template>
    </main>
  </div>
</template>

<style scoped>
.set-detail-page {
  min-height: 100vh;
  background: var(--bg);
}

.set-main {
  max-width: 1180px;
  margin: 0 auto;
  padding: 18px 22px 48px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.back-row {
  display: flex;
}

.hero-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 18px 20px;
  display: grid;
  grid-template-columns: 1fr 310px;
  gap: 20px;
  align-items: center;
}

.hero-badges {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.hero-left h1 {
  margin: 0 0 6px;
  font-size: 20px;
  font-weight: 700;
  color: var(--text);
}

.hero-desc {
  margin: 0 0 10px;
  font-size: 13px;
  color: var(--text-2);
  line-height: 1.55;
}

.hero-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.4px;
  color: var(--muted);
}

.dl-tag.urgent {
  color: #dc2626;
  font-weight: 600;
}

.score-board {
  background: var(--subtle-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sb-top {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sb-label {
  font-size: 12px;
  color: var(--muted);
}

.sb-big {
  font-size: 28px;
  font-weight: 800;
  line-height: 1.15;
}

.sb-big small {
  font-size: 13px;
  font-weight: 500;
  color: var(--muted);
}

.sb-big.blue,
.blue {
  color: var(--primary);
}

.sb-big.green,
.green {
  color: #16a34a;
}

.sb-sub {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-2);
}

.weight-bar {
  height: 8px;
  border-radius: 999px;
  overflow: hidden;
  display: flex;
  background: var(--subtle);
  gap: 2px;
}

.wb-seg {
  height: 100%;
  transition: opacity 0.2s ease;
}

.comment-banner {
  padding: 11px 14px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.55;
}

.comment-banner.warn {
  background: #fffbeb;
  border: 1px solid #fde68a;
  color: #92400e;
}

.comment-banner.ok {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  color: #166534;
}

.idx-dot {
  width: 24px;
  height: 24px;
  border-radius: 7px;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  display: inline-grid;
  place-items: center;
}

.item-title {
  font-weight: 600;
  color: var(--text);
  cursor: pointer;
}

.item-title:hover {
  color: var(--primary);
}

.item-sub {
  margin-top: 2px;
  font-size: 11.8px;
  color: var(--muted);
}

.submit-gate-card {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: 12px;
  padding: 16px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  flex-wrap: wrap;
}

.gate-left {
  flex: 1;
  min-width: 280px;
}

.gate-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 14.5px;
  font-weight: 700;
  margin-bottom: 4px;
}

.gate-title.ok {
  color: #15803d;
}

.gate-title.blue {
  color: var(--primary);
}

.gate-title.warn {
  color: #b45309;
}

.gate-sub {
  margin: 0;
  font-size: 12.6px;
  color: var(--text-2);
}

.missing-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12.4px;
  color: #92400e;
  line-height: 1.6;
}

.submit-set-btn {
  height: 40px;
  padding: 0 20px;
  font-size: 13.8px;
  font-weight: 600;
}

.muted {
  color: var(--muted);
}

.small {
  font-size: 11.4px;
}

@media (max-width: 900px) {
  .hero-card {
    grid-template-columns: 1fr;
  }
}
</style>
