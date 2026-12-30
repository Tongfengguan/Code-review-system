<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  AssignmentLanguage,
  BankProblemListItemResponse,
  ClassListItemResponse,
  TeacherSetDetailResponse,
} from "@/types/api";
import {
  createTeacherSetApi,
  getTeacherSetDetailApi,
  listTeacherBankProblemsApi,
  listTeacherClassesApi,
  updateTeacherSetApi,
} from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { formatLanguageLabel } from "@/utils/format";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";

interface SelectedSetItemRow {
  set_item_id: string | null;
  source_problem_id: string | null;
  title: string;
  language: AssignmentLanguage;
  ai_pass_threshold: number;
  weight_percent: number;
}

const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    editingSetId: string | null;
    defaultClassIds?: string[];
  }>(),
  {
    defaultClassIds: () => [],
  }
);

const emit = defineEmits<{
  (e: "update:modelValue", val: boolean): void;
  (e: "saved", detail: TeacherSetDetailResponse): void;
}>();

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (v) => emit("update:modelValue", v),
});

const isEditMode = computed<boolean>(() => Boolean(props.editingSetId));

const loading = ref<boolean>(false);
const saving = ref<boolean>(false);
const formError = ref<string>("");

const allClasses = ref<ClassListItemResponse[]>([]);
const readyBankProblems = ref<BankProblemListItemResponse[]>([]);
const bankSearch = ref<string>("");

// 表单数据
const title = ref<string>("");
const descriptionMd = ref<string>("");
const noDeadline = ref<boolean>(false);
const deadlineLocal = ref<string>("");
const isPublished = ref<boolean>(true);
const selectedClassIds = ref<string[]>([]);
const selectedItems = ref<SelectedSetItemRow[]>([]);
const hasStudentSubmissions = ref<boolean>(false);

