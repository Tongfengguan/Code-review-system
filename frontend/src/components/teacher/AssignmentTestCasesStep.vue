<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  AssignmentLanguage,
  SandboxTestCaseSpec,
  TeacherVerifyCasesResponse,
} from "@/types/api";
import {
  downloadTeacherTestcasesTemplateZipApi,
  parseTeacherTestcasesZipApi,
  verifyTeacherCasesApi,
} from "@/api/endpoints";
import { downloadBlobFile, getApiErrorMessage } from "@/utils/browser";
import { serializeCaseValueForLanguage } from "@/utils/evidence";
import {
  formatJsonValue,
  parseCaseInputForLanguage,
  parsePythonEntrySignature,
} from "@/utils/format";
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
  isBankMode?: boolean;
  nextUid: () => number;
}>();

const emit = defineEmits<{
  (e: "update:entryFnName", val: string): void;
  (e: "update:entryRequiredArgs", val: number): void;
  (e: "update:entryTotalArgs", val: number): void;
  (e: "update:starterCode", val: string): void;
  (e: "update:referenceSolution", val: string): void;
  (e: "update:caseRows", val: EditableCaseRow[]): void;
  (e: "mark-ready"): void;
  (e: "error", msg: string): void;
}>();

const MAX_TEST_CASE_COUNT = 50;

const zipInputRef = ref<HTMLInputElement | null>(null);
const importingZip = ref<boolean>(false);
const downloadingTemplate = ref<boolean>(false);
const replaceExistingHiddenOnImport = ref<boolean>(false);
const zipImportWarnings = ref<string[]>([]);
const verifyingCases = ref<boolean>(false);
const verifyResult = ref<TeacherVerifyCasesResponse | null>(null);
const verifyError = ref<string>("");
const hasOptionalArgs = ref<boolean>(props.entryTotalArgs > props.entryRequiredArgs);

watch(
  () => [props.entryRequiredArgs, props.entryTotalArgs] as const,
  ([req, tot]) => {
    if (tot > req) {
      hasOptionalArgs.value = true;
    }
  }
);

function handleRequiredArgsInput(rawVal: string): void {
  const parsed = Number(rawVal);
  const safeVal = Number.isFinite(parsed) ? Math.max(0, Math.min(16, Math.floor(parsed))) : 0;
  emit("update:entryRequiredArgs", safeVal);
  if (!hasOptionalArgs.value || props.entryTotalArgs < safeVal) {
    emit("update:entryTotalArgs", safeVal);
  }
}

function handleTotalArgsInput(rawVal: string): void {
  const parsed = Number(rawVal);
  const safeVal = Number.isFinite(parsed) ? Math.max(0, Math.min(16, Math.floor(parsed))) : 0;
  emit("update:entryTotalArgs", safeVal);
}

function handleToggleOptionalArgs(checked: boolean): void {
  hasOptionalArgs.value = checked;
  if (!checked) {
    emit("update:entryTotalArgs", props.entryRequiredArgs);
  }
}

function handleDetectSignatureFromStarter(): void {
  const detected = parsePythonEntrySignature(props.starterCode, props.entryFnName);
  if (!detected) {
    ElMessage.warning("未在初始代码模板中检测到顶层 def 函数定义");
    return;
  }
  emit("update:entryFnName", detected.name);
  emit("update:entryRequiredArgs", detected.required_args);
  emit("update:entryTotalArgs", detected.total_args);
  hasOptionalArgs.value = detected.total_args > detected.required_args;
  const argDesc =
    detected.required_args === detected.total_args
      ? `${detected.total_args} 个参数`
      : `必填 ${detected.required_args} 个，最多 ${detected.total_args} 个参数`;
  ElMessage.success(`已从初始代码识别签名：${detected.name}（${argDesc}）`);
}

watch(
  () => [props.language, props.referenceSolution, props.caseRows.length] as const,
  () => {
    verifyError.value = "";
  }
);

