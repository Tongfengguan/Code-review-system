<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type { AdminDashboardResponse } from "@/types/api";
import {
  getAdminDashboardApi,
  triggerAdminCleanupSandboxApi,
  triggerAdminRecoverZombiesApi,
} from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { formatDateTime } from "@/utils/format";
import AdminTopbar from "@/components/admin/AdminTopbar.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";

const router = useRouter();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const dashboard = ref<AdminDashboardResponse | null>(null);
const recoveringZombies = ref<boolean>(false);
const cleaningSandbox = ref<boolean>(false);

const STATUS_META: readonly { key: string; label: string; color: string }[] = [
  { key: "correct", label: "已通过", color: "#3ea078" },
  { key: "pending_teacher", label: "待教师终审", color: "#6c618a" },
  { key: "ai_passed", label: "套题 AI 达标", color: "#4f86c6" },
  { key: "returned", label: "已退回修改", color: "#e5a93b" },
  { key: "ai_rejected", label: "AI 需修改", color: "#de5b50" },
  { key: "ai_reviewing", label: "评审中", color: "#8b5cf6" },
  { key: "failed", label: "异常失败", color: "#b53b32" },
  { key: "superseded", label: "已被新版覆盖", color: "#a59eb3" },
];

const statusSegments = computed(() => {
  const counts = dashboard.value?.submission_status_counts ?? {};
  const total = Math.max(1, dashboard.value?.total_submissions ?? 0);
  return STATUS_META.map((m) => {
    const count = Number(counts[m.key] ?? 0);
    return {
      ...m,
      count,
      percent: Math.round((count / total) * 1000) / 10,
    };
  }).filter((seg) => seg.count > 0 || seg.key === "correct" || seg.key === "pending_teacher");
});

const degradedRateText = computed<string>(() => {
  const d = dashboard.value;
  if (!d || d.total_review_reports <= 0) return "0.0%";
  return `${((d.degraded_reports_count / d.total_review_reports) * 100).toFixed(1)}%`;
});

const guardrailRateText = computed<string>(() => {
  const d = dashboard.value;
  if (!d || d.total_review_reports <= 0) return "0.0%";
  return `${((d.guardrail_triggered_count / d.total_review_reports) * 100).toFixed(1)}%`;
});

const trendMaxValue = computed<number>(() => {
  const pts = dashboard.value?.daily_trend ?? [];
  return Math.max(1, ...pts.map((p) => p.total_submissions));
});

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

async function fetchDashboard(): Promise<void> {
  loading.value = true;
  errorMsg.value = "";
  try {
    dashboard.value = await getAdminDashboardApi();
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载系统运维看板失败");
  } finally {
    loading.value = false;
  }
}

async function handleRecoverZombies(): Promise<void> {
  if (recoveringZombies.value) return;
  recoveringZombies.value = true;
  try {
    const res = await triggerAdminRecoverZombiesApi();
    ElMessage.success(res.message);
    await fetchDashboard();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "回收僵尸任务失败"));
  } finally {
    recoveringZombies.value = false;
  }
}

async function handleCleanupSandbox(): Promise<void> {
  if (cleaningSandbox.value) return;
  cleaningSandbox.value = true;
  try {
    const res = await triggerAdminCleanupSandboxApi();
    ElMessage.success(res.message);
    await fetchDashboard();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "清理沙箱资源失败"));
  } finally {
    cleaningSandbox.value = false;
  }
}

onMounted(() => {
  void fetchDashboard();
});
</script>

