<script setup lang="ts">
import type {
  AssignmentLanguage,
  ProfileProblemItemDTO,
  ProfileProblemScope,
} from "@/types/api";
import AppIcon from "@/components/AppIcon.vue";
import StatusGlyph from "@/components/common/StatusGlyph.vue";
import { formatLanguageLabel, getStudentStatusBadge } from "@/utils/format";

defineProps<{
  items: ProfileProblemItemDTO[];
  scope: ProfileProblemScope;
  languageFilter: "" | AssignmentLanguage;
  keyword: string;
  submittedCount: number;
  passedCount: number;
  unpassedCount: number;
  totalPublicCount: number;
}>();

const emit = defineEmits<{
  (e: "update:scope", val: ProfileProblemScope): void;
  (e: "update:languageFilter", val: "" | AssignmentLanguage): void;
  (e: "update:keyword", val: string): void;
  (e: "reset"): void;
  (e: "go-workbench", assignmentId: string): void;
  (e: "view-submissions", title: string): void;
}>();
</script>

<template>
  <section class="tab-section">
    <div class="compact-toolbar">
      <div class="toolbar-l">
        <select
          :value="scope"
          class="f-select"
          @change="emit('update:scope', ($event.target as HTMLSelectElement).value as ProfileProblemScope)"
        >
          <option value="submitted">提交过的题目</option>
          <option value="passed">已通过的题目 ({{ passedCount }})</option>
          <option value="unpassed">未通过的题目 ({{ unpassedCount }})</option>
          <option value="all">全部可见题目 ({{ totalPublicCount }})</option>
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

        <input
          :value="keyword"
          type="text"
          class="f-input"
          placeholder="搜索题目名称或语言..."
          @input="emit('update:keyword', ($event.target as HTMLInputElement).value)"
        />

        <button
          type="button"
          class="ec-btn ec-btn-sm"
          title="重置筛选"
          @click="emit('reset')"
        >
          <AppIcon name="refresh" :size="13" />
          重置
        </button>
      </div>

      <span class="match-meta">
        匹配 <strong>{{ items.length }}</strong> 题
      </span>
    </div>

    <div class="ec-table-card">
      <div class="table-wrap">
        <table class="ec-table prof-tbl">
          <thead>
            <tr>
              <th>题目与来源</th>
              <th style="width: 90px">语言</th>
              <th style="width: 118px">当前状态</th>
              <th style="width: 138px">得分 · 提交</th>
              <th style="width: 96px">AC / 参与</th>
              <th style="width: 152px; text-align: right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="items.length === 0">
              <td colspan="6" class="ec-empty-td">当前筛选条件下暂无符合条件的题目</td>
            </tr>
            <tr v-for="item in items" :key="item.id">
              <td class="col-title-td">
                <div class="title-with-src">
                  <StatusGlyph :status="item.my_latest_status" />
                  <button
                    type="button"
                    class="table-link"
                    @click="emit('go-workbench', item.id)"
                  >
                    {{ item.title }}
                  </button>
                  <span
                    class="ec-badge src-mini"
                    :class="item.source_type === 'set' ? 'b-blue' : 'b-gray'"
                    :title="item.set_title || undefined"
                  >
                    {{
                      item.source_type === "set"
                        ? item.set_title
                          ? `套题 · ${item.set_title}`
                          : "班级套题"
                        : item.is_public_training
                          ? "公开训练"
                          : "公开题库"
                    }}
                  </span>
                </div>
              </td>
              <td>
                <span class="ec-badge b-gray ec-mono">
                  {{ formatLanguageLabel(item.language) }}
                </span>
              </td>
              <td>
                <span
                  v-if="item.is_public_training"
                  class="ec-badge"
                  :class="
                    item.my_latest_status === 'correct'
                      ? 'b-green'
                      : item.my_latest_status === 'unsubmitted'
                        ? 'b-gray'
                        : 'b-red'
                  "
                >
                  {{
                    item.my_latest_status === "correct"
                      ? "AC"
                      : item.my_latest_status === "unsubmitted"
                        ? "未作答"
                        : "WA"
                  }}
                </span>
                <span
                  v-else
                  class="ec-badge"
                  :class="getStudentStatusBadge(item.my_latest_status).badgeClass"
                >
                  <AppIcon
                    :name="getStudentStatusBadge(item.my_latest_status).icon"
                    :size="12"
                  />
                  {{ getStudentStatusBadge(item.my_latest_status).label }}
                </span>
              </td>
              <td class="ec-mono">
                <span v-if="item.is_public_training" class="muted-cell">不计分</span>
                <strong v-else-if="item.my_final_score != null" class="teal-num">
                  {{ item.my_final_score }} 分
                </strong>
                <span v-else-if="item.my_latest_ai_score != null">
                  {{ item.my_latest_ai_score }} 分
                </span>
                <span v-else class="muted-cell">—</span>
                <span class="muted-cell"> · {{ item.my_submission_count }} 次</span>
              </td>
              <td class="ec-mono muted-cell">
                {{ item.passed_count }} / {{ item.participant_count }}
              </td>
              <td style="text-align: right">
                <div class="prof-row-actions">
                  <button
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm"
                    title="查看该题提交记录"
                    @click="emit('view-submissions', item.title)"
                  >
                    记录
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-sm ec-btn-primary"
                    @click="emit('go-workbench', item.id)"
                  >
                    作答
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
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

.match-meta {
  font-size: 12.6px;
  color: var(--muted);
}

.match-meta strong {
  color: var(--text);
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
  min-width: 150px;
}

.f-select-sm {
  min-width: 108px;
}

.f-input {
  min-width: 210px;
}

.f-select:focus,
.f-input:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(108, 97, 138, 0.16);
}

.prof-row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: nowrap;
  white-space: nowrap;
  gap: 5px;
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