async function handleVerifyReferenceSolution(): Promise<void> {
  if (verifyingCases.value) return;
  verifyError.value = "";
  verifyResult.value = null;

  const refCode = props.referenceSolution.trim();
  if (!refCode) {
    verifyError.value = "请先在上方填写教师标准参考答案 (std) 再执行验题";
    ElMessage.warning(verifyError.value);
    return;
  }
  if (props.caseRows.length === 0) {
    verifyError.value = "请至少配置 1 组测试用例后再执行验题";
    ElMessage.warning(verifyError.value);
    return;
  }
  if (props.caseRows.length > MAX_TEST_CASE_COUNT) {
    verifyError.value = `测试用例总数不得超过 ${MAX_TEST_CASE_COUNT} 组，请精简后再验题`;
    ElMessage.warning(verifyError.value);
    return;
  }

  const parsedCases: SandboxTestCaseSpec[] = [];
  const seenIds = new Set<string>();
  for (let i = 0; i < props.caseRows.length; i += 1) {
    const row = props.caseRows[i];
    const cid = row.case_id.trim();
    if (!cid) {
      verifyError.value = `第 ${i + 1} 组用例缺少 case_id`;
      return;
    }
    if (seenIds.has(cid)) {
      verifyError.value = `测试用例存在重复的 case_id：${cid}`;
      return;
    }
    seenIds.add(cid);
    try {
      const inp = parseCaseInputForLanguage(row.raw_input, props.language);
      const exp = parseCaseInputForLanguage(row.raw_expected, props.language);
      parsedCases.push({
        case_id: cid,
        name: row.name.trim() || null,
        is_public: row.is_public,
        input: inp,
        expected: exp,
        description: row.description.trim() || null,
      });
    } catch (err: unknown) {
      verifyError.value = `第 ${i + 1} 组用例 (${cid}) 数据解析失败：${
        err instanceof Error ? err.message : "格式无效"
      }`;
      return;
    }
  }

  verifyingCases.value = true;
  try {
    const res = await verifyTeacherCasesApi({
      language: props.language,
      entry_signature:
        props.language === "python"
          ? {
              name: props.entryFnName.trim(),
              required_args: Math.floor(Number(props.entryRequiredArgs) || 0),
              total_args: Math.floor(Number(props.entryTotalArgs) || 0),
            }
          : {},
      reference_solution: props.referenceSolution,
      test_cases_config: parsedCases,
    });
    verifyResult.value = res;
    if (res.all_passed) {
      ElMessage.success(
        `参考答案 (std) 验证通过！全部 ${res.passed_count}/${res.total_count} 组公开与隐藏用例通过（耗时 ${res.duration_ms} ms）`
      );
    } else {
      ElMessage.warning(
        `验题发现未通过项（${res.passed_count}/${res.total_count} 通过），请查看下方逐条输出核对用例与参考解`
      );
    }
  } catch (err: unknown) {
    verifyError.value = getApiErrorMessage(err, "参考答案验题请求失败，请检查沙箱服务与配置");
    ElMessage.error(verifyError.value);
  } finally {
    verifyingCases.value = false;
  }
}

const publicCaseCount = computed<number>(
  () => props.caseRows.filter((c) => c.is_public).length
);
const hiddenCaseCount = computed<number>(
  () => props.caseRows.filter((c) => !c.is_public).length
);

function resetZipState(): void {
  zipImportWarnings.value = [];
  replaceExistingHiddenOnImport.value = false;
  verifyResult.value = null;
  verifyError.value = "";
  hasOptionalArgs.value = props.entryTotalArgs > props.entryRequiredArgs;
}

defineExpose({ resetZipState });