<template>
  <div class="admin-page">
    <AdminTopbar active-tab="dashboard" />

    <main v-loading="loading" class="admin-wrap">
      <div class="page-head">
        <div>
          <h1>系统运维看板</h1>
          <p class="sub">
            全局监控账号规模、评测吞吐、AI 护栏质量与 Docker 加固沙箱运行健康状态
            <span v-if="dashboard" class="ec-mono">
              · 更新于 {{ formatDateTime(dashboard.generated_at) }}
            </span>
          </p>
        </div>

        <div class="head-actions">
          <button
            type="button"
            class="ec-btn ec-btn-sm"
            :disabled="loading"
            @click="fetchDashboard"
          >
            <AppIcon name="refresh" :size="13" />
            刷新指标
          </button>
          <button
            type="button"
            class="ec-btn ec-btn-primary ec-btn-sm"
            @click="router.push('/admin/users')"
          >
            进入全站账号管理 →
          </button>
        </div>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchDashboard" />

      <template v-if="dashboard">
        <!-- 核心指标卡 -->
        <section class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-lbl">全站注册账号</div>
            <div class="kpi-val ec-mono">{{ dashboard.total_users }}</div>
            <div class="kpi-sub">
              <span>管理员 <strong>{{ dashboard.admin_count }}</strong></span>
              <span>·</span>
              <span>教师 <strong>{{ dashboard.teacher_count }}</strong></span>
              <span>·</span>
              <span>学生 <strong>{{ dashboard.student_count }}</strong></span>
            </div>
          </div>

          <div class="kpi-card">
            <div class="kpi-lbl">课程教学资产</div>
            <div class="kpi-val ec-mono">
              {{ dashboard.total_public_assignments + dashboard.total_assignment_sets }}
            </div>
            <div class="kpi-sub">
              <span>班级 {{ dashboard.total_classes }}</span>
              <span>·</span>
              <span>公开题 {{ dashboard.total_public_assignments }}</span>
              <span>·</span>
              <span>私有题库 {{ dashboard.total_bank_problems }}</span>
              <span>·</span>
              <span>套题 {{ dashboard.total_assignment_sets }}</span>
            </div>
          </div>

          <div class="kpi-card">
            <div class="kpi-lbl">累计代码提交</div>
            <div class="kpi-val ec-mono">{{ dashboard.total_submissions }}</div>
            <div class="kpi-sub">
              <span>整组提交 {{ dashboard.total_set_submissions }}</span>
              <span>·</span>
              <span>待终审单题 {{ dashboard.pending_teacher_submissions }}</span>
              <span>·</span>
              <span>待终审套题 {{ dashboard.pending_teacher_sets }}</span>
            </div>
          </div>

          <div class="kpi-card">
            <div class="kpi-lbl">AI 评审质量与护栏</div>
            <div class="kpi-val ec-mono">
              {{ dashboard.avg_ai_score != null ? `${dashboard.avg_ai_score}` : "—" }}
              <small>AI 均分</small>
            </div>
            <div class="kpi-sub">
              <span>终审均分 {{ dashboard.avg_final_score ?? "—" }}</span>
              <span>·</span>
              <span>护栏命中 {{ dashboard.guardrail_triggered_count }} ({{ guardrailRateText }})</span>
              <span>·</span>
              <span>降级 {{ dashboard.degraded_reports_count }} ({{ degradedRateText }})</span>
            </div>
          </div>
        </section>

        <!-- 中部：14 日趋势 + 基础设施健康与一键维护 -->
        <section class="mid-grid">
          <div class="panel-card">
            <div class="panel-head">
              <h2>近 14 天提交活跃趋势</h2>
              <div class="legend-inline">
                <span class="lg-dot total"></span><span>总提交</span>
                <span class="lg-dot pass"></span><span>过关 / 达标</span>
              </div>
            </div>

            <div class="trend-bars">
              <div
                v-for="pt in dashboard.daily_trend"
                :key="pt.date"
                class="tbar-col"
                :title="`${pt.date}：总提交 ${pt.total_submissions}，通过/达标 ${pt.passed_submissions}，拒绝/失败 ${pt.failed_or_rejected}`"
              >
                <div class="tbar-val ec-mono">{{ pt.total_submissions || "" }}</div>
                <div class="tbar-track">
                  <div
                    class="tbar-total"
                    :style="{ height: `${Math.round((pt.total_submissions / trendMaxValue) * 100)}%` }"
                  >
                    <div
                      class="tbar-pass"
                      :style="{
                        height:
                          pt.total_submissions > 0
                            ? `${Math.round((pt.passed_submissions / pt.total_submissions) * 100)}%`
                            : '0%',
                      }"
                    ></div>
                  </div>
                </div>
                <div class="tbar-date ec-mono">{{ pt.date.slice(5) }}</div>
              </div>
            </div>

            <div class="dist-section">
              <div class="dist-head">
                <strong>全站提交状态分布</strong>
                <span class="muted ec-mono">共 {{ dashboard.total_submissions }} 条记录</span>
              </div>
              <div class="dist-bar">
                <div
                  v-for="seg in statusSegments"
                  :key="seg.key"
                  class="dist-seg"
                  :style="{ width: `${seg.percent}%`, backgroundColor: seg.color }"
                  :title="`${seg.label}：${seg.count} (${seg.percent}%)`"
                ></div>
              </div>
              <div class="dist-legend">
                <div v-for="seg in statusSegments" :key="seg.key" class="dist-item">
                  <span class="d-dot" :style="{ backgroundColor: seg.color }"></span>
                  <span>{{ seg.label }}</span>
                  <strong class="ec-mono">{{ seg.count }}</strong>
                  <span class="muted ec-mono">({{ seg.percent }}%)</span>
                </div>
              </div>
            </div>
          </div>

          <div class="panel-card">
            <div class="panel-head">
              <h2>系统健康状态与维护工具</h2>
              <span class="ec-badge b-blue ec-mono">{{ dashboard.health.app_env }}</span>
            </div>

            <div class="health-list">
              <div class="h-row">
                <span>PostgreSQL 数据库</span>
                <span
                  class="ec-badge"
                  :class="dashboard.health.database_status === 'ok' ? 'b-green' : 'b-red'"
                >
                  {{ dashboard.health.database_status === "ok" ? "连接正常" : "连接异常" }}
                </span>
              </div>
              <div class="h-row">
                <span>Docker 守护进程</span>
                <span
                  class="ec-badge"
                  :class="dashboard.health.docker_status === 'ok' ? 'b-green' : 'b-red'"
                >
                  {{ dashboard.health.docker_status === "ok" ? "运行正常" : "未就绪" }}
                </span>
              </div>
              <div class="h-row">
                <span>沙箱镜像 ({{ dashboard.health.sandbox_image }})</span>
                <span
                  class="ec-badge"
                  :class="dashboard.health.sandbox_image_ready ? 'b-green' : 'b-amber'"
                >
                  {{ dashboard.health.sandbox_image_ready ? "镜像就绪" : "缺失" }}
                </span>
              </div>
              <div class="h-row">
                <span>Ruff 静态分析器</span>
                <span
                  class="ec-badge"
                  :class="dashboard.health.ruff_available ? 'b-green' : 'b-red'"
                >
                  {{ dashboard.health.ruff_available ? "可用" : "缺失" }}
                </span>
              </div>
              <div class="h-row">
                <span>大模型配置 ({{ dashboard.health.llm_model }})</span>
                <span
                  class="ec-badge"
                  :class="dashboard.health.llm_configured ? 'b-green' : 'b-amber'"
                >
                  {{ dashboard.health.llm_configured ? "API Key 已配置" : "未配置真实 Key" }}
                </span>
              </div>
              <div class="h-row">
                <span>并发限流配置</span>
                <span class="ec-mono muted">
                  评审 {{ dashboard.health.review_concurrency_limit }} / 沙箱 {{ dashboard.health.sandbox_concurrency_limit }}
                </span>
              </div>
            </div>

            <div class="maint-box">
              <div class="maint-metrics">
                <div class="mm-item">
                  <span class="mm-lbl">超时僵尸评审</span>
                  <strong
                    class="mm-val ec-mono"
                    :class="dashboard.zombie_reviewing_count > 0 ? 'danger' : 'ok'"
                  >
                    {{ dashboard.zombie_reviewing_count }}
                  </strong>
                  <span class="mm-sub">活跃中 {{ dashboard.active_reviewing_count }}</span>
                </div>
                <div class="mm-item">
                  <span class="mm-lbl">沙箱孤儿容器</span>
                  <strong
                    class="mm-val ec-mono"
                    :class="dashboard.health.orphan_sandbox_containers > 0 ? 'danger' : 'ok'"
                  >
                    {{ dashboard.health.orphan_sandbox_containers }}
                  </strong>
                  <span class="mm-sub">运行中 {{ dashboard.health.active_sandbox_containers }}</span>
                </div>
                <div class="mm-item">
                  <span class="mm-lbl">临时运行目录</span>
                  <strong class="mm-val ec-mono">
                    {{ dashboard.health.runtime_dir_entries }} 项
                  </strong>
                  <span class="mm-sub">{{ formatBytes(dashboard.health.runtime_dir_bytes) }}</span>
                </div>
              </div>

              <div class="maint-actions">
                <button
                  type="button"
                  class="ec-btn ec-btn-sm"
                  :disabled="recoveringZombies"
                  @click="handleRecoverZombies"
                >
                  {{ recoveringZombies ? "回收中..." : "立即回收僵尸评审任务" }}
                </button>
                <button
                  type="button"
                  class="ec-btn ec-btn-primary ec-btn-sm"
                  :disabled="cleaningSandbox"
                  @click="handleCleanupSandbox"
                >
                  {{ cleaningSandbox ? "清理中..." : "清理沙箱孤儿与临时目录" }}
                </button>
              </div>
              <p class="maint-path ec-mono" :title="dashboard.health.runtime_dir_path">
                运行时目录：{{ dashboard.health.runtime_dir_path }}
              </p>
            </div>
          </div>
        </section>
      </template>
    </main>
  </div>
