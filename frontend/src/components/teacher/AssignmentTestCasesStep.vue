<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import type { AssignmentLanguage } from "@/types/api";
import {
  downloadTeacherTestcasesTemplateZipApi,
  parseTeacherTestcasesZipApi,
} from "@/api/endpoints";
import { downloadBlobFile, getApiErrorMessage } from "@/utils/browser";
import { serializeCaseValueForLanguage } from "@/utils/evidence";
import AppIcon from "@/components/AppIcon.vue";

export interface EditableCaseRow {
  uid: number;
  case_id: string;
  name: string;
  is_public: boolean;
  raw_input: string;
  raw_expected: string;
  description: string;
}

const props = defineProps<{
  language: AssignmentLanguage;
  entryFnName: string;
  entryRequiredArgs: number;
  entryTotalArgs: number;
  starterCode: string;
  referenceSolution: string;
  caseRows: EditableCaseRow[];
  nextUid: () => number;
}>();

const emit = defineEmits<{
  (e: "update:entryFnName", val: string): void;
  (e: "update:entryRequiredArgs", val: number): void;
  (e: "update:entryTotalArgs", val: number): void;
  (e: "update:starterCode", val: string): void;
  (e: "update:referenceSolution", val: string): void;
  (e: "update:caseRows", val: EditableCaseRow[]): void;
  (e: "error", msg: string): void;
}>();

const zipInputRef = ref<HTMLInputElement | null>(null);
const importingZip = ref<boolean>(false);
const downloadingTemplate = ref<boolean>(false);
const replaceExistingHiddenOnImport = ref<boolean>(false);
const zipImportWarnings = ref<string[]>([]);

const publicCaseCount = computed<number>(
  () => props.caseRows.filter((c) => c.is_public).length
);
const hiddenCaseCount = computed<number>(
  () => props.caseRows.filter((c) => !c.is_public).length
);

function resetZipState(): void {
  zipImportWarnings.value = [];
  replaceExistingHiddenOnImport.value = false;
}

defineExpose({ resetZipState });

function addTestCase(isPublic: boolean): void {
  const prefix = isPublic ? "pub" : "hid";
  let idx = props.caseRows.filter((c) => c.is_public === isPublic).length + 1;
  const existingIds = new Set(props.caseRows.map((c) => c.case_id.trim()));
  while (existingIds.has(`${prefix}_${idx}`)) {
    idx += 1;
  }

  const isCLike = props.language === "c" || props.language === "cpp";
  emit("update:caseRows", [
    ...props.caseRows,
    {
      uid: props.nextUid(),
      case_id: `${prefix}_${idx}`,
      name: `${isPublic ? "公开示例" : "隐藏测试"} ${idx}`,
      is_public: isPublic,
      raw_input: isCLike ? "1 2\n" : "[[1, 2]]",
      raw_expected: "3",
      description: "",
    },
  ]);
}

function removeTestCase(uid: number): void {
  if (props.caseRows.length <= 1) {
    ElMessage.warning("至少需要保留 1 条测试用例");
    return;
  }
  emit(
    "update:caseRows",
    props.caseRows.filter((c) => c.uid !== uid)
  );
}

function triggerZipPicker(): void {
  if (importingZip.value) return;
  zipInputRef.value?.click();
}

async function handleDownloadTemplateZip(): Promise<void> {
  if (downloadingTemplate.value) return;
  downloadingTemplate.value = true;
  try {
    const blob = await downloadTeacherTestcasesTemplateZipApi(props.language);
    const filename =
      props.language === "python" ? "样例模板_python.zip" : "样例模板.zip";
    downloadBlobFile(blob, filename);
    ElMessage.success(`已下载测试样例模板（${filename}，含 1.in/1.out ~ 6.in/6.out）`);
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "下载测试样例模板失败，请稍后重试"));
  } finally {
    downloadingTemplate.value = false;
  }
}

async function handleZipFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;

  if (!file.name.toLowerCase().endsWith(".zip")) {
    ElMessage.warning("请选择 .zip 格式的测试样例压缩包");
    return;
  }

  importingZip.value = true;
  zipImportWarnings.value = [];
  emit("error", "");

  try {
    const baseRows = replaceExistingHiddenOnImport.value
      ? props.caseRows.filter((c) => c.is_public)
      : props.caseRows;
    const existingIds = baseRows.map((c) => c.case_id.trim()).filter(Boolean);

    const resp = await parseTeacherTestcasesZipApi(file, props.language, existingIds);
    const importedRows: EditableCaseRow[] = resp.parsed_cases.map((tc) => ({
      uid: props.nextUid(),
      case_id: tc.case_id,
      name: tc.name ?? "",
      is_public: false,
      raw_input: serializeCaseValueForLanguage(tc.input, props.language),
      raw_expected: serializeCaseValueForLanguage(tc.expected, props.language),
      description: tc.description ?? "",
    }));

    emit("update:caseRows", [...baseRows, ...importedRows]);
    zipImportWarnings.value = resp.warnings;

    const modeHint = replaceExistingHiddenOnImport.value
      ? "已替换原隐藏样例（公开样例保持不变）"
      : "已追加至隐藏样例列表（公开样例保持不变）";
    ElMessage.success(`成功导入 ${importedRows.length} 组隐藏样例，${modeHint}`);
  } catch (err: unknown) {
    const msg = getApiErrorMessage(err, "解析测试样例压缩包失败，请检查文件格式");
    emit("error", msg);
    ElMessage.error(msg);
  } finally {
    importingZip.value = false;
  }
}
</script>

