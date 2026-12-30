<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  ClassStudentBatchAddResponse,
  StudentBatchImportResponse,
  StudentImportItem,
} from "@/types/api";
import { batchAddStudentsToClassApi, batchImportStudentsApi } from "@/api/endpoints";
import { downloadCsvFile, getApiErrorMessage } from "@/utils/browser";
import ErrorBanner from "@/components/common/ErrorBanner.vue";

const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    classId?: string | null;
    className?: string;
  }>(),
  {
    classId: null,
    className: "",
  }
);

const emit = defineEmits<{
  (e: "update:modelValue", val: boolean): void;
  (e: "imported", res: StudentBatchImportResponse): void;
  (e: "class-imported", res: ClassStudentBatchAddResponse): void;
}>();

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (v) => emit("update:modelValue", v),
});

const isClassMode = computed<boolean>(() => Boolean(props.classId));
const dialogTitle = computed<string>(() =>
  isClassMode.value
    ? `一键导入学生到班级${props.className ? ` · ${props.className}` : ""}`
    : "一键导入学生账号"
);

const rawInputText = ref<string>("");
const fileInputRef = ref<HTMLInputElement | null>(null);
const importing = ref<boolean>(false);
const errorMsg = ref<string>("");
const resultData = ref<StudentBatchImportResponse | null>(null);
const classResultData = ref<ClassStudentBatchAddResponse | null>(null);

watch(
  () => [props.modelValue, props.classId] as const,
  ([isOpen]) => {
    if (isOpen) {
      rawInputText.value = "";
      errorMsg.value = "";
      resultData.value = null;
      classResultData.value = null;
    }
  }
);

const STUDENT_NO_RE = /^(?=.*\d)[A-Za-z0-9_-]{6,32}$/;

interface ParsedStudentLineResult {
  validItems: StudentImportItem[];
  invalidLines: Array<{ lineNo: number; raw: string; reason: string }>;
}

function parseRawStudentsText(text: string): ParsedStudentLineResult {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const validItems: StudentImportItem[] = [];
  const invalidLines: Array<{ lineNo: number; raw: string; reason: string }> = [];

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].trim();
    if (!line) continue;

    // 跳过常见 CSV 表头
    const lower = line.toLowerCase();
    if (
      i === 0 &&
      (lower.includes("学号") ||
        lower.includes("student_no") ||
        lower.includes("studentid"))
    ) {
      continue;
    }

    // 严格按逗号、中文逗号或制表符分隔：学号[,姓名]；若不含上述分隔符但含空格，提示使用逗号分隔
    const hasStrictDelim = /[,\t，]/.test(line);
    if (!hasStrictDelim && /\s/.test(line)) {
      invalidLines.push({
        lineNo: i + 1,
        raw: line,
        reason: "请使用逗号或制表符分隔「学号,姓名」（如 2023300101,张三）",
      });
      continue;
    }

    const parts = (hasStrictDelim ? line.split(/[,\t，]/) : [line]).map((s) => s.trim());
    const studentNo = parts[0] ?? "";
    const displayName = parts.length >= 2 && parts[1] ? parts.slice(1).join(" ").trim() : null;

    if (!STUDENT_NO_RE.test(studentNo)) {
      invalidLines.push({
        lineNo: i + 1,
        raw: line,
        reason: "学号需为 6~32 位字母、数字、下划线或连字符，且至少包含 1 位数字",
      });
      continue;
    }
    if (displayName && displayName.length > 64) {
      invalidLines.push({
        lineNo: i + 1,
        raw: line,
        reason: "学生姓名长度不得超过 64 个字符",
      });
      continue;
    }

    validItems.push({
      student_no: studentNo,
      display_name: displayName,
    });
  }

  return { validItems, invalidLines };
}

const parsedResult = computed<ParsedStudentLineResult>(() =>
  parseRawStudentsText(rawInputText.value)
);
const parsedPreviewList = computed<StudentImportItem[]>(() => parsedResult.value.validItems);
const invalidPreviewLines = computed(() => parsedResult.value.invalidLines);

function triggerFileUpload(): void {
  fileInputRef.value?.click();
}

async function handleFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;

  try {
    const content = await file.text();
    rawInputText.value = content.replace(/^\uFEFF/, "");
    resultData.value = null;
    errorMsg.value = "";
    ElMessage.success(`已从文件读取 ${parsedPreviewList.value.length} 条学生记录`);
  } catch {
    ElMessage.error("读取文件失败，请确认文件为 UTF-8 编码的 CSV 或 TXT 文本");
  }
}

function downloadCsvTemplate(): void {
  const csv = "\uFEFF学号,姓名\n2023300101,张三\n2023300102,李四\n2023300103,\n";
  downloadCsvFile(csv, "student_import_template.csv");
}

