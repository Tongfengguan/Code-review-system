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
    <div class="intro-box">
      <div class="intro-icon-tile">
        <AppIcon name="file-code" :size="24" />
      </div>
      <h1 class="intro-title">我的题目</h1>
      <p class="intro-desc">
        汇总已提交过的通过与未通过题目，快速定位待修改与已归档作业
      </p>

      <div class="intro-filter-bar">
        <select
          :value="scope"
          class="f-select"
          @change="emit('update:scope', ($event.target as HTMLSelectElement).value as ProfileProblemScope)"
        >
          <option value="submitted">提交过的题目 ({{ submittedCount }})</option>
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
    </div>

    <div class="prob-summary-strip">
      <span class="sum-chip sum-pass">
        <AppIcon name="check" :size="13" />
        已通过：<strong>{{ passedCount }}</strong> 题
      </span>
      <span class="sum-chip sum-fail">
        <AppIcon name="minus" :size="13" />
        已提交未通过：<strong>{{ unpassedCount }}</strong> 题
      </span>
      <span class="sum-chip sum-total">
        当前筛选结果：<strong>{{ items.length }}</strong> 题
      </span>
    </div>

    <div class="ec-table-card">
      <div class="table-wrap">
        <table class="ec-table prof-tbl">
          <thead>
            <tr>
              <th style="width: 50px; text-align: center">结果</th>
              <th style="width: 56px">序号</th>
              <th>题目</th>
              <th style="width: 82px">语言</th>
              <th style="width: 116px">当前状态</th>
              <th style="width: 82px">我的得分</th>
              <th style="width: 72px">提交</th>
              <th style="width: 96px">AC / 参与</th>
              <th style="width: 126px; text-align: right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="items.length === 0">
              <td colspan="9" class="ec-empty-td">当前筛选条件下暂无符合条件的题目</td>
            </tr>
            <tr v-for="(item, idx) in items" :key="item.id">
              <td style="text-align: center">
                <StatusGlyph :status="item.my_latest_status" />
              </td>
              <td class="ec-mono muted-cell">#{{ String(idx + 1).padStart(2, "0") }}</td>
              <td class="col-title-td">
                <div class="title-with-src">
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
                          ? "公开日常训练"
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
              </td>
              <td class="ec-mono">{{ item.my_submission_count }} 次</td>
              <td class="ec-mono muted-cell">
                {{ item.passed_count }} / {{ item.participant_count }}
              </td>
              <td style="text-align: right">
                <div class="ec-row-actions">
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
                    <AppIcon name="send" :size="12" />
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

.intro-box {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 20px 24px;
  box-shadow: var(--shadow-card);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 7px;
}

.intro-icon-tile {
  width: 46px;
  height: 46px;
  border-radius: 13px;
  background: linear-gradient(135deg, var(--primary-soft) 0%, var(--blush-soft) 100%);
  border: 1.5px solid var(--primary-border);
  color: var(--primary-hover);
  display: flex;
  align-items: center;
  justify-content: center;
}

.intro-title {
  margin: 2px 0 0;
  font-size: 19px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.015em;
}

.intro-desc {
  margin: 0;
  font-size: 12.8px;
  color: var(--muted);
}

.intro-filter-bar {
  margin-top: 10px;
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px;
  width: 100%;
}

.f-select,
.f-input {
  height: 34px;
  padding: 0 11px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: #fafbfd;
  color: var(--text);
  font-size: 13px;
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s;
}

.f-select {
  min-width: 168px;
}

.f-select-sm {
  min-width: 112px;
}

.f-input {
  min-width: 224px;
}

.f-select:focus,
.f-input:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.prob-summary-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.sum-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: 8px;
  font-size: 12.6px;
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--text-2);
  box-shadow: var(--shadow-xs);
}

.sum-pass {
  color: var(--green-text);
  background: var(--green-soft);
  border-color: var(--green-border);
}

.sum-fail {
  color: var(--amber-text);
  background: var(--amber-soft);
  border-color: var(--amber-border);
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