<template>
  <div class="step-pane">
    <template v-if="language === 'python'">
      <div class="mode-banner py-banner">
        <strong>Python 3 函数评测模式：</strong>沙箱将按下方
        <code>entry_signature</code> 导入并调用学生的入口函数。测试用例
        <code>input</code> 请填写位置参数列表（如
        <code>[[1, 3, 5], 3]</code> 代表传入 2 个参数）或单参数值。
      </div>

      <div class="grid3">
        <div class="fg">
          <label for="step2-entry-fn-name"><span>入口函数名 <span class="req">*</span></span></label>
          <input
            id="step2-entry-fn-name"
            name="entry_fn_name"
            autocomplete="off"
            :value="entryFnName"
            class="ec-mono"
            type="text"
            placeholder="如 locate_valid_slot"
            @input="emit('update:entryFnName', ($event.target as HTMLInputElement).value)"
          />
        </div>
        <div class="fg">
          <label for="step2-entry-required-args"><span>必填参数数 (required_args)</span></label>
          <input
            id="step2-entry-required-args"
            name="entry_required_args"
            autocomplete="off"
            :value="entryRequiredArgs"
            type="number"
            min="0"
            max="16"
            @input="emit('update:entryRequiredArgs', Number(($event.target as HTMLInputElement).value))"
          />
        </div>
        <div class="fg">
          <label for="step2-entry-total-args"><span>总参数上限 (total_args)</span></label>
          <input
            id="step2-entry-total-args"
            name="entry_total_args"
            autocomplete="off"
            :value="entryTotalArgs"
            type="number"
            min="0"
            max="16"
            @input="emit('update:entryTotalArgs', Number(($event.target as HTMLInputElement).value))"
          />
        </div>
      </div>
    </template>

    <div v-else class="mode-banner clike-banner">
      <strong>{{ language === "c" ? "C 11" : "C++ 17" }} 标准输入输出模式：</strong>
      已自动隐藏入口函数签名，沙箱将编译单文件并执行
      <code>int main()</code>，通过 <code>stdin</code> 喂入测试文本并在宿主机比对
      <code>stdout</code> 输出。
    </div>

    <div class="fg">
      <label><span>学生端初始代码模板 (starter_code) <span class="req">*</span></span></label>
      <textarea
        :value="starterCode"
        class="code-textarea"
        rows="6"
        placeholder="学生首次打开工作台时的默认起始代码..."
        @input="emit('update:starterCode', ($event.target as HTMLTextAreaElement).value)"
      ></textarea>
    </div>

    <div class="fg">
      <label>
        <span>教师标准参考答案 (std，可选)</span>
        <span class="field-hint">学生通过本题（教师终审正确）或题目截止后自动开放查阅</span>
      </label>
      <textarea
        :value="referenceSolution"
        class="code-textarea"
        rows="6"
        placeholder="可选：填写本题的标准参考代码 (std)，截止时间过后学生可在工作台查阅..."
        @input="emit('update:referenceSolution', ($event.target as HTMLTextAreaElement).value)"
      ></textarea>
    </div>

    <div class="fg">
      <label>
        <span>
          测试用例配置 <span class="req">*</span>
          <span class="case-stat-inline">
            （公开 {{ publicCaseCount }} 组 · 隐藏 {{ hiddenCaseCount }} 组）
          </span>
        </span>
        <span class="field-hint">至少保留 1 组公开用例且 case_id 唯一</span>
      </label>

      <div class="cases-editor-list">
        <div
          v-for="(tc, idx) in caseRows"
          :key="tc.uid"
          class="case-edit-card"
          :class="{ hidden: !tc.is_public }"
        >
          <div class="cec-top">
            <div class="cec-left">
              <span class="ec-badge" :class="tc.is_public ? 'b-gray' : 'b-blue'">
                <AppIcon v-if="!tc.is_public" name="lock" :size="12" />
                {{ tc.is_public ? "公开示例" : "隐藏测试点" }} #{{ idx + 1 }}
              </span>
              <input v-model="tc.case_id" class="mini-inp ec-mono" type="text" placeholder="唯一 case_id" />
              <input v-model="tc.name" class="mini-inp name-inp" type="text" placeholder="用例名称（可选）" />
            </div>

            <div class="cec-right">
              <label class="pub-toggle">
                <input v-model="tc.is_public" type="checkbox" />
                <span>对学生公开</span>
              </label>
              <button
                type="button"
                class="ec-btn ec-btn-ghost ec-btn-sm"
                @click="removeTestCase(tc.uid)"
              >
                删除
              </button>
            </div>
          </div>

          <div class="grid2">
            <div class="mini-fg">
              <span>{{
                language === "python" ? "输入参数 (JSON 值)" : "标准输入 (stdin 多行文本)"
              }}</span>
              <textarea
                v-model="tc.raw_input"
                class="io-textarea"
                rows="2"
                :placeholder="
                  language === 'python'
                    ? '如 [[1,3,5,8], [[2,4]], 3]'
                    : '支持多行标准输入文本'
                "
              ></textarea>
            </div>
            <div class="mini-fg">
              <span>{{
                language === "python" ? "期望返回值 (JSON 值)" : "期望输出 (stdout 文本)"
              }}</span>
              <textarea
                v-model="tc.raw_expected"
                class="io-textarea"
                rows="2"
                :placeholder="language === 'python' ? '如 5 或 [1, 2]' : '如 YES'"
              ></textarea>
            </div>
          </div>
        </div>
      </div>

      <div class="add-row-btns">
        <button type="button" class="ec-btn ec-btn-sm" @click="addTestCase(true)">
          + 添加公开示例用例
        </button>
        <button type="button" class="ec-btn ec-btn-sm" @click="addTestCase(false)">
          + 添加隐藏测试用例
        </button>
        <button
          type="button"
          class="ec-btn ec-btn-primary ec-btn-sm"
          :disabled="importingZip"
          @click="triggerZipPicker"
        >
          {{ importingZip ? "正在解析 .zip..." : "一键导入 .zip 隐藏样例" }}
        </button>
        <button
          type="button"
          class="ec-btn ec-btn-ghost ec-btn-sm"
          :disabled="downloadingTemplate"
          title="下载标准 .zip 测试样例模板（1.in/1.out ~ 6.in/6.out）"
          @click="handleDownloadTemplateZip"
        >
          <AppIcon name="download" :size="13" />
          {{ downloadingTemplate ? "正在下载..." : "下载样例模板" }}
        </button>
        <input
          ref="zipInputRef"
          type="file"
          accept=".zip,application/zip"
          class="hidden-file-input"
          @change="handleZipFileChange"
        />
      </div>

      <div class="zip-import-bar">
        <label class="pub-toggle">
          <input v-model="replaceExistingHiddenOnImport" type="checkbox" />
          <span>导入时替换已有隐藏样例（公开样例始终保持不变）</span>
        </label>
        <span class="field-hint">
          支持包内形如 <code>1.in</code> / <code>1.out</code>（或 <code>.ans</code>）成对文件，导入后全设为隐藏样例
        </span>
      </div>

      <div v-if="zipImportWarnings.length > 0" class="zip-warn-box">
        <div class="zip-warn-title">导入提示（{{ zipImportWarnings.length }}）：</div>
        <ul>
          <li v-for="(w, wIdx) in zipImportWarnings" :key="wIdx">{{ w }}</li>
        </ul>
      </div>
    </div>
  </div>
