<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { LeaderboardResponse } from "@/types/api";
import { getAssignmentLeaderboardApi } from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import { formatShortDateTime } from "@/utils/format";
import AppIcon from "@/components/AppIcon.vue";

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
    errorMsg.value =
      err instanceof ApiHttpError ? err.detail : "加载排行榜数据失败，请稍后再试";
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
    size="520px"
    append-to-body
    :title="assignmentTitle ? `班级排行榜 · ${assignmentTitle}` : '班级脱敏排行榜 (Top 10)'"
  >
    <div v-loading="loading" class="lb-wrap">
      <div v-if="errorMsg" class="lb-err">
        <span>{{ errorMsg }}</span>
        <button type="button" class="ec-btn ec-btn-sm" @click="loadLeaderboard">重试</button>
      </div>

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
            <span class="num">{{ board.my_final_score ?? "—" }}</span>
            <span class="unit">核定分</span>
          </div>
        </div>

        <div v-else class="my-rank-banner unranked">
          <div class="mr-title">
            {{ board.my_status_hint || "暂未通过教师终审，暂未上榜" }}
          </div>
          <div class="mr-sub">
            全班当前已通过 <strong>{{ board.passed_count }}</strong> / 参与
            <strong>{{ board.participant_count }}</strong> 人（仅教师核定通过标
            <code>correct</code> 的同学计入榜单）
          </div>
        </div>

        <div class="lb-meta-row">
          <span class="lb-sec-title">脱敏 Top 10 荣誉榜单</span>
          <span class="lb-stat-text">
            已通过 {{ board.passed_count }} / 参与 {{ board.participant_count }} 人
          </span>
        </div>

        <div v-if="board.top_entries.length === 0" class="lb-empty">
          暂无同学通过教师终审，快去提交拿首榜吧！
        </div>

        <div v-else class="lb-table-card">
          <table class="lb-table">
            <thead>
              <tr>
                <th style="width: 62px">名次</th>
                <th>同学</th>
                <th>学号</th>
                <th style="width: 84px">核定分</th>
                <th style="width: 72px">提交</th>
                <th style="width: 108px">过审时间</th>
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
                  <strong>{{ row.masked_display_name }}</strong>
                  <span v-if="row.is_me" class="me-tag">我</span>
                </td>
                <td>
                  <code>{{ row.masked_student_no || "—" }}</code>
                </td>
                <td>
                  <strong class="score-cell">{{ row.final_score }} 分</strong>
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

.lb-err {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 14px;
  border-radius: 10px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 13px;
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
  background: #fafbfd;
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
  background: #fafbfd;
  border: 1px dashed var(--border-strong);
  border-radius: 11px;
  font-size: 13.4px;
}

.lb-table-card {
  border: 1px solid var(--border);
  border-radius: 12px;
  overflow: hidden;
  background: var(--surface);
  box-shadow: var(--shadow-xs);
}

.lb-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13.2px;
}

.lb-table th {
  text-align: left;
  padding: 10px 12px;
  font-size: 11.8px;
  font-weight: 600;
  color: var(--muted);
  background: var(--subtle-2);
  border-bottom: 1px solid var(--border);
}

.lb-table td {
  padding: 11px 12px;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: middle;
}

.lb-table tr:last-child td {
  border-bottom: none;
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
  margin-left: 5px;
  padding: 1px 6px;
  border-radius: 99px;
  background: var(--primary);
  color: #ffffff;
  font-size: 10.8px;
  font-weight: 600;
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
