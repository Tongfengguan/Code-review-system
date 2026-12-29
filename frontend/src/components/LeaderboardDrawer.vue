<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { LeaderboardResponse } from "@/types/api";
import { getAssignmentLeaderboardApi } from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { formatShortDateTime } from "@/utils/format";
import AppIcon from "@/components/AppIcon.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";

const props = defineProps<{
  modelValue: boolean;
  assignmentId: string | null;
  assignmentTitle?: string;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", val: boolean): void;
}>();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const board = ref<LeaderboardResponse | null>(null);

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (v) => emit("update:modelValue", v),
});

async function loadLeaderboard(): Promise<void> {
  if (!props.assignmentId || !visible.value) return;
  loading.value = true;
  errorMsg.value = "";
  try {
    board.value = await getAssignmentLeaderboardApi(props.assignmentId);
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "加载排行榜数据失败，请稍后再试");
  } finally {
    loading.value = false;
  }
}

watch(
  () => [props.modelValue, props.assignmentId] as const,
  ([isOpen, id]) => {
    if (isOpen && id) {
      void loadLeaderboard();
    }
  }
);
</script>

<template>
  <el-drawer
    v-model="visible"
    size="min(560px, 94vw)"
    append-to-body
    :title="assignmentTitle ? `班级排行榜 · ${assignmentTitle}` : '班级脱敏排行榜 (Top 10)'"
  >
    <div v-loading="loading" class="lb-wrap">
      <ErrorBanner
        v-if="errorMsg"
        :message="errorMsg"
        retry-text="重试"
        @retry="loadLeaderboard"
      />

      <template v-else-if="board">
        <!-- 本人排名状态高亮横幅 -->
        <div
          v-if="board.my_rank !== null && board.my_rank !== undefined"
          class="my-rank-banner ranked"
        >
          <div>
            <div class="mr-title">
              <AppIcon name="trophy" :size="15" />
              <span>我的当前排名：<strong>第 {{ board.my_rank }} 名</strong></span>
            </div>
            <div class="mr-sub">
              {{ board.my_status_hint || "已通过教师人工终审并计入班级榜单" }}
            </div>
          </div>
          <div class="mr-score">
            <span class="num">
              {{ board.is_public_training ? "AC" : (board.my_final_score ?? "—") }}
            </span>
            <span class="unit">{{ board.is_public_training ? "全部通过" : "核定分" }}</span>
          </div>
        </div>

        <div v-else class="my-rank-banner unranked">
          <div class="mr-title">
            {{
              board.my_status_hint ||
              (board.is_public_training ? "暂未 AC，全部样例通过后自动上榜" : "暂未通过教师终审，暂未上榜")
            }}
          </div>
          <div class="mr-sub">
            当前已通过 <strong>{{ board.passed_count }}</strong> / 参与
            <strong>{{ board.participant_count }}</strong> 人（{{
              board.is_public_training
                ? "公开日常训练通过全部样例（AC）即自动上榜，按提交次数与 AC 时间排序"
                : "仅教师终审核定通过的同学计入榜单"
            }}）
          </div>
        </div>

        <div class="lb-meta-row">
          <span class="lb-sec-title">脱敏 Top 10 荣誉榜单</span>
          <span class="lb-stat-text">
            已通过 {{ board.passed_count }} / 参与 {{ board.participant_count }} 人
          </span>
        </div>

        <div v-if="board.top_entries.length === 0" class="lb-empty">
          {{
            board.is_public_training
              ? "暂无同学 AC 通过，快去拿下本题首杀吧！"
              : "暂无同学通过教师终审，快去提交拿首榜吧！"
          }}
        </div>

        <div v-else class="ec-table-card lb-table-card">
          <table class="ec-table lb-table">
            <thead>
              <tr>
                <th style="width: 62px">名次</th>
                <th>同学</th>
                <th>学号</th>
                <th style="width: 84px">{{ board.is_public_training ? "结果" : "核定分" }}</th>
                <th style="width: 72px">提交</th>
                <th style="width: 108px">{{ board.is_public_training ? "AC 时间" : "过审时间" }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in board.top_entries"
                :key="`${row.rank_no}-${row.masked_student_no ?? row.masked_display_name}`"
                :class="{ 'is-me-row': row.is_me }"
              >
                <td>
                  <span
                    class="rank-pill"
                    :class="{
                      gold: row.rank_no === 1,
                      silver: row.rank_no === 2,
                      bronze: row.rank_no === 3,
                    }"
                  >
                    #{{ row.rank_no }}
                  </span>
                </td>
                <td>
                  <span class="lb-name-cell">
                    <strong>{{ row.masked_display_name }}</strong>
                    <span v-if="row.is_me" class="me-tag">我</span>
                  </span>
                </td>
                <td>
                  <code>{{ row.masked_student_no || "—" }}</code>
                </td>
                <td>
                  <span v-if="board.is_public_training" class="ec-badge b-green">AC</span>
                  <strong v-else class="score-cell">{{ row.final_score }} 分</strong>
                </td>
                <td class="muted-cell">{{ row.submit_attempts }} 次</td>
                <td class="muted-cell">{{ formatShortDateTime(row.reviewed_at) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>
  </el-drawer>
</template>

<style scoped>
.lb-wrap {
  display: flex;
  flex-direction: column;
  gap: 15px;
  min-height: 220px;
}

.my-rank-banner {
  padding: 15px 17px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.my-rank-banner.ranked {
  background: linear-gradient(135deg, #ecfdf5 0%, #f4fdf9 100%);
  border: 1px solid var(--green-border);
  color: var(--green-text);
}

.my-rank-banner.unranked {
  display: block;
  background: var(--subtle-2);
  border: 1px solid var(--border);
  color: var(--text-2);
}

.mr-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14.5px;
  font-weight: 600;
  margin-bottom: 4px;
}

.mr-sub {
  font-size: 12.4px;
  opacity: 0.9;
  line-height: 1.5;
}

.mr-score {
  text-align: right;
  flex-shrink: 0;
}

.mr-score .num {
  display: block;
  font-size: 28px;
  font-weight: 800;
  line-height: 1;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
}

.mr-score .unit {
  font-size: 11.4px;
}

.lb-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 2px;
}

.lb-sec-title {
  font-size: 13.4px;
  font-weight: 700;
  color: var(--text);
}

.lb-stat-text {
  font-size: 12.2px;
  color: var(--muted);
}

.lb-empty {
  padding: 42px 16px;
  text-align: center;
  color: var(--muted);
  background: var(--subtle-2);
  border: 1px dashed var(--border-strong);
  border-radius: 11px;
  font-size: 13.4px;
}

.lb-table-card {
  border-radius: 12px;
  overflow-x: auto;
  box-shadow: var(--shadow-xs);
}

.lb-table {
  --ec-tbl-fs: 12.8px;
  --ec-th-py: 10px;
  --ec-th-px: 10px;
  --ec-td-py: 11px;
  --ec-td-px: 10px;
}

.lb-table th,
.lb-table td {
  white-space: nowrap;
}

.lb-name-cell {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.lb-table tr.is-me-row td {
  background: var(--primary-soft);
}

.rank-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  height: 23px;
  padding: 0 7px;
  border-radius: 7px;
  font-family: var(--mono);
  font-size: 11.8px;
  font-weight: 700;
  background: var(--subtle);
  color: var(--text-2);
}

.rank-pill.gold {
  background: linear-gradient(135deg, #fef3c7 0%, #fde68a 100%);
  color: #92400e;
  border: 1px solid rgba(245, 158, 11, 0.35);
}

.rank-pill.silver {
  background: linear-gradient(135deg, #f1f5f9 0%, #e2e8f0 100%);
  color: #334155;
  border: 1px solid rgba(100, 116, 139, 0.28);
}

.rank-pill.bronze {
  background: linear-gradient(135deg, #ffedd5 0%, #fed7aa 100%);
  color: #9a3412;
  border: 1px solid rgba(234, 88, 12, 0.28);
}

.me-tag {
  padding: 1px 6px;
  border-radius: 99px;
  background: var(--primary);
  color: #ffffff;
  font-size: 10.8px;
  font-weight: 600;
  flex-shrink: 0;
}

.score-cell {
  color: var(--green-text);
  font-variant-numeric: tabular-nums;
}

.muted-cell {
  color: var(--muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
</style>
