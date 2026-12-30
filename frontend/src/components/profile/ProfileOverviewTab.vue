<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import type {
  ProfileOverviewResponse,
  ProfileSubmissionItemDTO,
  SubmissionStatus,
  UserProfileResponse,
} from "@/types/api";
import { changePasswordApi } from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import { getApiErrorMessage } from "@/utils/browser";
import AppIcon from "@/components/AppIcon.vue";
import {
  formatDateTime,
  formatPercent,
  formatShortDateTime,
  getStudentStatusBadge,
} from "@/utils/format";

const PREF_LANG_STORAGE_KEY = "educode_profile_pref_lang";

const props = withDefaults(
  defineProps<{
    mode?: "overview" | "settings";
    overview: ProfileOverviewResponse | null;
    user: UserProfileResponse | null;
    primaryClassSummaryText: string;
  }>(),
  {
    mode: "overview",
  }
);

const emit = defineEmits<{
  (e: "go-workbench", assignmentId: string, submissionId?: string): void;
  (e: "view-all-submissions"): void;
  (e: "preference-changed", lang: string): void;
}>();

const authStore = useAuthStore();

const oldPassword = ref<string>("");
const newPassword = ref<string>("");
const confirmNewPassword = ref<string>("");
const changingPwd = ref<boolean>(false);
const pwdError = ref<string>("");

async function handleChangePassword(): Promise<void> {
  if (changingPwd.value) return;
  pwdError.value = "";
  if (!oldPassword.value) {
    pwdError.value = "请输入当前登录密码";
    return;
  }
  if (newPassword.value.length < 6) {
    pwdError.value = "新密码长度不能少于 6 位";
    return;
  }
  if (!newPassword.value.trim()) {
    pwdError.value = "新密码不能全为空白字符";
    return;
  }
  if (newPassword.value === oldPassword.value) {
    pwdError.value = "新密码不能与当前密码相同";
    return;
  }
  if (newPassword.value !== confirmNewPassword.value) {
    pwdError.value = "两次输入的新密码不一致";
    return;
  }
  changingPwd.value = true;
  try {
    const res = await changePasswordApi({
      old_password: oldPassword.value,
      new_password: newPassword.value,
    });
    if (res.access_token) {
      authStore.updateAccessToken(res.access_token);
    }
    ElMessage.success(res.message || "登录密码修改成功");
    oldPassword.value = "";
    newPassword.value = "";
    confirmNewPassword.value = "";
  } catch (err: unknown) {
    pwdError.value = getApiErrorMessage(err, "修改密码失败，请核对当前密码后重试");
  } finally {
    changingPwd.value = false;
  }
}

const hoveredPointIdx = ref<number | null>(null);
const preferredLang = ref<string>(
  (typeof window !== "undefined" && window.localStorage.getItem(PREF_LANG_STORAGE_KEY)) || "auto"
);

function savePreferences(): void {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(PREF_LANG_STORAGE_KEY, preferredLang.value);
  }
  emit("preference-changed", preferredLang.value);
  ElMessage.success("个人偏好设置已保存");
}

const totalPublicAssignmentCount = computed(
  () => props.overview?.stats.total_public_assignments ?? 0
);
const submittedAssignmentCount = computed(
  () => props.overview?.stats.submitted_assignment_count ?? 0
);
const passedAssignmentCount = computed(
  () => props.overview?.stats.passed_assignment_count ?? 0
);
const totalSubmissionCount = computed(() => props.overview?.stats.total_submission_count ?? 0);
const acRateText = computed(() => formatPercent(props.overview?.stats.pass_rate ?? 0, 0));
const avgFinalScore = computed(() => props.overview?.stats.avg_final_score ?? null);
const latestSubmitTime = computed(() => {
  const ts = props.overview?.stats.latest_submitted_at;
  return ts ? formatDateTime(ts) : "暂无提交";
});
const recentFiveSubmissions = computed<ProfileSubmissionItemDTO[]>(
  () => (props.overview?.recent_submissions ?? []).slice(0, 5)
);

interface ScoreChartPoint {
  label: string;
  shortDate: string;
  title: string;
  score: number;
  status: SubmissionStatus;
  x: number;
  y: number;
}

const CHART_W = 760;
const CHART_H = 210;
const PAD_L = 42;
const PAD_R = 24;
const PAD_T = 18;
const PAD_B = 32;