function defaultFutureDeadlineLocal(days = 7): string {
  const d = new Date(Date.now() + days * 24 * 60 * 60 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T23:59`;
}

function isoToDatetimeLocal(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return defaultFutureDeadlineLocal();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const totalWeight = computed<number>(() => {
  const sum = selectedItems.value.reduce(
    (acc, it) => acc + (Number.isFinite(Number(it.weight_percent)) ? Number(it.weight_percent) : 0),
    0
  );
  return Math.round(sum * 100) / 100;
});

const isWeightValid = computed<boolean>(
  () =>
    selectedItems.value.length > 0 &&
    selectedItems.value.every(
      (it) => Number.isFinite(Number(it.weight_percent)) && Number(it.weight_percent) > 0
    ) &&
    Math.abs(totalWeight.value - 100) <= 0.01
);

watch(noDeadline, (isNoDeadline) => {
  if (!isNoDeadline && !deadlineLocal.value) {
    deadlineLocal.value = defaultFutureDeadlineLocal(7);
  }
});

watch([title, totalWeight, () => selectedClassIds.value.length, () => selectedItems.value.length], () => {
  if (formError.value) {
    formError.value = "";
  }
});

const filteredBankProblems = computed<BankProblemListItemResponse[]>(() => {
  const kw = bankSearch.value.trim().toLowerCase();
  const pickedSrcIds = new Set(
    selectedItems.value.map((x) => x.source_problem_id).filter(Boolean)
  );
  return readyBankProblems.value.filter((p) => {
    if (pickedSrcIds.has(p.id)) return false;
    if (!kw) return true;
    return (
      p.title.toLowerCase().includes(kw) ||
      formatLanguageLabel(p.language).toLowerCase().includes(kw)
    );
  });
});

async function initDrawer(): Promise<void> {
  loading.value = true;
  formError.value = "";
  bankSearch.value = "";
  try {
    const [clsList, bankList] = await Promise.all([
      listTeacherClassesApi(),
      listTeacherBankProblemsApi({ bank_status: "ready" }),
    ]);
    allClasses.value = clsList;
    readyBankProblems.value = bankList;

    if (props.editingSetId) {
      const detail = await getTeacherSetDetailApi(props.editingSetId);
      title.value = detail.title;
      descriptionMd.value = detail.description_md;
      noDeadline.value = !detail.deadline;
      deadlineLocal.value = detail.deadline ? isoToDatetimeLocal(detail.deadline) : "";
      isPublished.value = detail.is_published;
      selectedClassIds.value = detail.classes.map((c) => c.id);
      hasStudentSubmissions.value = detail.has_student_submissions;
      selectedItems.value = detail.items.map((it) => ({
        set_item_id: it.id,
        source_problem_id: it.source_problem_id ?? null,
        title: it.title,
        language: it.language,
        ai_pass_threshold: it.ai_pass_threshold,
        weight_percent: it.weight_percent,
      }));
    } else {
      title.value = "";
      descriptionMd.value = "";
      noDeadline.value = false;
      deadlineLocal.value = defaultFutureDeadlineLocal(7);
      isPublished.value = true;
      selectedClassIds.value = [...props.defaultClassIds];
      selectedItems.value = [];
      hasStudentSubmissions.value = false;
    }
  } catch (err: unknown) {
    formError.value = getApiErrorMessage(err, "加载班级与题库数据失败");
  } finally {
    loading.value = false;
  }
}

watch(
  () => [props.modelValue, props.editingSetId] as const,
  ([isOpen]) => {
    if (isOpen) {
      void initDrawer();
    }
  }
);

function toggleClass(classId: string): void {
  const idx = selectedClassIds.value.indexOf(classId);
  if (idx >= 0) {
    selectedClassIds.value.splice(idx, 1);
  } else {
    selectedClassIds.value.push(classId);
  }
}

function addProblemFromBank(prob: BankProblemListItemResponse): void {
  if (hasStudentSubmissions.value) {
    ElMessage.warning("已有学生作答记录，不可增删套题内的题目");
    return;
  }
  selectedItems.value.push({
    set_item_id: null,
    source_problem_id: prob.id,
    title: prob.title.replace(/^\[题库\]\s*/, ""),
    language: prob.language,
    ai_pass_threshold: prob.ai_pass_threshold,
    weight_percent: 0,
  });
  distributeWeightsEvenly();
}

function removeSelectedItem(index: number): void {
  if (hasStudentSubmissions.value) {
    ElMessage.warning("已有学生作答记录，不可移除套题内的题目");
    return;
  }
  selectedItems.value.splice(index, 1);
  if (selectedItems.value.length > 0) {
    distributeWeightsEvenly();
  }
}

function moveItem(index: number, delta: -1 | 1): void {
  const target = index + delta;
  if (target < 0 || target >= selectedItems.value.length) return;
  const arr = [...selectedItems.value];
  const [moved] = arr.splice(index, 1);
  arr.splice(target, 0, moved);
  selectedItems.value = arr;
}

function distributeWeightsEvenly(): void {
  const n = selectedItems.value.length;
  if (n === 0) return;
  const base = Math.floor((10000 / n)) / 100;
  let running = 0;
  selectedItems.value.forEach((it, idx) => {
    if (idx === n - 1) {
      it.weight_percent = Math.round((100 - running) * 100) / 100;
    } else {
      it.weight_percent = base;
      running = Math.round((running + base) * 100) / 100;
    }
  });
}

async function handleSave(): Promise<void> {
  if (saving.value || loading.value) return;
  formError.value = "";

  const cleanTitle = title.value.trim();
  if (!cleanTitle) {
    formError.value = "请填写套题名称";
    return;
  }
  if (isPublished.value && selectedClassIds.value.length === 0) {
    formError.value = "立即发布时至少需要勾选 1 个目标班级（或先存为草稿）";
    return;
  }
  if (selectedItems.value.length === 0) {
    formError.value = "请至少从私有题库拉取 1 道「已完成」题目组成套题";
    return;
  }
  if (selectedItems.value.some((it) => !Number.isFinite(Number(it.weight_percent)) || Number(it.weight_percent) <= 0)) {
    formError.value = "每道题的百分比权重必须为大于 0% 的有效数字";
    return;
  }
  if (!isWeightValid.value) {
    formError.value = `套题内所有题目权重总和必须等于 100%（当前合计 ${totalWeight.value}%）`;
    return;
  }

  let deadlineIso: string | null = null;
  if (!noDeadline.value) {
    if (!deadlineLocal.value) {
      formError.value = "请配置套题截止时间，或勾选「不设截止时间」";
      return;
    }
    const dt = new Date(deadlineLocal.value);
    if (Number.isNaN(dt.getTime())) {
      formError.value = "截止时间格式无效，请重新选择";
      return;
    }
    deadlineIso = dt.toISOString();
  }

  saving.value = true;
  try {
    let saved: TeacherSetDetailResponse;
    if (props.editingSetId) {
      saved = await updateTeacherSetApi(props.editingSetId, {
        title: cleanTitle,
        description_md: descriptionMd.value.trim(),
        deadline: deadlineIso,
        is_published: isPublished.value,
        class_ids: selectedClassIds.value,
        items: selectedItems.value.map((it, idx) => ({
          set_item_id: it.set_item_id,
          source_problem_id: it.source_problem_id,
          weight_percent: Number(it.weight_percent),
          sort_order: idx,
        })),
      });
    } else {
      saved = await createTeacherSetApi({
        title: cleanTitle,
        description_md: descriptionMd.value.trim(),
        deadline: deadlineIso,
        is_published: isPublished.value,
        class_ids: selectedClassIds.value,
        items: selectedItems.value.map((it, idx) => ({
          source_problem_id: it.source_problem_id as string,
          weight_percent: Number(it.weight_percent),
          sort_order: idx,
        })),
      });
    }
    ElMessage.success(props.editingSetId ? "套题配置已更新" : "作业套题组卷成功");
    emit("saved", saved);
    visible.value = false;
  } catch (err: unknown) {
    formError.value = getApiErrorMessage(err, "保存作业套题失败，请检查表单配置");
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-drawer
    v-model="visible"
    size="min(860px, 94vw)"
    append-to-body
    :title="isEditMode ? '编辑作业套题与权重' : '新建作业组卷（从私有题库拉题）'"
  >
    <div v-loading="loading" class="compose-shell">
      <div class="compose-body">
        <ErrorBanner :message="formError" />

        <!-- 1. 套题基础信息 -->
        <section class="sec-card">
          <div class="sec-title">1. 套题基本信息与发布设置</div>
          <div class="grid-2">
            <div class="fg">
              <label>套题标题 <span class="req">*</span></label>
              <input
                v-model="title"
                type="text"
                maxlength="128"
                placeholder="例如：第 3 周：递归与动态规划综合作业"
              />
            </div>

            <div class="fg">
              <label>发布状态</label>
              <select
                :value="isPublished ? 'true' : 'false'"
                @change="isPublished = ($event.target as HTMLSelectElement).value === 'true'"
              >
                <option value="true">立即发布到所选班级</option>
                <option value="false">暂存为草稿（学生端不可见）</option>
              </select>
            </div>
          </div>

          <div class="grid-2" style="margin-top: 10px">
            <div class="fg">
              <label class="label-flex">
                <span>提交截止时间</span>
                <label class="inline-chk">
                  <input v-model="noDeadline" type="checkbox" />
                  <span>不设截止时间</span>
                </label>
              </label>
              <input v-model="deadlineLocal" type="datetime-local" :disabled="noDeadline" />
            </div>

            <div class="fg">
              <label>套题说明（选填）</label>
              <input
                v-model="descriptionMd"
                type="text"
                maxlength="500"
                placeholder="例如：每道题均须通过 AI 初审门槛后方可提交整组作业"
              />
            </div>
          </div>
        </section>

        <!-- 2. 多选发布班级 -->
        <section class="sec-card">
          <div class="sec-title">
            2. 选择发布班级（支持多选，仅勾选班级学生可见）
          </div>
          <div v-if="allClasses.length === 0" class="empty-hint">
            尚未创建班级，请先前往「班级管理」创建教学班级。
          </div>
          <div v-else class="class-pick-grid">
            <label
              v-for="cls in allClasses"
              :key="cls.id"
              class="cls-chip"
              :class="{ active: selectedClassIds.includes(cls.id) }"
            >
              <input
                type="checkbox"
                :checked="selectedClassIds.includes(cls.id)"
                @change="toggleClass(cls.id)"
              />
              <div class="cls-chip-info">
                <strong>{{ cls.name }}</strong>
                <span class="ec-mono">{{ cls.class_code }} · {{ cls.student_count }} 人</span>
              </div>
            </label>
          </div>
        </section>

        <!-- 3. 左右双栏：左选私有题库、右调已选题目与权重 -->
        <section class="sec-card">
          <div class="sec-head-row">
            <div class="sec-title" style="margin-bottom: 0">
              3. 套题题目与百分比权重（快照复制 · 总和须为 100%）
            </div>
            <div class="weight-tools">
              <span
                class="ec-badge"
                :class="isWeightValid ? 'b-green' : 'b-red'"
              >
                当前合计：{{ totalWeight }}%
              </span>
              <button
                type="button"
                class="ec-btn ec-btn-sm"
                :disabled="selectedItems.length === 0"
                @click="distributeWeightsEvenly"
              >
                一键均分权重
              </button>
            </div>
          </div>

          <div v-if="hasStudentSubmissions" class="lock-banner">
            该套题已有学生提交记录：仅允许调整现有题目的权重、排序、截止时间与发布班级，不可增删题目。
          </div>

          <div class="compose-split" :class="{ 'single-col': hasStudentSubmissions }">
            <!-- 左栏：私有题库选择器 -->
            <div v-if="!hasStudentSubmissions" class="compose-col">
              <div class="col-sub-head">
                <strong>我的私有题库（已完成）</strong>
              </div>
              <div class="ec-search-wrap" style="width: 100%">
                <AppIcon name="search" :size="13" class="ec-search-ico" />
                <input
                  v-model="bankSearch"
                  class="ec-search-inp"
                  style="width: 100%"
                  type="text"
                  placeholder="筛选题库题目..."
                />
              </div>

              <div v-if="filteredBankProblems.length === 0" class="empty-hint small">
                {{
                  readyBankProblems.length === 0
                    ? "私有题库中暂无「已完成」题目，请先前往「私有题库」完成编辑"
                    : "没有更多可拉取的题库题目"
                }}
              </div>

              <div v-else class="bp-list">
                <div v-for="prob in filteredBankProblems" :key="prob.id" class="bp-item">
                  <div class="bp-info">
                    <strong class="bp-title" :title="prob.title">{{ prob.title }}</strong>
                    <span class="sel-meta">
                      {{ formatLanguageLabel(prob.language) }} · 公开 {{ prob.public_case_count }}/隐藏 {{ prob.hidden_case_count }}
                    </span>
                  </div>
                  <button
                    type="button"
                    class="ec-btn ec-btn-primary ec-btn-sm"
                    @click="addProblemFromBank(prob)"
                  >
                    + 加入
                  </button>
                </div>
              </div>
            </div>

            <!-- 右栏：已选题目与权重配置 -->
            <div class="compose-col">
              <div class="col-sub-head">
                <strong>已选题目与权重（{{ selectedItems.length }} 题）</strong>
              </div>

              <div v-if="selectedItems.length === 0" class="empty-hint">
                尚未添加题目，请从左侧私有题库点击「+ 加入」
              </div>

              <div v-else class="selected-list">
                <div
                  v-for="(it, idx) in selectedItems"
                  :key="it.set_item_id || it.source_problem_id || idx"
                  class="sel-row"
                >
                  <span class="sel-idx">{{ idx + 1 }}</span>
                  <div class="sel-info">
                    <strong class="sel-title" :title="it.title">{{ it.title }}</strong>
                    <span class="sel-meta">
                      {{ formatLanguageLabel(it.language) }} · ≥{{ it.ai_pass_threshold }}分
                    </span>
                  </div>
                  <div class="sel-weight">
                    <input
                      v-model.number="it.weight_percent"
                      type="number"
                      min="0.01"
                      max="100"
                      step="1"
                      class="weight-inp ec-mono"
                    />
                    <span class="pct-unit">%</span>
                  </div>
                  <div class="sel-ops">
                    <button
                      type="button"
                      class="ec-btn ec-btn-ghost ec-btn-sm op-mini"
                      :disabled="idx === 0"
                      title="上移"
                      @click="moveItem(idx, -1)"
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      class="ec-btn ec-btn-ghost ec-btn-sm op-mini"
                      :disabled="idx === selectedItems.length - 1"
                      title="下移"
                      @click="moveItem(idx, 1)"
                    >
                      ↓
                    </button>
                    <button
                      type="button"
                      class="ec-btn ec-btn-ghost ec-btn-sm op-mini danger-text"
                      :disabled="hasStudentSubmissions"
                      title="移除"
                      @click="removeSelectedItem(idx)"
                    >
                      ×
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>

      <div class="compose-footer">
        <span class="foot-hint">
          已选 {{ selectedItems.length }} 题 · 发布至 {{ selectedClassIds.length }} 个班级 · 权重合计
          <strong :class="isWeightValid ? 'ok-txt' : 'err-txt'">{{ totalWeight }}%</strong>
        </span>
        <div class="foot-btns">
          <button type="button" class="ec-btn" @click="visible = false">取消</button>
          <button
            type="button"
            class="ec-btn ec-btn-primary"
            :disabled="saving || !isWeightValid"
            @click="handleSave"
          >
            {{ saving ? "正在保存..." : isEditMode ? "保存套题修改" : "确认组卷并保存" }}
          </button>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
.compose-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  width: 100%;
  min-width: 0;
  overflow: hidden;
  box-sizing: border-box;
}

.compose-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 4px 2px 14px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  box-sizing: border-box;
}

.sec-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  background: var(--surface);
  min-width: 0;
  box-sizing: border-box;
}

.sec-title {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text);
  margin-bottom: 12px;
}

.sec-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}

.weight-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.grid-2 {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
}

.fg {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.fg label {
  font-size: 12.4px;
  font-weight: 600;
  color: var(--text-2);
}

.label-flex {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
}

.inline-chk {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-weight: 500;
  cursor: pointer;
}

.fg input,
.fg select {
  width: 100%;
  max-width: 100%;
  min-width: 0;
  box-sizing: border-box;
  height: 34px;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0 10px;
  font-size: 13px;
  color: var(--text);
  background: var(--surface);
}

.fg input[type="checkbox"] {
  width: auto;
  height: auto;
  padding: 0;
}

.req {
  color: #dc2626;
}

.class-pick-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 8px;
}

.cls-chip {
  display: flex;
  align-items: center;
  gap: 9px;
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 9px 11px;
  cursor: pointer;
  background: var(--surface);
  transition: all 0.14s ease;
}

.cls-chip.active {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.cls-chip-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12.6px;
  min-width: 0;
}

.cls-chip-info span {
  font-size: 11.4px;
  color: var(--muted);
}

.lock-banner {
  padding: 9px 12px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  color: #92400e;
  font-size: 12.4px;
  margin-bottom: 10px;
}

.compose-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
  gap: 12px;
  align-items: start;
}

.compose-split.single-col {
  grid-template-columns: 1fr;
}

.compose-col {
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--subtle-2);
  padding: 11px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.col-sub-head {
  font-size: 12.6px;
  color: var(--text);
}

.selected-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 290px;
  overflow-y: auto;
}

.sel-row {
  display: flex;
  align-items: center;
  gap: 7px;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 7px 8px;
  background: var(--surface);
  min-width: 0;
}

.sel-title,
.bp-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.op-mini {
  padding: 0 6px;
}

.bp-list {
  max-height: 250px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.bp-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--surface);
  min-width: 0;
}

.bp-item .ec-btn {
  flex-shrink: 0;
  white-space: nowrap;
}

.bp-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12.4px;
  min-width: 0;
  flex: 1;
}

.sel-idx {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 700;
  font-size: 12px;
  display: grid;
  place-items: center;
  flex-shrink: 0;
}

.sel-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
}

.sel-meta {
  font-size: 11.8px;
  color: var(--muted);
}

.sel-weight {
  display: flex;
  align-items: center;
  gap: 4px;
}

.weight-inp {
  width: 72px;
  height: 30px;
  border: 1px solid var(--border-strong);
  border-radius: 6px;
  padding: 0 7px;
  text-align: right;
  font-size: 13px;
  background: var(--surface);
}

.pct-unit {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
}

.sel-ops {
  display: flex;
  gap: 4px;
}

.bank-picker {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px dashed var(--border);
}

.bp-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
  font-size: 12.6px;
}

.bp-list {
  max-height: 220px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.bp-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border: 1px solid var(--border-subtle);
  border-radius: 8px;
  padding: 8px 10px;
  background: var(--surface);
  min-width: 0;
}

.bp-item .ec-btn {
  flex-shrink: 0;
  white-space: nowrap;
}

.bp-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12.8px;
  min-width: 0;
  flex: 1;
}

.empty-hint {
  padding: 18px 12px;
  text-align: center;
  color: var(--muted);
  font-size: 12.6px;
}

.empty-hint.small {
  padding: 12px;
}

.compose-footer {
  padding: 12px 2px 0;
  border-top: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  flex-shrink: 0;
}

@media (max-width: 760px) {
  .grid-2,
  .compose-split {
    grid-template-columns: 1fr;
  }
}

.foot-hint {
  font-size: 12.6px;
  color: var(--text-2);
}

.ok-txt {
  color: #16a34a;
}

.err-txt {
  color: #dc2626;
}

.foot-btns {
  display: flex;
  gap: 8px;
}

.danger-text {
  color: #dc2626;
}
</style>
