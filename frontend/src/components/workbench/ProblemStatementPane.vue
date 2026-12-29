<script setup lang="ts">
import { computed } from "vue";
import type { StudentAssignmentDetailResponse } from "@/types/api";
import AppIcon from "@/components/AppIcon.vue";
import CodePreviewBox from "@/components/common/CodePreviewBox.vue";
import {
  formatJsonValue,
  formatLanguageLabel,
  formatShortDateTime,
  getDeadlineCountdown,
  isEntrySignatureSpec,
} from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";

const props = defineProps<{
  assignment: StudentAssignmentDetailResponse | null;
  isLockedCorrect: boolean;
  activeTab: "problem" | "std";
}>();

const emit = defineEmits<{
  (e: "update:activeTab", val: "problem" | "std"): void;
}>();

const isStdLocked = computed<boolean>(() => {
  const a = props.assignment;
  if (!a) return true;
  return !a.is_deadline_passed && !props.isLockedCorrect;
});

const safeProblemHtml = computed<string>(() =>
  props.assignment ? renderSafeMarkdown(props.assignment.description_md) : ""
);

const descriptionAlreadyHasHeading = computed<boolean>(() => {
  const md = (props.assignment?.description_md ?? "").trim();
  return /^#{1,3}\s*题目描述/.test(md);
});
</script>

<template>
  <section class="pane-problem">
    <template v-if="assignment">
      <div class="prob-pane-head">
        <h2>{{ assignment.title }}</h2>
        <div class="prob-tags">
          <span class="ec-badge b-blue ec-mono">
            {{ formatLanguageLabel(assignment.language) }}
          </span>
          <span v-if="assignment.is_public_training" class="ec-badge b-green">
            日常训练 · 仅判 AC / WA（免教师核验）
          </span>
          <span v-else class="ec-badge b-gray">
            AI 初审门槛 ≥ {{ assignment.ai_pass_threshold }} / {{ assignment.max_score }} 分
          </span>
          <span class="ec-badge b-gray">
            已通过 {{ assignment.passed_count }} / {{ assignment.participant_count }} 人
          </span>
          <span
            v-if="assignment.deadline"
            class="dl-inline"
            :class="{ urgent: getDeadlineCountdown(assignment.deadline).urgent }"
          >
            截止 {{ formatShortDateTime(assignment.deadline) }}（{{
              getDeadlineCountdown(assignment.deadline).text
            }}）
          </span>
          <span v-else class="dl-inline">不限时间 · 公开日常训练</span>
        </div>

        <div class="left-pane-tabs">
          <button
            type="button"
            class="lp-tab"
            :class="{ active: activeTab === 'problem' }"
            @click="emit('update:activeTab', 'problem')"
          >
            题目描述
          </button>
          <button
            type="button"
            class="lp-tab"
            :class="{ active: activeTab === 'std' }"
            @click="emit('update:activeTab', 'std')"
          >
            <AppIcon v-if="isStdLocked" name="lock" :size="12" />
            参考答案 (std)
          </button>
        </div>
      </div>

      <template v-if="activeTab === 'std'">
        <div v-if="isStdLocked" class="std-state-card">
          <AppIcon name="lock" :size="20" />
          <strong>参考答案 (std) 暂未开放</strong>
          <p v-if="assignment.deadline">
            通过本题（教师终审正确）或作业截止（{{ formatShortDateTime(assignment.deadline) }}）后将自动解锁教师参考答案。
          </p>
          <p v-else>
            本题为公开日常训练题，通过全部样例（AC）后将自动解锁教师参考答案。
          </p>
        </div>
        <div v-else-if="!assignment.reference_solution" class="std-state-card">
          <strong>教师暂未提供参考答案</strong>
          <p>
            本题已满足解锁条件，但教师尚未上传标准参考解 (std)，你可以前往「题解区」查看同学分享。
          </p>
        </div>
        <div v-else class="std-code-holder">
          <CodePreviewBox
            :header-text="`教师标准参考解 (std · ${formatLanguageLabel(assignment.language)})`"
            :code="assignment.reference_solution"
            copy-success-msg="参考答案 (std) 已复制到剪贴板"
          />
        </div>
      </template>

      <template v-else>
        <div class="mode-spec-card">
          <template
            v-if="
              assignment.language === 'python' &&
              isEntrySignatureSpec(assignment.entry_signature)
            "
          >
            <div class="ms-title">
              <AppIcon name="python" :size="15" />
              Python 3 函数级评测规格
            </div>
            <div class="ms-body">
              请保持入口函数签名
              <code>def {{ assignment.entry_signature.name }}(...)</code>（<template
                v-if="
                  assignment.entry_signature.required_args ===
                  assignment.entry_signature.total_args
                "
              >共 <strong>{{ assignment.entry_signature.required_args }}</strong> 个参数</template
              ><template v-else
                >必填参数
                <strong>{{ assignment.entry_signature.required_args }}</strong> 个，最多
                <strong>{{ assignment.entry_signature.total_args }}</strong> 个参数</template
              >），通过 <code>return</code> 返回计算结果，无需自行调用 <code>input()</code>。
            </div>
          </template>
          <template v-else>
            <div class="ms-title">
              <AppIcon name="settings" :size="14" />
              {{ formatLanguageLabel(assignment.language) }} 标准输入输出评测规格
            </div>
            <div class="ms-body">
              单文件可执行模式：请实现标准入口函数
              <code>int main()</code>，从标准输入（<code>stdin</code>）读取测试数据并向标准输出（<code>stdout</code>）打印结果，正常退出返回
              <code>0</code>。
            </div>
          </template>
        </div>

        <div v-if="!descriptionAlreadyHasHeading" class="sec-heading">题目描述</div>
        <div class="ec-markdown-prose" v-html="safeProblemHtml"></div>

        <div class="sec-heading">
          <span>公开示例用例（{{ assignment.public_test_cases.length }} 组）</span>
          <span v-if="assignment.hidden_case_count > 0" class="sec-sub-note">
            另含 {{ assignment.hidden_case_count }} 组隐藏边界测试
          </span>
        </div>

        <div
          v-for="(tc, idx) in assignment.public_test_cases"
          :key="tc.case_id"
          class="example-card"
        >
          <div class="example-top">
            <span>{{ tc.name || `公开示例 #${idx + 1}` }}</span>
            <span class="ec-mono muted-id">{{ tc.case_id }}</span>
          </div>
          <div class="example-io">
            <div><span class="io-k">输入：</span>{{ formatJsonValue(tc.input) }}</div>
            <div>
              <span class="io-k">期望输出：</span>
              <strong>{{ formatJsonValue(tc.expected) }}</strong>
            </div>
            <div v-if="tc.description" class="example-desc">
              <span class="io-k">说明：</span>{{ tc.description }}
            </div>
          </div>
        </div>

        <template v-if="!assignment.is_public_training && assignment.rubric_config.length > 0">
          <div class="sec-heading">Rubric 评分维度（满分 {{ assignment.max_score }} 分）</div>
          <div class="rubric-spec-list">
            <div
              v-for="rub in assignment.rubric_config"
              :key="rub.item_id"
              class="rubric-spec-item"
            >
              <div class="rs-top">
                <strong>{{ rub.title }}</strong>
                <span class="ec-badge b-gray">{{ rub.max_score }} 分</span>
              </div>
              <div class="rs-desc">{{ rub.criteria }}</div>
            </div>
          </div>
        </template>
      </template>
    </template>
  </section>