const scoreChartPoints = computed<ScoreChartPoint[]>(() => {
  const recent = props.overview?.score_trend ?? [];
  if (recent.length === 0) return [];
  const innerW = CHART_W - PAD_L - PAD_R;
  const innerH = CHART_H - PAD_T - PAD_B;
  const stepX = recent.length > 1 ? innerW / (recent.length - 1) : 0;

  return recent.map((item, idx) => {
    const score = Math.max(0, Math.min(100, Number(item.score)));
    const x = recent.length === 1 ? PAD_L + innerW / 2 : PAD_L + idx * stepX;
    const y = PAD_T + innerH - (score / 100) * innerH;
    return {
      label: `v${item.version_no}`,
      shortDate: formatShortDateTime(item.created_at),
      title: item.assignment_title,
      score,
      status: item.status,
      x: Math.round(x * 10) / 10,
      y: Math.round(y * 10) / 10,
    };
  });
});

const scorePolylinePoints = computed(() =>
  scoreChartPoints.value.map((p) => `${p.x},${p.y}`).join(" ")
);

const scoreAreaPoints = computed(() => {
  const pts = scoreChartPoints.value;
  if (pts.length === 0) return "";
  const baseY = CHART_H - PAD_B;
  return `${pts[0].x},${baseY} ${scorePolylinePoints.value} ${pts[pts.length - 1].x},${baseY}`;
});
</script>