async function handleBatchImport(): Promise<void> {
  if (importing.value) return;
  const students = parsedPreviewList.value;
  if (invalidPreviewLines.value.length > 0 && students.length === 0) {
    errorMsg.value = `全部 ${invalidPreviewLines.value.length} 行格式不符合学号要求，请按「学号」或「学号,姓名」修正后再导入`;
    return;
  }
  if (students.length === 0) {
    errorMsg.value = "请先粘贴学号列表或从 CSV / TXT 文件读取名单";
    return;
  }
  if (invalidPreviewLines.value.length > 0) {
    errorMsg.value = `检测到 ${invalidPreviewLines.value.length} 行格式异常，请先修正或移除异常行后再导入`;
    return;
  }
  if (students.length > 200) {
    errorMsg.value = `单次最多导入 200 名学生（当前共 ${students.length} 条），请分批导入`;
    return;
  }

  importing.value = true;
  errorMsg.value = "";
  resultData.value = null;
  classResultData.value = null;

  try {
    if (props.classId) {
      const res = await batchAddStudentsToClassApi(props.classId, { students });
      classResultData.value = res;
      emit("class-imported", res);
      if (res.added_to_class_count > 0) {
        ElMessage.success(
          `成功将 ${res.added_to_class_count} 名学生加入班级（其中新创建账号 ${res.created_accounts_count} 个）`
        );
      } else if (res.already_in_class_count > 0 && res.invalid_count === 0) {
        ElMessage.info(`全部 ${res.already_in_class_count} 名学生已在本班名单中`);
      } else {
        ElMessage.warning("未能添加有效学生，请检查下方提示");
      }
    } else {
      const res = await batchImportStudentsApi({ students });
      resultData.value = res;
      emit("imported", res);
      if (res.created_count > 0) {
        ElMessage.success(
          `成功导入 ${res.created_count} 个学生账号（初始密码与学号一致）`
        );
      } else if (res.skipped_count > 0 && res.invalid_count === 0) {
        ElMessage.info(`全部 ${res.skipped_count} 个学号已存在，未重复创建`);
      } else {
        ElMessage.warning("未能导入有效学生账号，请检查下方提示");
      }
    }
  } catch (err: unknown) {
    errorMsg.value = getApiErrorMessage(err, "批量导入学生失败，请稍后重试");
  } finally {
    importing.value = false;
  }
}
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="dialogTitle"
    width="min(560px, 92vw)"
    append-to-body
  >
    <div class="imp-shell">
      <div class="imp-tip-banner">
        <strong>导入规则：</strong>
        <template v-if="isClassMode">
          未注册的学号会自动创建学生账号（账号与初始密码均为<strong>学号</strong>）并加入当前班级；系统中已存在的学生账号会直接加入本班，单次最多 200 人。
        </template>
        <template v-else>
          学生登录账号自动设为<strong>学号</strong>，初始登录密码自动设置为<strong>学号</strong>；数据库中已存在的学号将自动跳过，单次最多导入 200 人。
        </template>
      </div>

      <div class="imp-toolbar">
        <div class="imp-tools-l">
          <button type="button" class="ec-btn ec-btn-sm" @click="triggerFileUpload">
            从 CSV / TXT 文件读取
          </button>
          <button
            type="button"
            class="ec-btn ec-btn-ghost ec-btn-sm"
            @click="downloadCsvTemplate"
          >
            下载 CSV 模板
          </button>
          <input
            ref="fileInputRef"
            type="file"
            accept=".csv,.txt,text/csv,text/plain"
            class="hidden-file"
            @change="handleFileChange"
          />
        </div>

        <div class="imp-badges">
          <span class="ec-badge b-blue">
            有效 {{ parsedPreviewList.length }} 条
          </span>
          <span v-if="invalidPreviewLines.length > 0" class="ec-badge b-red">
            格式异常 {{ invalidPreviewLines.length }} 条
          </span>
        </div>
      </div>

      <div class="imp-fg">
        <label>每行输入一个学生（支持「学号」或「学号,姓名」，学号须为 6~32 位且含数字）：</label>
        <textarea
          v-model="rawInputText"
          class="imp-textarea ec-mono"
          rows="7"
          placeholder="例如：&#10;2023300101,张三&#10;2023300102,李四&#10;2023300103"
          @input="errorMsg = ''"
        ></textarea>
      </div>

      <div v-if="invalidPreviewLines.length > 0" class="imp-preview-err">
        <strong>待修正的格式异常行（{{ invalidPreviewLines.length }}）：</strong>
        <ul>
          <li v-for="inv in invalidPreviewLines.slice(0, 6)" :key="`${inv.lineNo}-${inv.raw}`">
            第 {{ inv.lineNo }} 行 <span class="ec-mono">{{ inv.raw }}</span>：{{ inv.reason }}
          </li>
          <li v-if="invalidPreviewLines.length > 6">
            其余 {{ invalidPreviewLines.length - 6 }} 行请一并检查修正...
          </li>
        </ul>
      </div>

      <ErrorBanner :message="errorMsg" />

      <div v-if="classResultData" class="imp-result-card">
        <div class="res-stats">
          <span class="ec-badge b-green">新入班 {{ classResultData.added_to_class_count }} 人</span>
          <span class="ec-badge b-blue">新建账号 {{ classResultData.created_accounts_count }} 人</span>
          <span class="ec-badge b-gray">已在班 {{ classResultData.already_in_class_count }} 人</span>
          <span v-if="classResultData.invalid_count > 0" class="ec-badge b-red">
            异常 {{ classResultData.invalid_count }} 条
          </span>
        </div>

        <div v-if="classResultData.added_student_nos.length > 0" class="res-line">
          <strong>已加入本班：</strong>
          <span class="ec-mono">{{ classResultData.added_student_nos.join(", ") }}</span>
        </div>

        <div v-if="classResultData.already_in_class_nos.length > 0" class="res-line muted">
          <strong>已在班内（自动跳过）：</strong>
          <span class="ec-mono">{{ classResultData.already_in_class_nos.join(", ") }}</span>
        </div>

        <div v-if="classResultData.invalid_items.length > 0" class="res-line err">
          <strong>异常明细：</strong>
          <ul>
            <li v-for="(inv, idx) in classResultData.invalid_items" :key="idx">
              <span class="ec-mono">{{ inv.student_no }}</span>：{{ inv.reason }}
            </li>
          </ul>
        </div>
      </div>

      <div v-if="resultData" class="imp-result-card">
        <div class="res-stats">
          <span class="ec-badge b-green">新增 {{ resultData.created_count }} 人</span>
          <span class="ec-badge b-gray">跳过已存在 {{ resultData.skipped_count }} 人</span>
          <span v-if="resultData.invalid_count > 0" class="ec-badge b-red">
            格式错误 {{ resultData.invalid_count }} 条
          </span>
        </div>

        <div v-if="resultData.created_student_nos.length > 0" class="res-line">
          <strong>已创建学号：</strong>
          <span class="ec-mono">{{ resultData.created_student_nos.join(", ") }}</span>
        </div>

        <div v-if="resultData.skipped_student_nos.length > 0" class="res-line muted">
          <strong>已跳过（重复/已存在）：</strong>
          <span class="ec-mono">{{ resultData.skipped_student_nos.join(", ") }}</span>
        </div>

        <div v-if="resultData.invalid_items.length > 0" class="res-line err">
          <strong>格式异常明细：</strong>
          <ul>
            <li v-for="(inv, idx) in resultData.invalid_items" :key="idx">
              <span class="ec-mono">{{ inv.student_no }}</span>：{{ inv.reason }}
            </li>
          </ul>
        </div>
      </div>

      <div class="imp-footer">
        <button
          type="button"
          class="ec-btn"
          :disabled="importing"
          @click="visible = false"
        >
          关闭
        </button>
        <button
          type="button"
          class="ec-btn ec-btn-primary"
          :disabled="importing || parsedPreviewList.length === 0 || invalidPreviewLines.length > 0"
          @click="handleBatchImport"
        >
          {{
            importing
              ? "正在处理导入..."
              : isClassMode
                ? `一键导入 ${parsedPreviewList.length} 名学生入班`
                : `一键导入 ${parsedPreviewList.length} 个学生账号`
          }}
        </button>
      </div>
    </div>
  </el-dialog>