</template>

<style scoped>
.pane-problem {
  background: var(--surface);
  border: 1.5px solid var(--border);
  border-radius: 13px;
  padding: 18px 18px 28px;
  overflow-y: auto;
  min-height: 0;
  box-shadow: var(--shadow-sm);
}

.prob-pane-head {
  padding-bottom: 13px;
  border-bottom: 1px solid var(--border-subtle);
  margin-bottom: 14px;
}

.prob-pane-head h2 {
  margin: 0 0 9px;
  font-size: 17.5px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.015em;
  line-height: 1.35;
}

.prob-tags {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.dl-inline {
  font-size: 12px;
  color: var(--muted);
}

.dl-inline.urgent {
  color: var(--amber-text);
  font-weight: 600;
}

.left-pane-tabs {
  margin-top: 12px;
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  border-radius: 9px;
  background: var(--subtle);
  border: 1px solid var(--border-subtle);
}

.lp-tab {
  border: none;
  background: transparent;
  color: var(--text-2);
  border-radius: 7px;
  padding: 5px 11px;
  font-size: 12.4px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: all 0.14s ease;
}

.lp-tab:hover {
  color: var(--text);
}

.lp-tab.active {
  background: var(--surface);
  color: var(--primary);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.std-state-card {
  margin-top: 16px;
  padding: 26px 18px;
  border-radius: 11px;
  border: 1px dashed var(--border-strong);
  background: #fafbfd;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  color: var(--text-2);
  font-size: 13px;
}

.std-state-card p {
  margin: 0;
  color: var(--muted);
  line-height: 1.6;
}

.std-code-holder {
  margin-top: 12px;
}

.mode-spec-card {
  background: linear-gradient(180deg, var(--subtle-2) 0%, var(--primary-soft) 100%);
  border: 1px solid var(--primary-border);
  border-left: 3px solid var(--primary);
  border-radius: 9px;
  padding: 10px 13px;
  margin-bottom: 14px;
  font-size: 12.6px;
}

.ms-title {
  font-weight: 700;
  color: var(--text);
  margin-bottom: 4px;
}

.ms-body {
  color: var(--text-2);
  line-height: 1.62;
}

.sec-heading {
  font-size: 13px;
  font-weight: 700;
  color: var(--text);
  margin: 18px 0 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.sec-sub-note {
  font-size: 11.6px;
  font-weight: 500;
  color: var(--muted);
}

.example-card {
  background: var(--subtle-2);
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 10px 12px;
  margin-bottom: 9px;
}

.example-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12.4px;
  font-weight: 600;
  margin-bottom: 6px;
  color: var(--text);
}

.muted-id {
  font-size: 11.4px;
  color: var(--muted);
  font-weight: 400;
}

.example-io {
  font-family: var(--mono);
  font-size: 12.2px;
  line-height: 1.65;
  color: #1e293b;
  word-break: break-all;
}

.io-k {
  font-family: var(--sans);
  color: var(--muted);
  font-weight: 500;
}

.example-desc {
  font-family: var(--sans);
  font-size: 12px;
  color: var(--text-2);
  margin-top: 4px;
}

.rubric-spec-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.rubric-spec-item {
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 9px 12px;
  background: var(--subtle-2);
}

.rs-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12.8px;
  margin-bottom: 3px;
}

.rs-desc {
  font-size: 12px;
  color: var(--text-2);
  line-height: 1.55;
}
</style>