<template>
  <section v-if="mode === 'overview'" class="overview-wrap">
    <div class="overview-grid">
      <!-- 基本档案 -->
      <div class="ov-card">
        <div class="ov-card-head">
          <h3>基本档案</h3>
        </div>
        <div class="kv-list">
          <div class="kv-row">
            <span class="kv-k">姓名</span>
            <strong>{{ user?.display_name || "—" }}</strong>
          </div>
          <div class="kv-row">
            <span class="kv-k">学号 / 账号</span>
            <span class="ec-mono">{{ user?.student_no || user?.username || "—" }}</span>
          </div>
          <div class="kv-row">
            <span class="kv-k">所属班级</span>
            <span>{{ primaryClassSummaryText }}</span>
          </div>
          <div class="kv-row">
            <span class="kv-k">做题统计</span>
            <span>
              <strong class="teal-num">{{ passedAssignmentCount }}</strong> 通过 /
              {{ submittedAssignmentCount }} 尝试 / {{ totalSubmissionCount }} 提交（通过率 {{ acRateText }}）
            </span>
          </div>
          <div class="kv-row">
            <span class="kv-k">终审均分</span>
            <span>
              <strong class="teal-num">
                {{ avgFinalScore != null ? `${avgFinalScore} 分` : "暂无终审成绩" }}
              </strong>
              <span v-if="passedAssignmentCount > 0" class="muted-note">
                （公开题 {{ passedAssignmentCount }}/{{ totalPublicAssignmentCount }}）
              </span>
            </span>
          </div>
          <div class="kv-row">
            <span class="kv-k">最近提交</span>
            <span class="ec-mono">{{ latestSubmitTime }}</span>
          </div>
          <div class="kv-row">
            <span class="kv-k">注册时间</span>
            <span class="ec-mono">{{ formatDateTime(user?.created_at) }}</span>
          </div>
        </div>
      </div>

      <!-- 最近 5 条提交动态（直通「提交记录」Tab，不再嵌套子 Tab） -->
      <div class="ov-card">
        <div class="ov-card-head">
          <h3>最近提交动态</h3>
          <button type="button" class="link-btn" @click="emit('view-all-submissions')">
            全部记录 →
          </button>
        </div>

        <div v-if="recentFiveSubmissions.length === 0" class="recent-empty">
          暂无提交记录
        </div>

        <div v-else class="recent-list">
          <div
            v-for="row in recentFiveSubmissions"
            :key="row.id"
            class="recent-row"
            @click="emit('go-workbench', row.assignment_id, row.id)"
          >
            <div class="rr-left">
              <div class="rr-title">{{ row.assignment_title }}</div>
              <div class="rr-meta ec-mono">
                v{{ row.version_no }} · {{ formatShortDateTime(row.created_at) }}
              </div>
            </div>
            <div class="rr-right">
              <span
                v-if="row.is_public_training"
                class="ec-badge"
                :class="row.status === 'correct' ? 'b-green' : 'b-red'"
              >
                {{ row.status === "correct" ? "AC" : "WA" }}
              </span>
              <span
                v-else
                class="ec-badge"
                :class="getStudentStatusBadge(row.status).badgeClass"
              >
                {{
                  row.final_score != null
                    ? `终审 ${row.final_score}`
                    : row.ai_score != null
                      ? `AI ${row.ai_score}`
                      : getStudentStatusBadge(row.status).label
                }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 近期提交得分趋势 -->
    <div class="ov-card chart-card">
      <div class="chart-head">
        <div class="chart-title">近期提交得分趋势</div>
        <div class="chart-sub">
          展示最近 {{ scoreChartPoints.length }} 次含评分提交（终审分优先，否则取 AI 初审建议分）
        </div>
      </div>

      <div v-if="scoreChartPoints.length === 0" class="chart-empty">
        暂无可绘制的评分提交记录，完成首次代码提交后将自动生成趋势曲线。
      </div>

      <div v-else class="chart-svg-wrap">
        <svg
          :viewBox="`0 0 ${CHART_W} ${CHART_H}`"
          class="score-chart-svg"
          role="img"
          aria-label="近期提交得分趋势图"
        >
          <g v-for="tick in [0, 25, 50, 75, 100]" :key="tick">
            <line
              :x1="PAD_L"
              :x2="CHART_W - PAD_R"
              :y1="PAD_T + (CHART_H - PAD_T - PAD_B) * (1 - tick / 100)"
              :y2="PAD_T + (CHART_H - PAD_T - PAD_B) * (1 - tick / 100)"
              stroke="#e4ddd1"
              stroke-dasharray="3 3"
            />
            <text
              :x="PAD_L - 8"
              :y="PAD_T + (CHART_H - PAD_T - PAD_B) * (1 - tick / 100) + 4"
              text-anchor="end"
              class="axis-tick"
            >
              {{ tick }}
            </text>
          </g>

          <defs>
            <linearGradient id="scoreAreaGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#6c618a" stop-opacity="0.22" />
              <stop offset="100%" stop-color="#6c618a" stop-opacity="0.02" />
            </linearGradient>
          </defs>
          <polygon :points="scoreAreaPoints" fill="url(#scoreAreaGrad)" />

          <polyline
            :points="scorePolylinePoints"
            fill="none"
            stroke="#6c618a"
            stroke-width="2.2"
            stroke-linejoin="round"
            stroke-linecap="round"
          />

          <g
            v-for="(pt, idx) in scoreChartPoints"
            :key="`${pt.title}-${idx}`"
            class="chart-pt-group"
            @mouseenter="hoveredPointIdx = idx"
            @mouseleave="hoveredPointIdx = null"
          >
            <circle
              :cx="pt.x"
              :cy="pt.y"
              :r="hoveredPointIdx === idx ? 5.5 : 3.8"
              fill="#fffdf9"
              stroke="#6c618a"
              stroke-width="2.2"
            />
            <text
              v-if="
                scoreChartPoints.length <= 8 ||
                idx === 0 ||
                idx === scoreChartPoints.length - 1 ||
                idx % 2 === 0
              "
              :x="pt.x"
              :y="CHART_H - 10"
              text-anchor="middle"
              class="axis-tick"
            >
              {{ pt.shortDate.slice(0, 5) }}
            </text>
          </g>
        </svg>

        <div
          v-if="hoveredPointIdx !== null && scoreChartPoints[hoveredPointIdx]"
          class="chart-hover-bar"
        >
          <strong>{{ scoreChartPoints[hoveredPointIdx].title }}</strong>
          <span class="ec-mono">{{ scoreChartPoints[hoveredPointIdx].label }}</span>
          <span>
            得分：<strong>{{ scoreChartPoints[hoveredPointIdx].score }} 分</strong>
          </span>
          <span class="muted-note">{{ scoreChartPoints[hoveredPointIdx].shortDate }}</span>
        </div>
      </div>
    </div>
  </section>

  <!-- 账号设置面板 -->
  <section v-else class="ov-card settings-panel">
    <div class="setting-row">
      <div class="setting-info">
        <div class="setting-title">主力编程语言徽章</div>
        <div class="setting-desc">默认按历史提交频率自动识别，也可手动指定展示</div>
      </div>
      <div class="setting-ctrl">
        <select v-model="preferredLang" class="pref-select">
          <option value="auto">自动识别（按提交记录）</option>
          <option value="python">Python 3</option>
          <option value="c">C 11</option>
          <option value="cpp">C++ 17</option>
        </select>
        <button type="button" class="ec-btn ec-btn-primary ec-btn-sm" @click="savePreferences">
          <AppIcon name="check" :size="13" />
          保存偏好
        </button>
      </div>
    </div>

    <div class="pwd-card">
      <div class="pwd-head">
        <div class="setting-title">账号安全 · 修改登录密码</div>
        <div class="setting-desc">
          若初始密码为学号，建议及时修改为个人密码；忘记密码可联系任课教师在班级管理中重置
        </div>
      </div>

      <div v-if="pwdError" class="pwd-err">{{ pwdError }}</div>

      <form class="pwd-form" @submit.prevent="handleChangePassword">
        <div class="pwd-field">
          <label for="prof-old-pwd">当前密码</label>
          <input
            id="prof-old-pwd"
            v-model="oldPassword"
            type="password"
            autocomplete="current-password"
            placeholder="请输入当前密码"
            @input="pwdError = ''"
          />
        </div>
        <div class="pwd-field">
          <label for="prof-new-pwd">新密码</label>
          <input
            id="prof-new-pwd"
            v-model="newPassword"
            type="password"
            autocomplete="new-password"
            placeholder="至少 6 位新密码"
            @input="pwdError = ''"
          />
        </div>
        <div class="pwd-field">
          <label for="prof-confirm-pwd">确认新密码</label>
          <input
            id="prof-confirm-pwd"
            v-model="confirmNewPassword"
            type="password"
            autocomplete="new-password"
            placeholder="请再次输入新密码"
            @input="pwdError = ''"
          />
        </div>
        <div class="pwd-actions">
          <button type="submit" class="ec-btn ec-btn-primary" :disabled="changingPwd">
            {{ changingPwd ? "正在更新密码..." : "确认修改密码" }}
          </button>
        </div>
      </form>
    </div>
  </section>
</template>

<style scoped>
.overview-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.overview-grid {
  display: grid;
  grid-template-columns: 1.15fr 1fr;
  gap: 16px;
}

.ov-card {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 18px 20px;
  box-shadow: var(--shadow-card);
}

.ov-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.ov-card-head h3 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 700;
  color: var(--text);
}