</template>

<style scoped>
.case-stat-inline {
  font-weight: 500;
  font-size: 12px;
  color: var(--text-2);
}

.mode-banner {
  padding: 11px 13px;
  border-radius: 10px;
  font-size: 12.5px;
  line-height: 1.6;
}

.py-banner {
  background: linear-gradient(180deg, var(--subtle-2) 0%, var(--primary-soft) 100%);
  border: 1px solid var(--primary-border);
  color: var(--primary-hover);
}

.clike-banner {
  background: #fafbfd;
  border: 1px solid var(--border);
  color: var(--text-2);
}

.code-textarea {
  font-family: var(--mono);
  font-size: 12.6px !important;
  line-height: 1.58;
  background: var(--ed-bg) !important;
  color: var(--ed-text) !important;
  border-color: var(--ed-border) !important;
}

.cases-editor-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.case-edit-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 11px 13px;
  background: #fafbfd;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.case-edit-card.hidden {
  background: var(--primary-soft);
  border-color: var(--primary-border);
}

.cec-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.cec-left,
.cec-right {
  display: flex;
  align-items: center;
  gap: 6px;
}

.name-inp {
  width: 138px !important;
}

.mini-fg {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 11.8px;
  color: var(--muted);
}

.add-row-btns {
  display: flex;
  gap: 8px;
  margin-top: 2px;
  flex-wrap: wrap;
}

.hidden-file-input {
  display: none;
}

.zip-import-bar {
  margin-top: 8px;
  padding: 9px 12px;
  border-radius: 8px;
  border: 1px dashed var(--border-strong);
  background: #fafbfd;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.zip-warn-box {
  margin-top: 8px;
  padding: 9px 12px;
  border-radius: 8px;
  background: var(--amber-soft);
  border: 1px solid var(--amber-border);
  color: var(--amber-text);
  font-size: 12px;
}

.zip-warn-title {
  font-weight: 700;
  margin-bottom: 4px;
}

.zip-warn-box ul {
  margin: 0;
  padding-left: 16px;
}
</style>
