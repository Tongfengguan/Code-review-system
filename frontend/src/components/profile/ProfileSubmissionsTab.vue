<script setup lang="ts">
import type {
  AssignmentLanguage,
  ProfileSubmissionItemDTO,
  SubmissionStatus,
} from "@/types/api";
import AppIcon from "@/components/AppIcon.vue";
import SimplePagerBar from "@/components/common/SimplePagerBar.vue";
import {
  formatLanguageLabel,
  formatShortDateTime,
  getStudentStatusBadge,
} from "@/utils/format";

defineProps<{
  items: ProfileSubmissionItemDTO[];
  total: number;
  page: number;
  pageSize: number;
  keyword: string;
  statusFilter: "" | SubmissionStatus;
  languageFilter: "" | AssignmentLanguage;
}>();

const emit = defineEmits<{
  (e: "update:page", val: number): void;
  (e: "update:keyword", val: string): void;
  (e: "update:statusFilter", val: "" | SubmissionStatus): void;
  (e: "update:languageFilter", val: "" | AssignmentLanguage): void;
  (e: "reset"): void;
  (e: "refresh"): void;
  (e: "go-workbench", assignmentId: string, submissionId?: string): void;
}>();
</script>

<template>
  <section class="tab-section">
    <div class="compact-toolbar">
      <div class="toolbar-l">
        <input
          :value="keyword"
          type="text"
          class="f-input"
          placeholder="搜索题目名称或版本号（如 v2）..."
          @input="emit('update:keyword', ($event.target as HTMLInputElement).value)"
        />

        <select
          :value="statusFilter"
          class="f-select"
          @change="
            emit(
              'update:statusFilter',
              ($event.target as HTMLSelectElement).value as '' | SubmissionStatus
            )
          "
        >
          <option value="">全部状态</option>
          <option value="correct">已通过 / AC</option>
          <option value="ai_passed">AI 已达标（待整组提交）</option>
          <option value="pending_teacher">待教师终审</option>
          <option value="returned">教师退回修改</option>
          <option value="ai_rejected">未通过 / WA</option>
          <option value="superseded">已被新版覆盖</option>
          <option value="failed">评审异常</option>
        </select>

        <select
          :value="languageFilter"
          class="f-select f-select-sm"
          @change="
            emit(
              'update:languageFilter',
              ($event.target as HTMLSelectElement).value as '' | AssignmentLanguage
            )
          "
        >
          <option value="">全部语言</option>
          <option value="python">Python 3</option>
          <option value="c">C 11</option>
          <option value="cpp">C++ 17</option>
        </select>

        <button type="button" class="ec-btn ec-btn-sm" @click="emit('reset')">重置</button>
      </div>

      <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="emit('refresh')">
        <AppIcon name="refresh" :size="13" />
        刷新
      </button>
    </div>

    <div class="ec-table-card">
      <div class="table-wrap">
        <table class="ec-table prof-tbl">
          <thead>
            <tr>
              <th>题目与版本</th>
              <th style="width: 120px">状态</th>
              <th style="width: 165px">公开 · AI / 终审分</th>
              <th style="width: 88px">语言</th>
              <th style="width: 120px">提交时间</th>
              <th style="width: 96px; text-align: right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="items.length === 0">
              <td colspan="6" class="ec-empty-td">当前筛选条件下暂无提交记录</td>
            </tr>
            <tr v-for="row in items" :key="row.id">
              <td class="col-title-td">
                <div class="title-with-src">
                  <button
                    type="button"
                    class="table-link"
                    @click="emit('go-workbench', row.assignment_id, row.id)"
                  >
                    {{ row.assignment_title }}
                  </button>
                  <span class="ver-pill ec-mono">v{{ row.version_no }}</span>
                  <span
                    class="ec-badge src-mini"
                    :class="row.source_type === 'set' ? 'b-blue' : 'b-gray'"
                    :title="row.set_title || undefined"
                  >
                    {{
                      row.source_type === "set"
                        ? row.set_title
                          ? `套题 · ${row.set_title}`
                          : "班级套题"
                        : row.is_public_training
                          ? "公开训练"
                          : "公开题库"
                    }}
                  </span>
                </div>
              </td>
              <td>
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
                  <AppIcon :name="getStudentStatusBadge(row.status).icon" :size="12" />
                  {{ getStudentStatusBadge(row.status).label }}
                </span>
              </td>
              <td class="ec-mono">
                <span class="muted-cell">
                  {{
                    row.public_total_count != null
                      ? `${row.public_passed_count ?? 0}/${row.public_total_count}`
                      : "—"
                  }}
                </span>
                <span class="muted-cell"> · </span>
                <span v-if="row.is_public_training" class="muted-cell">不计分</span>
                <template v-else>
                  <span>{{ row.ai_score != null ? row.ai_score : "—" }}</span>
                  <span class="muted-cell"> / </span>
                  <strong v-if="row.final_score != null" class="teal-num">
                    {{ row.final_score }}
                  </strong>
                  <span v-else class="muted-cell">—</span>
                </template>
              </td>
              <td>
                <span class="ec-badge b-gray ec-mono">
                  {{ formatLanguageLabel(row.language) }}
                </span>
              </td>
              <td class="muted-cell ec-mono">{{ formatShortDateTime(row.created_at) }}</td>
              <td style="text-align: right">
                <button
                  type="button"
                  class="ec-btn ec-btn-ghost ec-btn-sm"
                  title="直达该历史版本的只读代码与评审报告"
                  @click="emit('go-workbench', row.assignment_id, row.id)"
                >
                  查看快照
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <SimplePagerBar
        :page="page"
        :page-size="pageSize"
        :total="total"
        unit-label="条记录"
        @update:page="emit('update:page', $event)"
      />
    </div>
  </section>
</template>

<style scoped>
.tab-section {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.compact-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.toolbar-l {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.f-select,
.f-input {
  height: 34px;
  padding: 0 11px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--surface);
  color: var(--text);
  font-size: 13px;
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s;
}

.f-select {
  min-width: 156px;
}

.f-select-sm {
  min-width: 108px;
}

.f-input {
  min-width: 215px;
}

.f-select:focus,
.f-input:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(108, 97, 138, 0.16);
}

.table-wrap {
  width: 100%;
  overflow-x: auto;
}

.prof-tbl {
  --ec-tbl-fs: 12.8px;
  --ec-th-py: 11px;
  --ec-th-px: 10px;
  --ec-td-py: 11px;
  --ec-td-px: 10px;
}

.prof-tbl th,
.prof-tbl td {
  white-space: nowrap;
}

.prof-tbl td.col-title-td {
  white-space: normal;
  min-width: 120px;
}

.sub-id-tag {
  color: var(--text-2);
  font-size: 12.4px;
}

.ver-pill {
  margin-left: 6px;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--subtle);
  color: var(--text-2);
  font-size: 11.4px;
  font-weight: 600;
}

.teal-num {
  color: var(--primary);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.muted-cell {
  color: var(--muted);
}

.table-link {
  border: none;
  background: transparent;
  padding: 0;
  color: var(--primary);
  font-weight: 600;
  font-size: 13.4px;
  cursor: pointer;
  text-align: left;
}

.table-link:hover {
  text-decoration: underline;
}
.title-with-src {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.src-mini {
  font-size: 10.8px;
  padding: 1px 6px;
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