.kv-list {
  display: flex;
  flex-direction: column;
}

.kv-row {
  display: grid;
  grid-template-columns: 96px 1fr;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 13px;
  align-items: center;
}

.kv-row:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.kv-k {
  color: var(--muted);
}

.teal-num {
  color: var(--primary-hover);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.muted-note {
  color: var(--muted);
  font-size: 12px;
}

.link-btn {
  border: none;
  background: transparent;
  color: var(--primary);
  font-weight: 600;
  font-size: 12.6px;
  cursor: pointer;
  padding: 0;
}

.link-btn:hover {
  text-decoration: underline;
}

.recent-empty {
  padding: 28px 12px;
  text-align: center;
  color: var(--muted);
  font-size: 13px;
}

.recent-list {
  display: flex;
  flex-direction: column;
}

.recent-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 8px;
  border-bottom: 1px solid var(--border-subtle);
  border-radius: 8px;
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.recent-row:last-child {
  border-bottom: none;
}

.recent-row:hover {
  background: var(--subtle-2);
}

.rr-left {
  min-width: 0;
}

.rr-title {
  font-size: 13.2px;
  font-weight: 600;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rr-meta {
  margin-top: 2px;
  font-size: 11.6px;
  color: var(--muted);
}

.rr-right {
  flex-shrink: 0;
}

.chart-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.chart-title {
  font-size: 14.5px;
  font-weight: 700;
  color: var(--text);
}

.chart-sub {
  font-size: 12px;
  color: var(--muted);
}

.chart-empty {
  padding: 28px 16px;
  text-align: center;
  font-size: 13px;
  color: var(--muted);
}

.chart-svg-wrap {
  width: 100%;
}

.score-chart-svg {
  width: 100%;
  height: auto;
  display: block;
}

.axis-tick {
  font-size: 11px;
  fill: var(--muted);
  font-family: var(--mono);
}

.chart-pt-group {
  cursor: pointer;
}

.chart-hover-bar {
  margin-top: 10px;
  padding: 8px 13px;
  border-radius: 8px;
  background: var(--primary-soft);
  border: 1px solid var(--primary-border);
  color: var(--primary-hover);
  font-size: 12.6px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.settings-panel {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.setting-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border-subtle);
}

.setting-ctrl {
  display: flex;
  align-items: center;
  gap: 8px;
}

.setting-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text);
}

.setting-desc {
  margin-top: 2px;
  font-size: 12.5px;
  color: var(--muted);
}

.pref-select {
  height: 32px;
  padding: 0 10px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--surface);
  color: var(--text);
  font-size: 13px;
}

.pwd-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.pwd-err {
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.6px;
}

.pwd-form {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 12px;
  align-items: end;
}

.pwd-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.pwd-field label {
  font-size: 12.4px;
  font-weight: 600;
  color: var(--text-2);
}

.pwd-field input {
  height: 36px;
  padding: 0 11px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--subtle-2);
  color: var(--text);
  font-size: 13px;
}

.pwd-field input:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(108, 97, 138, 0.16);
}

.pwd-actions {
  grid-column: 1 / -1;
}

@media (max-width: 860px) {
  .overview-grid {
    grid-template-columns: 1fr;
  }
}
</style>
