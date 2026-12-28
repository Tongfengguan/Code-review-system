<script setup lang="ts">
import { ElMessage } from "element-plus";
import type { AssignmentPolicyLevel } from "@/types/api";
import AppIcon from "@/components/AppIcon.vue";

export interface EditableRubricRow {
  uid: number;
  item_id: string;
  title: string;
  max_score: number;
  criteria: string;
}

const props = defineProps<{
  maxScore: number;
  aiPassThreshold: number;
  policyLevel: AssignmentPolicyLevel;
  rubricRows: EditableRubricRow[];
  rubricWeightSum: number;
  isRubricSumMatched: boolean;
  nextUid: () => number;
}>();

const emit = defineEmits<{
  (e: "update:maxScore", val: number): void;
  (e: "update:aiPassThreshold", val: number): void;
  (e: "update:policyLevel", val: AssignmentPolicyLevel): void;
  (e: "update:rubricRows", val: EditableRubricRow[]): void;
}>();

function addRubricRow(): void {
  let idx = props.rubricRows.length + 1;
  const existingIds = new Set(props.rubricRows.map((r) => r.item_id.trim()));
  while (existingIds.has(`dim_${idx}`)) {
    idx += 1;
  }
  const remaining = Math.max(5, Math.round(props.maxScore - props.rubricWeightSum));
  emit("update:rubricRows", [
    ...props.rubricRows,
    {
      uid: props.nextUid(),
      item_id: `dim_${idx}`,
      title: `评分维度 ${idx}`,
      max_score: remaining > 0 ? remaining : 10,
      criteria: "请填写该维度的具体得分与扣分判据",
    },
  ]);
}

function removeRubricRow(uid: number): void {
  if (props.rubricRows.length <= 1) {
    ElMessage.warning("至少需要保留 1 项 Rubric 评分维度");
    return;
  }
  emit(
    "update:rubricRows",
    props.rubricRows.filter((r) => r.uid !== uid)
  );
}
</script>

<template>
  <div class="step-pane">
    <div class="grid3">
      <div class="fg">
        <label for="step3-max-score"><span>作业满分 (max_score)</span></label>
        <input
          id="step3-max-score"
          name="rubric_max_score"
          autocomplete="off"
          :value="maxScore"
          type="number"
          min="1"
          max="100"
          @input="emit('update:maxScore', Number(($event.target as HTMLInputElement).value))"
        />
      </div>

      <div class="fg">
        <label for="step3-ai-pass-threshold"><span>AI 初审门槛分</span></label>
        <input
          id="step3-ai-pass-threshold"
          name="rubric_ai_pass_threshold"
          autocomplete="off"
          :value="aiPassThreshold"
          type="number"
          min="0"
          :max="maxScore"
          @input="emit('update:aiPassThreshold', Number(($event.target as HTMLInputElement).value))"
        />
      </div>

      <div class="fg">
        <label for="step3-policy-level"><span>防泄题启发策略</span></label>
        <select
          id="step3-policy-level"
          name="rubric_policy_level"
          :value="policyLevel"
          @change="
            emit(
              'update:policyLevel',
              ($event.target as HTMLSelectElement).value as AssignmentPolicyLevel
            )
          "
        >
          <option value="strict_socratic">严格苏格拉底启发 (strict_socratic)</option>
          <option value="guided_hint">适度引导微修提示 (guided_hint)</option>
        </select>
      </div>
    </div>

    <div class="fg">
      <label>
        <span>Rubric 结构化评分维度配置 <span class="req">*</span></span>
        <span class="ec-badge" :class="isRubricSumMatched ? 'b-green' : 'b-red'">
          权重合计 {{ rubricWeightSum }} / {{ maxScore }} 分
        </span>
      </label>

      <div class="rubric-editor-list">
        <div v-for="(rb, idx) in rubricRows" :key="rb.uid" class="rubric-edit-card">
          <div class="rec-row1">
            <input
              v-model="rb.item_id"
              class="mini-inp ec-mono"
              type="text"
              placeholder="维度 ID (如 boundary)"
            />
            <input
              v-model="rb.title"
              class="mini-inp title-inp"
              type="text"
              :placeholder="`维度 #${idx + 1} 名称`"
            />
            <div class="weight-box">
              <input
                v-model.number="rb.max_score"
                class="weight-inp"
                type="number"
                min="1"
                :max="maxScore"
              />
              <span>分</span>
            </div>
            <button
              type="button"
              class="ec-btn ec-btn-ghost ec-btn-sm"
              title="移除该评分维度"
              @click="removeRubricRow(rb.uid)"
            >
              <AppIcon name="x" :size="13" />
            </button>
          </div>

          <input
            v-model="rb.criteria"
            class="criteria-inp"
            type="text"
            placeholder="填写该评分维度的给分/扣分客观判据（注入 AI 初审 Rubric 锚点）..."
          />
        </div>
      </div>

      <button
        type="button"
        class="ec-btn ec-btn-sm"
        style="width: fit-content"
        @click="addRubricRow"
      >
        + 添加 Rubric 评分维度
      </button>
    </div>
  </div>
</template>

<style scoped>
.rubric-editor-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rubric-edit-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 11px 13px;
  background: #fafbfd;
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.rec-row1 {
  display: grid;
  grid-template-columns: 128px 1fr auto auto;
  gap: 8px;
  align-items: center;
}

.title-inp {
  width: 100% !important;
}

.weight-box {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
  color: var(--text-2);
}

.weight-inp {
  width: 68px;
  height: 29px;
  text-align: center;
  font-weight: 700;
}

.criteria-inp {
  height: 32px;
  font-size: 12.5px !important;
}
</style>
