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

const progressPct = computed<number>(() => {
  if (!detail.value || detail.value.item_count <= 0) return 0;
  return Math.round((detail.value.ai_passed_count / detail.value.item_count) * 100);
});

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
      brand-clickable
      :display-name="authStore.user?.display_name"
      :identity-no="authStore.user?.student_no || authStore.user?.username"
      @brand-click="router.push('/hall')"
      @navigate="handleTopNav"
      @profile-click="handleTopNav('profile')"
      @logout="handleLogout"
    />

    <main v-loading="loading" class="set-main">
      <div class="back-row">
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="router.push('/hall')">
          ← 返回班级作业大厅
        </button>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="fetchDetail">
          <AppIcon name="refresh" :size="13" />
          刷新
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
              <span v-if="detail.final_weighted_score != null" class="ec-mono">
                AI 原分 {{ detail.current_ai_weighted_score.toFixed(1) }}
              </span>
              <span v-else class="ec-mono muted">{{ progressPct }}%</span>
            </div>

            <!-- 真实达标进度条（0/2 时为 0% 空槽，避免彩色权重段误导） -->
            <div class="honest-prog-bar" :title="`AI 达标进度 ${detail.ai_passed_count}/${detail.item_count} (${progressPct}%)`">
              <div
                class="honest-prog-fill"
                :class="{ full: progressPct >= 100 }"
                :style="{ width: `${progressPct}%` }"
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

        <!-- 套题题目明细与加权折算表（9 列精简为 5 列） -->
        <section class="ec-table-card">
          <table class="ec-table">
            <thead>
              <tr>
                <th>题目名称与评测规格</th>
                <th style="width: 175px">语言 · 权重</th>
                <th style="width: 124px">本题状态</th>
                <th style="width: 185px">最高分 · 加权折算</th>
                <th style="width: 118px; text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(it, idx) in detail.items" :key="it.set_item_id">
                <td>
                  <div class="title-cell-flex">
                    <span class="idx-dot">{{ idx + 1 }}</span>
                    <div>
                      <div class="item-title" @click="openProblemWorkbench(it.assignment_id)">
                        {{ it.title }}
                      </div>
                      <div class="item-sub">
                        {{ formatEntryModeHint(it.language, it.entry_signature) }} · AI 门槛 ≥ {{ it.ai_pass_threshold }} 分
                      </div>
                    </div>
                  </div>
                </td>
                <td>
                  <div class="lang-weight-cell">
                    <span class="ec-badge b-gray ec-mono">{{ formatLanguageLabel(it.language) }}</span>
                    <strong class="ec-mono weight-txt">{{ it.weight_percent }}%</strong>
                  </div>
                </td>
                <td>
                  <span v-if="detail.status === 'correct'" class="ec-badge b-green">
                    <AppIcon name="check" :size="11" />
                    已通过
                  </span>
                  <span v-else-if="it.needs_revision" class="ec-badge b-amber">
                    需修改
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
                    <span class="muted small"> (终) → </span>
                    <strong class="green">+{{ (it.weighted_final_score ?? 0).toFixed(2) }}</strong>
                  </template>
                  <template v-else-if="it.best_ai_score != null">
                    <strong class="blue">{{ it.best_ai_score.toFixed(1) }}</strong>
                    <span class="muted small"> → </span>
                    <strong class="blue">+{{ it.weighted_ai_score.toFixed(2) }}</strong>
                  </template>
                  <template v-else-if="it.latest_ai_score != null">
                    <span class="muted">{{ it.latest_ai_score.toFixed(1) }} (未达标)</span>
                  </template>
                  <span v-else class="muted">— · 0.00</span>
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

        <!-- 底部：精简整组提交门控栏（不再逐条复述表格已有状态） -->
        <section class="submit-gate-card" :class="{ ready: detail.can_submit && !isLocked }">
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
                将按每题历次 AI 达标最高分整组送审，预计加权总分
                <strong>{{ detail.current_ai_weighted_score.toFixed(2) }} 分</strong>（提交前仍可优化单题刷分）。
              </p>
            </template>

            <template v-else>
              <div class="gate-title warn">
                <AppIcon name="alert-circle" :size="16" />
                <span>尚未满足整组提交条件（已完成达标 {{ detail.ai_passed_count }} / {{ detail.item_count }} 题）</span>
              </div>
              <p class="gate-sub">
                完成上方未达标题目并达到 AI 评分门槛后即可一键提交整组作业。
              </p>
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
  align-items: center;
  justify-content: space-between;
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
  color: var(--green-text);
}

.sb-sub {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-2);
}

.honest-prog-bar {
  height: 8px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--subtle);
}

.honest-prog-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--primary);
  transition: width 0.25s ease;
}

.honest-prog-fill.full {
  background: var(--green);
}

.comment-banner {
  padding: 11px 14px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.55;
}

.comment-banner.warn {
  background: var(--amber-soft);
  border: 1px solid var(--amber-border);
  color: var(--amber-text);
}

.comment-banner.ok {
  background: var(--green-soft);
  border: 1px solid var(--green-border);
  color: var(--green-text);
}

.title-cell-flex {
  display: flex;
  align-items: center;
  gap: 10px;
}

.idx-dot {
  width: 24px;
  height: 24px;
  border-radius: 7px;
  background: var(--primary-soft);
  border: 1px solid var(--primary-border);
  color: var(--primary-hover);
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  display: inline-grid;
  place-items: center;
  flex-shrink: 0;
}

.lang-weight-cell {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.weight-txt {
  color: var(--text);
  font-size: 13px;
}

.submit-gate-card.ready {
  border-color: var(--green-border);
  background: var(--green-soft);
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
  color: var(--green-text);
}

.gate-title.blue {
  color: var(--primary);
}

.gate-title.warn {
  color: var(--amber-text);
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