</template>

<style scoped>
.imp-shell {
  display: flex;
  flex-direction: column;
  gap: 13px;
}

.imp-tip-banner {
  padding: 11px 13px;
  border-radius: 10px;
  background: linear-gradient(180deg, var(--subtle-2) 0%, var(--primary-soft) 100%);
  border: 1px solid var(--primary-border);
  color: var(--text);
  font-size: 12.6px;
  line-height: 1.6;
}

.imp-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.imp-tools-l {
  display: flex;
  align-items: center;
  gap: 8px;
}

.imp-badges {
  display: flex;
  align-items: center;
  gap: 6px;
}

.imp-preview-err {
  padding: 9px 12px;
  border-radius: 9px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.1px;
  line-height: 1.5;
}

.imp-preview-err ul {
  margin: 4px 0 0;
  padding-left: 16px;
}

.hidden-file {
  display: none;
}

.imp-fg {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.imp-fg label {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
}

.imp-textarea {
  width: 100%;
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  padding: 10px 12px;
  font-size: 12.8px;
  line-height: 1.58;
  color: var(--text);
  background: #fafbfd;
  resize: vertical;
  outline: none;
  transition: border-color 0.14s, background-color 0.14s, box-shadow 0.14s;
}

.imp-textarea:focus {
  border-color: var(--primary);
  background: var(--surface);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.imp-result-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 11px 13px;
  background: #fafbfd;
  display: flex;
  flex-direction: column;
  gap: 7px;
  font-size: 12.3px;
}

.res-stats {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.res-line {
  line-height: 1.52;
  word-break: break-all;
}

.res-line.muted {
  color: var(--text-2);
}

.res-line.err {
  color: var(--red-text);
}

.res-line ul {
  margin: 4px 0 0;
  padding-left: 16px;
}

.imp-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 6px;
  padding-top: 12px;
  border-top: 1px solid var(--border-subtle);
}
</style>