</template>

<style scoped>
.admin-page {
  min-height: 100vh;
  background: var(--bg);
}

.admin-wrap {
  max-width: 1320px;
  margin: 0 auto;
  padding: 20px 24px 48px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.page-head h1 {
  margin: 0 0 4px;
  font-size: 21px;
  font-weight: 700;
}

.sub {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.kpi-card {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 16px 18px;
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.kpi-lbl {
  font-size: 12.6px;
  color: var(--muted);
  font-weight: 600;
}

.kpi-val {
  font-size: 28px;
  font-weight: 800;
  color: var(--text);
  line-height: 1.15;
}

.kpi-val small {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  margin-left: 4px;
}

.kpi-sub {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-2);
}

.mid-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.panel-card {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 18px 20px;
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.panel-head h2 {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
}

.legend-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-2);
}

.lg-dot {
  width: 9px;
  height: 9px;
  border-radius: 3px;
  display: inline-block;
}

.lg-dot.total {
  background: #c4bdd7;
}

.lg-dot.pass {
  background: var(--green);
}

.trend-bars {
  height: 195px;
  display: grid;
  grid-template-columns: repeat(14, minmax(0, 1fr));
  gap: 6px;
  align-items: end;
  padding: 12px 6px 4px;
  border-radius: 10px;
  background: var(--subtle-2);
  border: 1px solid var(--border-subtle);
}

.tbar-col {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.tbar-val {
  font-size: 10.5px;
  color: var(--muted);
  height: 14px;
}

.tbar-track {
  flex: 1;
  width: 100%;
  max-width: 24px;
  display: flex;
  align-items: flex-end;
  justify-content: center;
}

.tbar-total {
  width: 100%;
  min-height: 2px;
  background: #c4bdd7;
  border-radius: 5px 5px 2px 2px;
  overflow: hidden;
  display: flex;
  align-items: flex-end;
}

.tbar-pass {
  width: 100%;
  background: var(--green);
}

.tbar-date {
  font-size: 10.4px;
  color: var(--muted);
}

.dist-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
}

.dist-head {
  display: flex;
  justify-content: space-between;
  font-size: 13px;
}

.dist-bar {
  height: 11px;
  border-radius: 999px;
  overflow: hidden;
  display: flex;
  background: var(--subtle);
}

.dist-seg {
  height: 100%;
  min-width: 2px;
}

.dist-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  font-size: 12.2px;
}

.dist-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.d-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
}

.health-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.h-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 10px;
  border-radius: 8px;
  background: var(--subtle-2);
  border: 1px solid var(--border-subtle);
  font-size: 13px;
}

.maint-box {
  border-top: 1px dashed var(--border);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.maint-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.mm-item {
  padding: 10px;
  border-radius: 9px;
  background: var(--subtle-2);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.mm-lbl {
  font-size: 11.5px;
  color: var(--muted);
}

.mm-val {
  font-size: 18px;
  font-weight: 800;
}

.mm-val.ok {
  color: var(--green-text);
}

.mm-val.danger {
  color: var(--red-text);
}

.mm-sub {
  font-size: 11.2px;
  color: var(--text-2);
}

.maint-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.maint-path {
  margin: 0;
  font-size: 11.2px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.muted {
  color: var(--muted);
}

@media (max-width: 1080px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .mid-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .kpi-grid,
  .maint-metrics,
  .maint-actions {
    grid-template-columns: 1fr;
  }
}
</style>