function addTestCase(isPublic: boolean): void {
  if (props.caseRows.length >= MAX_TEST_CASE_COUNT) {
    ElMessage.warning(`单题最多配置 ${MAX_TEST_CASE_COUNT} 组测试用例`);
    return;
  }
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

    const combinedRows = [...baseRows, ...importedRows];
    if (combinedRows.length > MAX_TEST_CASE_COUNT) {
      const msg = `导入后测试用例总数为 ${combinedRows.length} 组，超过单题上限（最多 ${MAX_TEST_CASE_COUNT} 组），请勾选“覆盖原隐藏样例”或精简压缩包后再导入`;
      emit("error", msg);
      ElMessage.warning(msg);
      return;
    }

    emit("update:caseRows", combinedRows);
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

      <div :class="hasOptionalArgs ? 'grid3' : 'grid2'">
        <div class="fg">
          <label for="step2-entry-fn-name">
            <span>入口函数名 <span class="req">*</span></span>
            <button
              type="button"
              class="detect-sig-btn"
              title="从下方初始代码模板的 def 定义自动识别函数名与参数个数"
              @click="handleDetectSignatureFromStarter"
            >
              从初始代码识别
            </button>
          </label>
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
          <label for="step2-entry-required-args">
            <span>{{ hasOptionalArgs ? "必填参数数" : "参数个数" }}</span>
          </label>
          <input
            id="step2-entry-required-args"
            name="entry_required_args"
            autocomplete="off"
            :value="entryRequiredArgs"
            type="number"
            min="0"
            max="16"
            @input="handleRequiredArgsInput(($event.target as HTMLInputElement).value)"
          />
        </div>
        <div v-if="hasOptionalArgs" class="fg">
          <label for="step2-entry-total-args">
            <span>最多传参个数</span>
            <span class="field-hint">含可选默认参数上限</span>
          </label>
          <input
            id="step2-entry-total-args"
            name="entry_total_args"
            autocomplete="off"
            :value="entryTotalArgs"
            type="number"
            :min="entryRequiredArgs"
            max="16"
            @input="handleTotalArgsInput(($event.target as HTMLInputElement).value)"
          />
        </div>
      </div>

      <div class="sig-opt-row">
        <label class="pub-toggle sig-opt-toggle">
          <input
            type="checkbox"
            :checked="hasOptionalArgs"
            @change="handleToggleOptionalArgs(($event.target as HTMLInputElement).checked)"
          />
          <span>函数含可选默认参数（如 <code>def f(a, b=0):</code>，需单独设置最多传参个数）</span>
        </label>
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
              <label class="pub-toggle" title="勾选表示学生可见并参与试运行；取消勾选则为隐藏测试点">
                <input v-model="tc.is_public" type="checkbox" />
                <span>{{ tc.is_public ? "公开示例" : "设为公开" }}</span>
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
        <button
          type="button"
          class="ec-btn ec-btn-green ec-btn-sm"
          :disabled="verifyingCases || !referenceSolution.trim()"
          title="使用上方标准参考答案 (std) 在加固沙箱中验证全部公开与隐藏用例（0 AI）"
          @click="handleVerifyReferenceSolution"
        >
          <AppIcon v-if="!verifyingCases" name="play" :size="12" />
          {{ verifyingCases ? "正在沙箱验题..." : "用参考答案 (std) 验证全部用例 (0 AI)" }}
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

      <div v-if="verifyError" class="verify-err-box">
        {{ verifyError }}
      </div>

      <div v-if="verifyResult" class="verify-result-card" :class="verifyResult.all_passed ? 'vr-pass' : 'vr-fail'">
        <div class="vr-head">
          <div class="vr-head-l">
            <span class="ec-badge" :class="verifyResult.all_passed ? 'b-green' : 'b-red'">
              {{ verifyResult.all_passed ? "全部通过" : "存在失败项" }}
            </span>
            <strong class="ec-mono">
              {{ verifyResult.passed_count }} / {{ verifyResult.total_count }} 组用例通过
            </strong>
            <span class="vr-time ec-mono">耗时 {{ verifyResult.duration_ms }} ms</span>
          </div>
          <button
            v-if="isBankMode && verifyResult.all_passed"
            type="button"
            class="ec-btn ec-btn-green ec-btn-sm"
            @click="emit('mark-ready')"
          >
            <AppIcon name="check" :size="12" />
            标记为「已完成 · 可组卷」
          </button>
        </div>

        <div
          v-if="verifyResult.signature_gated && verifyResult.static_check.signature_error"
          class="vr-detail-err"
        >
          入口函数签名不匹配：{{ verifyResult.static_check.signature_error }}
        </div>
        <div
          v-else-if="verifyResult.short_circuited && verifyResult.static_check.issues.length > 0"
          class="vr-detail-err"
        >
          <div v-for="(iss, idx) in verifyResult.static_check.issues" :key="idx">
            第 {{ iss.line }} 行 [{{ iss.code }}]：{{ iss.message }}
          </div>
        </div>
        <div v-else-if="verifyResult.sandbox_result?.stderr && !verifyResult.all_passed" class="vr-detail-err">
          {{ verifyResult.sandbox_result.stderr }}
        </div>

        <div v-if="verifyResult.sandbox_result?.case_results?.length" class="vr-cases-list">
          <div
            v-for="cr in verifyResult.sandbox_result.case_results"
            :key="cr.case_id"
            class="vr-case-row"
            :class="cr.passed ? 'ok' : 'bad'"
          >
            <div class="vr-case-top">
              <span class="ec-badge" :class="cr.passed ? 'b-green' : 'b-red'">
                {{ cr.passed ? "通过" : "失败" }}
              </span>
              <code class="vr-cid">{{ cr.case_id }}</code>
              <span class="vr-scope">{{ cr.is_public ? "公开" : "隐藏" }}</span>
              <span v-if="cr.error" class="vr-err-inline">{{ cr.error }}</span>
            </div>
            <div v-if="!cr.passed" class="vr-diff-row ec-mono">
              <span>期望：{{ formatJsonValue(cr.expected) }}</span>
              <span>实际：{{ formatJsonValue(cr.actual) }}</span>
            </div>
          </div>
        </div>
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

.detect-sig-btn {
  border: 1px solid var(--primary-border);
  background: var(--primary-soft);
  color: var(--primary-hover);
  border-radius: 6px;
  padding: 1px 8px;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.5;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.detect-sig-btn:hover {
  background: var(--subtle-2);
  border-color: var(--primary);
}

.sig-opt-row {
  margin-top: -6px;
}

.sig-opt-toggle {
  font-size: 12px;
  color: var(--muted);
}

.sig-opt-toggle code {
  font-family: var(--mono);
  font-size: 11.5px;
  background: var(--subtle);
  padding: 1px 4px;
  border-radius: 4px;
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
.verify-err-box {
  margin-top: 8px;
  padding: 9px 12px;
  border-radius: 8px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.2px;
}

.verify-result-card {
  margin-top: 10px;
  border-radius: 10px;
  padding: 11px 13px;
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.verify-result-card.vr-pass {
  background: var(--green-soft);
  border-color: var(--green-border);
}

.verify-result-card.vr-fail {
  background: var(--red-soft);
  border-color: var(--red-border);
}

.vr-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.vr-head-l {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.8px;
}

.vr-time {
  font-size: 11.6px;
  color: var(--muted);
}

.vr-detail-err {
  font-family: var(--mono);
  font-size: 11.8px;
  color: var(--red-text);
  white-space: pre-wrap;
  background: rgba(255, 255, 255, 0.7);
  padding: 7px 9px;
  border-radius: 7px;
}

.vr-cases-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
  max-height: 220px;
  overflow-y: auto;
}

.vr-case-row {
  background: rgba(255, 255, 255, 0.82);
  border: 1px solid var(--border-subtle);
  border-radius: 7px;
  padding: 6px 9px;
  font-size: 12px;
}

.vr-case-row.bad {
  border-color: var(--red-border);
}

.vr-case-top {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.vr-scope {
  font-size: 11.2px;
  color: var(--muted);
}

.vr-err-inline {
  color: var(--red-text);
  font-size: 11.6px;
}

.vr-diff-row {
  margin-top: 5px;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 11.6px;
  color: var(--text-2);
}
</style>
