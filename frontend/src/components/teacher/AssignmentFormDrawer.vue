<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  AssignmentCreateRequest,
  AssignmentLanguage,
  AssignmentPolicyLevel,
  JsonValue,
  RubricDimensionSpec,
  SandboxTestCaseSpec,
  TeacherAssignmentDetailResponse,
} from "@/types/api";
import {
  createTeacherAssignmentApi,
  getTeacherAssignmentDetailApi,
  parseTeacherTestcasesZipApi,
  updateTeacherAssignmentApi,
} from "@/api/endpoints";
import { ApiHttpError } from "@/api/http";
import {
  isEntrySignatureSpec,
  isJsonValue,
  parseCaseInputForLanguage,
} from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";
import AppIcon from "@/components/AppIcon.vue";

interface EditableCaseRow {
  uid: number;
  case_id: string;
  name: string;
  is_public: boolean;
  raw_input: string;
  raw_expected: string;
  description: string;
}

interface EditableRubricRow {
  uid: number;
  item_id: string;
  title: string;
  max_score: number;
  criteria: string;
}

const props = defineProps<{
  modelValue: boolean;
  editingAssignmentId: string | null;
}>();

const emit = defineEmits<{
  (e: "update:modelValue", val: boolean): void;
  (e: "saved", detail: TeacherAssignmentDetailResponse): void;
}>();

const STARTER_TEMPLATES: Record<AssignmentLanguage, string> = {
  python: "def solve(nums):\n    # 请在此处实现函数逻辑\n    pass\n",
  c: "#include <stdio.h>\n\nint main(void) {\n    /* 请从标准输入读取数据并输出结果 */\n    return 0;\n}\n",
  cpp: "#include <iostream>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n    // 请从标准输入读取数据并输出结果\n    return 0;\n}\n",
};

const PYTHON_IDENTIFIER_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

let rowUidSeq = 1;
function nextUid(): number {
  rowUidSeq += 1;
  return rowUidSeq;
}

const visible = computed<boolean>({
  get: () => props.modelValue,
  set: (v) => emit("update:modelValue", v),
});

const isEditMode = computed<boolean>(() => Boolean(props.editingAssignmentId));

const activeStep = ref<1 | 2 | 3>(1);
const loadingDetail = ref<boolean>(false);
const saving = ref<boolean>(false);
const formError = ref<string>("");
const previewMarkdown = ref<boolean>(false);

// 表单核心字段
const title = ref<string>("");
const timeLimitSec = ref<number>(5);
const memoryLimitMb = ref<number>(256);
const language = ref<AssignmentLanguage>("python");
const noDeadline = ref<boolean>(false);
const deadlineLocal = ref<string>("");
const isPublished = ref<boolean>(true);
const problemStatement = ref<string>("");
const inputDesc = ref<string>("");
const outputDesc = ref<string>("");
const extraNote = ref<string>("");
const problemTextareaRef = ref<HTMLTextAreaElement | null>(null);

const composedDescriptionMd = computed<string>(() => {
  const parts: string[] = [];
  const stmt = problemStatement.value.trim();
  const inp = inputDesc.value.trim();
  const out = outputDesc.value.trim();
  const extra = extraNote.value.trim();

  if (stmt) parts.push(stmt);
  if (inp) parts.push(`### 输入描述\n${inp}`);
  if (out) parts.push(`### 输出描述\n${out}`);
  if (extra) parts.push(`### 补充说明\n${extra}`);
  return parts.join("\n\n");
});

function parseStructuredDescription(md: string): {
  statement: string;
  input: string;
  output: string;
  extra: string;
} {
  const normalized = (md || "").replace(/\r\n/g, "\n").trim();
  if (!normalized) {
    return { statement: "", input: "", output: "", extra: "" };
  }

  const headingRe = /^#{2,3}\s*(输入描述|输出描述|补充说明)\s*$/gm;
  const matches: Array<{ key: "input" | "output" | "extra"; start: number; contentStart: number }> = [];
  let m: RegExpExecArray | null;
  while ((m = headingRe.exec(normalized)) !== null) {
    const label = m[1];
    const key =
      label === "输入描述" ? "input" : label === "输出描述" ? "output" : "extra";
    matches.push({
      key,
      start: m.index,
      contentStart: m.index + m[0].length,
    });
  }

  if (matches.length === 0) {
    return { statement: normalized, input: "", output: "", extra: "" };
  }

  const statement = normalized.slice(0, matches[0].start).trim();
  let input = "";
  let output = "";
  let extra = "";

  for (let i = 0; i < matches.length; i += 1) {
    const cur = matches[i];
    const nextStart = i + 1 < matches.length ? matches[i + 1].start : normalized.length;
    const body = normalized.slice(cur.contentStart, nextStart).trim();
    if (cur.key === "input") input = body;
    else if (cur.key === "output") output = body;
    else extra = body;
  }

  return { statement, input, output, extra };
}

type ToolbarAction =
  | "codeblock"
  | "bold"
  | "italic"
  | "underline"
  | "quote"
  | "ul"
  | "ol"
  | "table"
  | "sub"
  | "sup"
  | "formula"
  | "clear";

function applyToolbarAction(action: ToolbarAction): void {
  if (previewMarkdown.value) {
    previewMarkdown.value = false;
  }
  const el = problemTextareaRef.value;
  const text = problemStatement.value;
  const start = el ? el.selectionStart : text.length;
  const end = el ? el.selectionEnd : text.length;
  const selected = text.slice(start, end);

  let replacement = "";
  let cursorOffset = 0;

  switch (action) {
    case "codeblock": {
      const langTag = language.value === "cpp" ? "cpp" : language.value;
      const body = selected || "// 在此输入示例代码";
      replacement = `\n\`\`\`${langTag}\n${body}\n\`\`\`\n`;
      cursorOffset = replacement.length;
      break;
    }
    case "bold": {
      const body = selected || "加粗文本";
      replacement = `**${body}**`;
      cursorOffset = replacement.length;
      break;
    }
    case "italic": {
      const body = selected || "斜体文本";
      replacement = `*${body}*`;
      cursorOffset = replacement.length;
      break;
    }
    case "underline": {
      const body = selected || "强调内容";
      replacement = `\`${body}\``;
      cursorOffset = replacement.length;
      break;
    }
    case "quote": {
      const lines = (selected || "引用内容").split("\n").map((l) => `> ${l}`);
      replacement = `${lines.join("\n")}\n`;
      cursorOffset = replacement.length;
      break;
    }
    case "ul": {
      const lines = (selected || "列表项 1\n列表项 2").split("\n").map((l) => `- ${l}`);
      replacement = `${lines.join("\n")}\n`;
      cursorOffset = replacement.length;
      break;
    }
    case "ol": {
      const lines = (selected || "步骤 1\n步骤 2")
        .split("\n")
        .map((l, idx) => `${idx + 1}. ${l}`);
      replacement = `${lines.join("\n")}\n`;
      cursorOffset = replacement.length;
      break;
    }
    case "table": {
      replacement =
        "\n| 参数 | 说明 | 范围 |\n| --- | --- | --- |\n| N | 数据规模 | 1 <= N <= 10000 |\n";
      cursorOffset = replacement.length;
      break;
    }
    case "sub": {
      const body = selected || "i";
      replacement = `_${body}`;
      cursorOffset = replacement.length;
      break;
    }
    case "sup": {
      const body = selected || "2";
      replacement = `^${body}`;
      cursorOffset = replacement.length;
      break;
    }
    case "formula": {
      const body = selected || "O(n \\log n)";
      replacement = `\`${body}\``;
      cursorOffset = replacement.length;
      break;
    }
    case "clear": {
      replacement = selected
        .replace(/^#{1,6}\s+/gm, "")
        .replace(/^>\s?/gm, "")
        .replace(/^[-*+]\s+/gm, "")
        .replace(/^\d+\.\s+/gm, "")
        .replace(/(\*\*|\*|`|~~)/g, "");
      cursorOffset = replacement.length;
      break;
    }
  }

  problemStatement.value = text.slice(0, start) + replacement + text.slice(end);

  if (el) {
    requestAnimationFrame(() => {
      el.focus();
      const pos = start + cursorOffset;
      el.setSelectionRange(pos, pos);
    });
  }
}

function stepTimeLimit(delta: number): void {
  const next = Math.min(30, Math.max(1, Math.floor((Number(timeLimitSec.value) || 1) + delta)));
  timeLimitSec.value = next;
}

const entryFnName = ref<string>("solve");
const entryRequiredArgs = ref<number>(1);
const entryTotalArgs = ref<number>(1);
const starterCode = ref<string>(STARTER_TEMPLATES.python);
const referenceSolution = ref<string>("");

const zipInputRef = ref<HTMLInputElement | null>(null);
const importingZip = ref<boolean>(false);
const replaceExistingHiddenOnImport = ref<boolean>(false);
const zipImportWarnings = ref<string[]>([]);

const maxScore = ref<number>(100);
const aiPassThreshold = ref<number>(60);
const policyLevel = ref<AssignmentPolicyLevel>("strict_socratic");

const caseRows = ref<EditableCaseRow[]>([]);
const rubricRows = ref<EditableRubricRow[]>([]);

const rubricWeightSum = computed<number>(() => {
  const total = rubricRows.value.reduce(
    (acc, item) => acc + (Number.isFinite(item.max_score) ? Number(item.max_score) : 0),
    0
  );
  return Math.round(total * 100) / 100;
});

const isRubricSumMatched = computed<boolean>(
  () => Math.abs(rubricWeightSum.value - Number(maxScore.value || 0)) <= 0.01
);

const publicCaseCount = computed<number>(
  () => caseRows.value.filter((c) => c.is_public).length
);

const hiddenCaseCount = computed<number>(
  () => caseRows.value.filter((c) => !c.is_public).length
);

const safePreviewHtml = computed<string>(() => renderSafeMarkdown(composedDescriptionMd.value));

function defaultFutureDeadlineLocal(daysAhead = 14): string {
  const d = new Date(Date.now() + daysAhead * 24 * 60 * 60 * 1000);
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}T23:59`;
}

function isoToDatetimeLocal(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return defaultFutureDeadlineLocal();
  }
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}T${hh}:${mi}`;
}

function datetimeLocalToIso(localVal: string): string {
  const d = new Date(localVal);
  if (Number.isNaN(d.getTime())) {
    return new Date(Date.now() + 14 * 24 * 60 * 60 * 1000).toISOString();
  }
  return d.toISOString();
}

function serializeCaseValForEditor(val: JsonValue, lang: AssignmentLanguage): string {
  if (lang === "c" || lang === "cpp") {
    return typeof val === "string" ? val : JSON.stringify(val);
  }
  return JSON.stringify(val);
}

function parseEditorCaseVal(raw: string, lang: AssignmentLanguage): JsonValue {
  if (lang === "c" || lang === "cpp") {
    return raw.replace(/\r\n/g, "\n");
  }
  const trimmed = raw.trim();
  if (!trimmed) return "";
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (isJsonValue(parsed)) {
      return parsed;
    }
  } catch {
    // 非严格 JSON 时回退通用语言解析器
  }
  return parseCaseInputForLanguage(raw, lang);
}

function initCreateDefaults(): void {
  activeStep.value = 1;
  formError.value = "";
  previewMarkdown.value = false;

  title.value = "";
  timeLimitSec.value = 5;
  memoryLimitMb.value = 256;
  language.value = "python";
  noDeadline.value = false;
  deadlineLocal.value = defaultFutureDeadlineLocal(14);
  isPublished.value = true;
  problemStatement.value = "";
  inputDesc.value = "";
  outputDesc.value = "";
  extraNote.value = "";

  entryFnName.value = "solve";
  entryRequiredArgs.value = 1;
  entryTotalArgs.value = 1;
  starterCode.value = STARTER_TEMPLATES.python;
  referenceSolution.value = "";
  zipImportWarnings.value = [];
  replaceExistingHiddenOnImport.value = false;

  maxScore.value = 100;
  aiPassThreshold.value = 60;
  policyLevel.value = "strict_socratic";

  caseRows.value = [
    {
      uid: nextUid(),
      case_id: "pub_1",
      name: "公开示例 1",
      is_public: true,
      raw_input: "[[1, 2, 3]]",
      raw_expected: "6",
      description: "基础公开测试点",
    },
    {
      uid: nextUid(),
      case_id: "hid_1",
      name: "隐藏边界 1",
      is_public: false,
      raw_input: "[[]]",
      raw_expected: "0",
      description: "空列表边界测试点",
    },
  ];

  rubricRows.value = [
    {
      uid: nextUid(),
      item_id: "correctness",
      title: "核心功能正确性",
      max_score: 50,
      criteria: "通过基础功能测试且主干逻辑无误",
    },
    {
      uid: nextUid(),
      item_id: "boundary",
      title: "边界条件与健壮性",
      max_score: 25,
      criteria: "正确处理空输入、极值或重复元素等边界场景",
    },
    {
      uid: nextUid(),
      item_id: "quality",
      title: "时空复杂度与代码规范",
      max_score: 25,
      criteria: "满足题目复杂度要求，命名清晰且无静态检查警告",
    },
  ];
}

async function loadAssignmentForEdit(assignmentId: string): Promise<void> {
  activeStep.value = 1;
  formError.value = "";
  previewMarkdown.value = false;
  loadingDetail.value = true;

  try {
    const detail = await getTeacherAssignmentDetailApi(assignmentId);
    title.value = detail.title;
    timeLimitSec.value = 5;
    memoryLimitMb.value = 256;
    language.value = detail.language;
    noDeadline.value = !detail.deadline;
    deadlineLocal.value = detail.deadline ? isoToDatetimeLocal(detail.deadline) : "";
    isPublished.value = detail.is_published;
    const parsedDesc = parseStructuredDescription(detail.description_md);
    problemStatement.value = parsedDesc.statement;
    inputDesc.value = parsedDesc.input;
    outputDesc.value = parsedDesc.output;
    extraNote.value = parsedDesc.extra;
    starterCode.value = detail.starter_code;
    referenceSolution.value = detail.reference_solution ?? "";
    zipImportWarnings.value = [];
    replaceExistingHiddenOnImport.value = false;

    if (detail.language === "python" && isEntrySignatureSpec(detail.entry_signature)) {
      entryFnName.value = detail.entry_signature.name;
      entryRequiredArgs.value = detail.entry_signature.required_args;
      entryTotalArgs.value = detail.entry_signature.total_args;
    } else {
      entryFnName.value = "solve";
      entryRequiredArgs.value = 1;
      entryTotalArgs.value = 1;
    }

    maxScore.value = detail.max_score;
    aiPassThreshold.value = detail.ai_pass_threshold;
    policyLevel.value = detail.policy_level;

    caseRows.value = detail.test_cases_config.map((tc) => ({
      uid: nextUid(),
      case_id: tc.case_id,
      name: tc.name ?? "",
      is_public: tc.is_public,
      raw_input: serializeCaseValForEditor(tc.input, detail.language),
      raw_expected: serializeCaseValForEditor(tc.expected, detail.language),
      description: tc.description ?? "",
    }));

    rubricRows.value = detail.rubric_config.map((rb) => ({
      uid: nextUid(),
      item_id: rb.item_id,
      title: rb.title,
      max_score: rb.max_score,
      criteria: rb.criteria,
    }));
  } catch (err: unknown) {
    formError.value =
      err instanceof ApiHttpError ? err.detail : "读取作业配置详情失败，请关闭后重试";
  } finally {
    loadingDetail.value = false;
  }
}

watch(
  () => [props.modelValue, props.editingAssignmentId] as const,
  ([isOpen, editId]) => {
    if (!isOpen) return;
    if (editId) {
      void loadAssignmentForEdit(editId);
    } else {
      initCreateDefaults();
    }
  }
);

function handleLanguageChange(nextLang: AssignmentLanguage): void {
  const prevLang = language.value;
  language.value = nextLang;
  formError.value = "";

  // 若初始模板尚未自定义修改，则自动切换为对应语言的模板代码
  if (
    !starterCode.value.trim() ||
    starterCode.value === STARTER_TEMPLATES[prevLang]
  ) {
    starterCode.value = STARTER_TEMPLATES[nextLang];
  }
}

function addTestCase(isPublic: boolean): void {
  const prefix = isPublic ? "pub" : "hid";
  let idx = caseRows.value.filter((c) => c.is_public === isPublic).length + 1;
  const existingIds = new Set(caseRows.value.map((c) => c.case_id.trim()));
  while (existingIds.has(`${prefix}_${idx}`)) {
    idx += 1;
  }

  const isCLike = language.value === "c" || language.value === "cpp";
  caseRows.value.push({
    uid: nextUid(),
    case_id: `${prefix}_${idx}`,
    name: `${isPublic ? "公开示例" : "隐藏测试"} ${idx}`,
    is_public: isPublic,
    raw_input: isCLike ? "1 2\n" : "[[1, 2]]",
    raw_expected: isCLike ? "3" : "3",
    description: "",
  });
}

function removeTestCase(uid: number): void {
  if (caseRows.value.length <= 1) {
    ElMessage.warning("至少需要保留 1 条测试用例");
    return;
  }
  caseRows.value = caseRows.value.filter((c) => c.uid !== uid);
}

function triggerZipPicker(): void {
  if (importingZip.value) return;
  zipInputRef.value?.click();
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
  formError.value = "";

  try {
    const baseRows = replaceExistingHiddenOnImport.value
      ? caseRows.value.filter((c) => c.is_public)
      : caseRows.value;
    const existingIds = baseRows.map((c) => c.case_id.trim()).filter(Boolean);

    const resp = await parseTeacherTestcasesZipApi(file, language.value, existingIds);
    const importedRows: EditableCaseRow[] = resp.parsed_cases.map((tc) => ({
      uid: nextUid(),
      case_id: tc.case_id,
      name: tc.name ?? "",
      is_public: false,
      raw_input: serializeCaseValForEditor(tc.input, language.value),
      raw_expected: serializeCaseValForEditor(tc.expected, language.value),
      description: tc.description ?? "",
    }));

    caseRows.value = [...baseRows, ...importedRows];
    zipImportWarnings.value = resp.warnings;

    const modeHint = replaceExistingHiddenOnImport.value
      ? "已替换原隐藏样例（公开样例保持不变）"
      : "已追加至隐藏样例列表（公开样例保持不变）";
    ElMessage.success(`成功导入 ${importedRows.length} 组隐藏样例，${modeHint}`);
  } catch (err: unknown) {
    const msg =
      err instanceof ApiHttpError ? err.detail : "解析测试样例压缩包失败，请检查文件格式";
    formError.value = msg;
    ElMessage.error(msg);
  } finally {
    importingZip.value = false;
  }
}

function addRubricRow(): void {
  let idx = rubricRows.value.length + 1;
  const existingIds = new Set(rubricRows.value.map((r) => r.item_id.trim()));
  while (existingIds.has(`dim_${idx}`)) {
    idx += 1;
  }
  const remaining = Math.max(5, Math.round(maxScore.value - rubricWeightSum.value));
  rubricRows.value.push({
    uid: nextUid(),
    item_id: `dim_${idx}`,
    title: `评分维度 ${idx}`,
    max_score: remaining > 0 ? remaining : 10,
    criteria: "请填写该维度的具体得分与扣分判据",
  });
}

function removeRubricRow(uid: number): void {
  if (rubricRows.value.length <= 1) {
    ElMessage.warning("至少需要保留 1 项 Rubric 评分维度");
    return;
  }
  rubricRows.value = rubricRows.value.filter((r) => r.uid !== uid);
}

function buildValidatedPayload(): AssignmentCreateRequest | null {
  formError.value = "";

  const trimmedTitle = title.value.trim();
  if (!trimmedTitle) {
    activeStep.value = 1;
    formError.value = "请填写作业标题（步骤 1）";
    return null;
  }

  if (!noDeadline.value && !deadlineLocal.value) {
    activeStep.value = 1;
    formError.value = "请配置作业截止时间，或勾选“不设截止时间”（步骤 1）";
    return null;
  }

  const trimmedStatement = problemStatement.value.trim();
  if (!trimmedStatement) {
    activeStep.value = 1;
    formError.value = "请填写题目描述（题干内容，步骤 1）";
    return null;
  }

  if (!isEditMode.value && !inputDesc.value.trim()) {
    activeStep.value = 1;
    formError.value = "请填写输入描述（步骤 1）";
    return null;
  }

  if (!isEditMode.value && !outputDesc.value.trim()) {
    activeStep.value = 1;
    formError.value = "请填写输出描述（步骤 1）";
    return null;
  }

  const trimmedDesc = composedDescriptionMd.value.trim();
  if (!trimmedDesc) {
    activeStep.value = 1;
    formError.value = "请填写题目描述与输入输出说明（步骤 1）";
    return null;
  }

  if (language.value === "python") {
    const fn = entryFnName.value.trim();
    if (!fn || !PYTHON_IDENTIFIER_RE.test(fn)) {
      activeStep.value = 2;
      formError.value = "Python 模式必须填写合法的入口函数名（字母或下划线开头，步骤 2）";
      return null;
    }
    const reqArgs = Math.floor(Number(entryRequiredArgs.value));
    const totArgs = Math.floor(Number(entryTotalArgs.value));
    if (
      !Number.isFinite(reqArgs) ||
      !Number.isFinite(totArgs) ||
      reqArgs < 0 ||
      totArgs < reqArgs
    ) {
      activeStep.value = 2;
      formError.value = "Python 入口函数总参数数 total_args 必须 ≥ 必填参数数 required_args ≥ 0";
      return null;
    }
  }

  if (!starterCode.value.trim()) {
    activeStep.value = 2;
    formError.value = "请填写学生端初始代码模板 starter_code（步骤 2）";
    return null;
  }

  if (caseRows.value.length === 0) {
    activeStep.value = 2;
    formError.value = "请至少配置 1 条测试用例（步骤 2）";
    return null;
  }

  const seenCaseIds = new Set<string>();
  let hasPublicCase = false;
  const compiledCases: SandboxTestCaseSpec[] = [];

  for (let i = 0; i < caseRows.value.length; i += 1) {
    const row = caseRows.value[i];
    const cid = row.case_id.trim();
    if (!cid) {
      activeStep.value = 2;
      formError.value = `第 ${i + 1} 条测试用例的 case_id 不能为空`;
      return null;
    }
    if (seenCaseIds.has(cid)) {
      activeStep.value = 2;
      formError.value = `测试用例 case_id "${cid}" 存在重复，请保持唯一（步骤 2）`;
      return null;
    }
    seenCaseIds.add(cid);
    if (row.is_public) {
      hasPublicCase = true;
    }

    compiledCases.push({
      case_id: cid,
      name: row.name.trim() || null,
      is_public: row.is_public,
      input: parseEditorCaseVal(row.raw_input, language.value),
      expected: parseEditorCaseVal(row.raw_expected, language.value),
      description: row.description.trim() || null,
    });
  }

  if (!hasPublicCase) {
    activeStep.value = 2;
    formError.value = "至少需要配置 1 条公开测试用例 (is_public=true) 供学生在线自测（步骤 2）";
    return null;
  }

  const maxScoreNum = Number(maxScore.value);
  const thresholdNum = Number(aiPassThreshold.value);
  if (!Number.isFinite(maxScoreNum) || maxScoreNum <= 0 || maxScoreNum > 100) {
    activeStep.value = 3;
    formError.value = "作业满分 max_score 需在 1 ~ 100 分之间（步骤 3）";
    return null;
  }
  if (
    !Number.isFinite(thresholdNum) ||
    thresholdNum < 0 ||
    thresholdNum > maxScoreNum
  ) {
    activeStep.value = 3;
    formError.value = `AI 初审门槛分需在 0 ~ ${maxScoreNum} 分之间（步骤 3）`;
    return null;
  }

  if (rubricRows.value.length === 0) {
    activeStep.value = 3;
    formError.value = "请至少配置 1 个 Rubric 评分维度（步骤 3）";
    return null;
  }

  const seenRubricIds = new Set<string>();
  const compiledRubrics: RubricDimensionSpec[] = [];
  for (let i = 0; i < rubricRows.value.length; i += 1) {
    const r = rubricRows.value[i];
    const rid = r.item_id.trim();
    const rTitle = r.title.trim();
    const rCriteria = r.criteria.trim();
    const rScore = Number(r.max_score);

    if (!rid || !rTitle || !rCriteria) {
      activeStep.value = 3;
      formError.value = `第 ${i + 1} 项 Rubric 评分维度的标识、名称与评分标准均不能为空（步骤 3）`;
      return null;
    }
    if (seenRubricIds.has(rid)) {
      activeStep.value = 3;
      formError.value = `Rubric 维度标识 "${rid}" 重复，请确保唯一（步骤 3）`;
      return null;
    }
    if (!Number.isFinite(rScore) || rScore <= 0) {
      activeStep.value = 3;
      formError.value = `Rubric 维度 "${rTitle}" 的分值权重必须大于 0（步骤 3）`;
      return null;
    }
    seenRubricIds.add(rid);
    compiledRubrics.push({
      item_id: rid,
      title: rTitle,
      max_score: rScore,
      criteria: rCriteria,
    });
  }

  if (!isRubricSumMatched.value) {
    activeStep.value = 3;
    formError.value = `Rubric 各维度权重总和（当前 ${rubricWeightSum.value} 分）必须等于作业满分（${maxScoreNum} 分）`;
    return null;
  }

  return {
    title: trimmedTitle,
    description_md: trimmedDesc,
    language: language.value,
    starter_code: starterCode.value.replace(/\r\n/g, "\n"),
    reference_solution: referenceSolution.value.trim()
      ? referenceSolution.value.replace(/\r\n/g, "\n")
      : null,
    entry_signature:
      language.value === "python"
        ? {
            name: entryFnName.value.trim(),
            required_args: Math.floor(Number(entryRequiredArgs.value)),
            total_args: Math.floor(Number(entryTotalArgs.value)),
          }
        : {},
    rubric_config: compiledRubrics,
    test_cases_config: compiledCases,
    ai_pass_threshold: thresholdNum,
    max_score: maxScoreNum,
    policy_level: policyLevel.value,
    deadline: noDeadline.value ? null : datetimeLocalToIso(deadlineLocal.value),
    is_published: isPublished.value,
  };
}

async function handleSave(): Promise<void> {
  if (saving.value || loadingDetail.value) return;
  const payload = buildValidatedPayload();
  if (!payload) return;

  saving.value = true;
  try {
    const saved = props.editingAssignmentId
      ? await updateTeacherAssignmentApi(props.editingAssignmentId, payload)
      : await createTeacherAssignmentApi(payload);

    ElMessage.success(
      props.editingAssignmentId ? "作业配置已更新并生效" : "新课程作业已创建成功"
    );
    emit("saved", saved);
    visible.value = false;
  } catch (err: unknown) {
    formError.value =
      err instanceof ApiHttpError ? err.detail : "保存作业配置失败，请检查表单字段后重试";
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-drawer
    v-model="visible"
    size="min(1080px, 92vw)"
    append-to-body
    :title="isEditMode ? '编辑课程作业配置' : '发布新课程作业'"
  >
    <div v-loading="loadingDetail" class="drawer-shell">
      <!-- 顶部三步向导切换栏 -->
      <div class="drawer-steps">
        <button
          type="button"
          class="dstep"
          :class="{ active: activeStep === 1 }"
          @click="activeStep = 1"
        >
          1. 基本信息与题面
        </button>
        <button
          type="button"
          class="dstep"
          :class="{ active: activeStep === 2 }"
          @click="activeStep = 2"
        >
          2. 代码与测试用例 ({{ caseRows.length }})
        </button>
        <button
          type="button"
          class="dstep"
          :class="{ active: activeStep === 3 }"
          @click="activeStep = 3"
        >
          3. AI 策略与 Rubric
        </button>
      </div>

      <div class="drawer-scroll-body">
        <!-- ==================== Step 1: 基本信息与结构化题面 ==================== -->
        <div v-show="activeStep === 1" class="step-pane problem-editor-pane">
          <!-- 顶部 4 列主配置行：标题 / 时间限制 / 内存限制 / 编程语言限制 -->
          <div class="meta-top-grid">
            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>标题</span>
                  <span class="req">*</span>
                </span>
              </label>
              <input
                v-model="title"
                type="text"
                maxlength="128"
                placeholder="请输入标题"
              />
            </div>

            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>时间限制</span>
                  <span class="req">*</span>
                  <el-tooltip
                    content="单条测试用例在加固沙箱内的超时上限（当前后端沙箱默认 5 秒，范围 1~30 秒）"
                    placement="top"
                  >
                    <span class="help-dot" tabindex="0" aria-label="时间限制说明">
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <circle cx="12" cy="12" r="10" />
                        <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
                        <path d="M12 17h.01" />
                      </svg>
                    </span>
                  </el-tooltip>
                </span>
              </label>
              <div class="unit-input-box">
                <input
                  v-model.number="timeLimitSec"
                  class="unit-num-inp"
                  type="number"
                  min="1"
                  max="30"
                />
                <span class="unit-inline-text">秒</span>
                <div class="unit-stepper">
                  <button
                    type="button"
                    class="step-btn"
                    title="增加 1 秒"
                    @click="stepTimeLimit(1)"
                  >
                    <AppIcon name="chevron-up" :size="11" />
                  </button>
                  <button
                    type="button"
                    class="step-btn"
                    title="减少 1 秒"
                    @click="stepTimeLimit(-1)"
                  >
                    <AppIcon name="chevron-down" :size="11" />
                  </button>
                </div>
              </div>
            </div>

            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>内存限制</span>
                  <span class="req">*</span>
                  <el-tooltip
                    content="容器级内存上限（当前加固沙箱统一配置为 256 MB）"
                    placement="top"
                  >
                    <span class="help-dot" tabindex="0" aria-label="内存限制说明">
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <circle cx="12" cy="12" r="10" />
                        <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
                        <path d="M12 17h.01" />
                      </svg>
                    </span>
                  </el-tooltip>
                </span>
              </label>
              <div class="unit-input-box">
                <input
                  v-model.number="memoryLimitMb"
                  class="unit-num-inp"
                  type="number"
                  min="64"
                  max="1024"
                />
                <span class="unit-addon">MB</span>
              </div>
            </div>

            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>编程语言限制</span>
                  <span class="req">*</span>
                </span>
              </label>
              <select
                :value="language"
                @change="
                  handleLanguageChange(
                    ($event.target as HTMLSelectElement).value as AssignmentLanguage
                  )
                "
              >
                <option value="python">Python 3（函数调用模式）</option>
                <option value="c">C 11（main 标准输入输出模式）</option>
                <option value="cpp">C++ 17（main 标准输入输出模式）</option>
              </select>
            </div>
          </div>

          <!-- 次行：提交截止时间 + 发布状态 -->
          <div class="meta-sub-grid">
            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>提交截止时间</span>
                  <span v-if="!noDeadline" class="req">*</span>
                </span>
                <label class="pub-toggle" style="font-weight: 500; font-size: 12px">
                  <input v-model="noDeadline" type="checkbox" />
                  <span>不设截止时间（公开训练题）</span>
                </label>
              </label>
              <input
                v-model="deadlineLocal"
                type="datetime-local"
                :disabled="noDeadline"
              />
            </div>

            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>发布状态</span>
                </span>
              </label>
              <select
                :value="isPublished ? 'true' : 'false'"
                @change="
                  isPublished = ($event.target as HTMLSelectElement).value === 'true'
                "
              >
                <option value="true">立即发布（学生端作业大厅可见并可作答）</option>
                <option value="false">暂存为草稿（学生端隐藏）</option>
              </select>
            </div>
          </div>

          <!-- 中部：题目描述（工具栏 + 题干编辑区 / 实时完整预览） -->
          <div class="fg">
            <label class="sec-label">
              <span class="sec-label-main">
                <span class="label-bar"></span>
                <span>题目描述</span>
                <span class="req">*</span>
              </span>
              <button
                type="button"
                class="ec-btn ec-btn-ghost ec-btn-sm"
                @click="previewMarkdown = !previewMarkdown"
              >
                {{ previewMarkdown ? "返回编辑题干" : "预览完整题面" }}
              </button>
            </label>

            <div class="rich-editor-shell">
              <div class="rich-toolbar">
                <button
                  type="button"
                  class="tb-btn tb-code-btn"
                  title="插入代码块"
                  @click="applyToolbarAction('codeblock')"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <polyline points="16 18 22 12 16 6" />
                    <polyline points="8 6 2 12 8 18" />
                    <line x1="14" y1="4" x2="10" y2="20" />
                  </svg>
                  <span>插入代码</span>
                </button>

                <span class="tb-sep"></span>

                <button
                  type="button"
                  class="tb-btn"
                  title="加粗"
                  @click="applyToolbarAction('bold')"
                >
                  <strong class="tb-glyph">B</strong>
                </button>
                <button
                  type="button"
                  class="tb-btn"
                  title="斜体"
                  @click="applyToolbarAction('italic')"
                >
                  <em class="tb-glyph tb-italic">I</em>
                </button>
                <button
                  type="button"
                  class="tb-btn"
                  title="行内代码/强调"
                  @click="applyToolbarAction('underline')"
                >
                  <span class="tb-glyph tb-underline">U</span>
                </button>

                <span class="tb-sep"></span>

                <button
                  type="button"
                  class="tb-btn"
                  title="引用块"
                  @click="applyToolbarAction('quote')"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M3 21c3 0 7-1 7-8V5c0-1.25-.756-2.017-2-2H4c-1.25 0-2 .75-2 1.972V11c0 1.25.75 2 2 2 1 0 1 0 1 1v1c0 1-1 2-2 2s-1 .008-1 1.031V20c0 1 0 1 1 1z" />
                    <path d="M15 21c3 0 7-1 7-8V5c0-1.25-.757-2.017-2-2h-4c-1.25 0-2 .75-2 1.972V11c0 1.25.75 2 2 2h.75c0 2.25.25 4-2.75 4v3c0 1 0 1 1 1z" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="tb-btn"
                  title="无序列表"
                  @click="applyToolbarAction('ul')"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <line x1="8" y1="6" x2="21" y2="6" />
                    <line x1="8" y1="12" x2="21" y2="12" />
                    <line x1="8" y1="18" x2="21" y2="18" />
                    <circle cx="3.5" cy="6" r="1" fill="currentColor" stroke="none" />
                    <circle cx="3.5" cy="12" r="1" fill="currentColor" stroke="none" />
                    <circle cx="3.5" cy="18" r="1" fill="currentColor" stroke="none" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="tb-btn"
                  title="有序列表"
                  @click="applyToolbarAction('ol')"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <line x1="10" y1="6" x2="21" y2="6" />
                    <line x1="10" y1="12" x2="21" y2="12" />
                    <line x1="10" y1="18" x2="21" y2="18" />
                    <path d="M4 6h1v4" />
                    <path d="M4 10h2" />
                    <path d="M6 18H4c0-1 2-2 2-3s-1-1.5-2-1" />
                  </svg>
                </button>

                <span class="tb-sep"></span>

                <button
                  type="button"
                  class="tb-btn"
                  title="插入数据范围表格"
                  @click="applyToolbarAction('table')"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <rect width="18" height="18" x="3" y="3" rx="2" />
                    <path d="M3 9h18" />
                    <path d="M3 15h18" />
                    <path d="M9 3v18" />
                    <path d="M15 3v18" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="tb-btn"
                  title="下标"
                  @click="applyToolbarAction('sub')"
                >
                  <span class="tb-glyph tb-script">x<sub>2</sub></span>
                </button>
                <button
                  type="button"
                  class="tb-btn"
                  title="上标"
                  @click="applyToolbarAction('sup')"
                >
                  <span class="tb-glyph tb-script">x<sup>2</sup></span>
                </button>
                <button
                  type="button"
                  class="tb-btn"
                  title="插入公式/复杂度表达"
                  @click="applyToolbarAction('formula')"
                >
                  <span class="tb-glyph">Σ</span>
                </button>

                <span class="tb-sep"></span>

                <button
                  type="button"
                  class="tb-btn"
                  title="清除选中文本的 Markdown 格式"
                  @click="applyToolbarAction('clear')"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M4 7V4h16v3" />
                    <path d="M9 20h6" />
                    <path d="M12 4v16" />
                    <path d="m17 15 4 4" />
                    <path d="m21 15-4 4" />
                  </svg>
                </button>
              </div>

              <div
                v-if="previewMarkdown"
                class="rich-preview-body ec-markdown-prose"
                v-html="safePreviewHtml"
              ></div>
              <textarea
                v-else
                ref="problemTextareaRef"
                v-model="problemStatement"
                class="rich-textarea"
                rows="8"
                placeholder="请在此输入题干"
              ></textarea>
            </div>
          </div>

          <!-- 底部 3 列结构化描述：输入描述 / 输出描述 / 补充说明 -->
          <div class="io-desc-grid">
            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>输入描述</span>
                  <span v-if="!isEditMode" class="req">*</span>
                </span>
              </label>
              <textarea
                v-model="inputDesc"
                class="io-textarea"
                rows="5"
                placeholder="请详细描述输入数据的格式，并带上必要的数据范围说明，例如：&#10;第一行输入为N和K，N表示需要输油的厂房数量，K表示要建的加油站数量，&#10;之后N行表示每个厂房坐标x和y，1<=N<=10000，-10000<=x, y<=10000"
              ></textarea>
            </div>

            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>输出描述</span>
                  <span v-if="!isEditMode" class="req">*</span>
                </span>
              </label>
              <textarea
                v-model="outputDesc"
                class="io-textarea"
                rows="5"
                placeholder="请详细描述输出数据的格式，并带上必要的格式或精度说明，例如：&#10;输出一个整数表示满足条件的最小代价，若无解则输出 -1"
              ></textarea>
            </div>

            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>补充说明</span>
                </span>
              </label>
              <textarea
                v-model="extraNote"
                class="io-textarea"
                rows="5"
                placeholder="请添加题目补充说明信息，例如解题思路提示、边界注意事项等（选填）"
              ></textarea>
            </div>
          </div>
        </div>

        <!-- ==================== Step 2: 入口函数签名 / 初始代码 / 公开与隐藏用例 ==================== -->
        <div v-show="activeStep === 2" class="step-pane">
          <template v-if="language === 'python'">
            <div class="mode-banner py-banner">
              <strong>Python 3 函数评测模式：</strong>沙箱将按下方
              <code>entry_signature</code> 导入并调用学生的入口函数。测试用例
              <code>input</code> 请填写位置参数列表（如
              <code>[[1, 3, 5], 3]</code> 代表传入 2 个参数）或单参数值。
            </div>

            <div class="grid3">
              <div class="fg">
                <label><span>入口函数名 <span class="req">*</span></span></label>
                <input
                  v-model="entryFnName"
                  class="ec-mono"
                  type="text"
                  placeholder="如 locate_valid_slot"
                />
              </div>
              <div class="fg">
                <label><span>必填参数数 (required_args)</span></label>
                <input
                  v-model.number="entryRequiredArgs"
                  type="number"
                  min="0"
                  max="16"
                />
              </div>
              <div class="fg">
                <label><span>总参数上限 (total_args)</span></label>
                <input
                  v-model.number="entryTotalArgs"
                  type="number"
                  min="0"
                  max="16"
                />
              </div>
            </div>
          </template>

          <div v-else class="mode-banner clike-banner">
            <strong>
              {{ language === "c" ? "C 11" : "C++ 17" }} 标准输入输出模式：
            </strong>
            已自动隐藏入口函数签名，沙箱将编译单文件并执行
            <code>int main()</code>，通过 <code>stdin</code> 喂入测试文本并在宿主机比对
            <code>stdout</code> 输出。
          </div>

          <div class="fg">
            <label><span>学生端初始代码模板 (starter_code) <span class="req">*</span></span></label>
            <textarea
              v-model="starterCode"
              class="code-textarea"
              rows="6"
              placeholder="学生首次打开工作台时的默认起始代码..."
            ></textarea>
          </div>

          <div class="fg">
            <label>
              <span>教师标准参考答案 (std，可选)</span>
              <span class="field-hint">题目截止前严格保密，截止后自动向学生展示</span>
            </label>
            <textarea
              v-model="referenceSolution"
              class="code-textarea"
              rows="6"
              placeholder="可选：填写本题的标准参考代码 (std)，截止时间过后学生可在工作台查阅..."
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
                    <input
                      v-model="tc.case_id"
                      class="mini-inp ec-mono"
                      type="text"
                      placeholder="唯一 case_id"
                    />
                    <input
                      v-model="tc.name"
                      class="mini-inp name-inp"
                      type="text"
                      placeholder="用例名称（可选）"
                    />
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
                      language === "python"
                        ? "期望返回值 (JSON 值)"
                        : "期望输出 (stdout 文本)"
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

        <!-- ==================== Step 3: AI 初审策略与 Rubric 维度 ==================== -->
        <div v-show="activeStep === 3" class="step-pane">
          <div class="grid3">
            <div class="fg">
              <label><span>作业满分 (max_score)</span></label>
              <input v-model.number="maxScore" type="number" min="1" max="100" />
            </div>

            <div class="fg">
              <label><span>AI 初审门槛分</span></label>
              <input
                v-model.number="aiPassThreshold"
                type="number"
                min="0"
                :max="maxScore"
              />
            </div>

            <div class="fg">
              <label><span>防泄题启发策略</span></label>
              <select v-model="policyLevel">
                <option value="strict_socratic">
                  严格苏格拉底启发 (strict_socratic)
                </option>
                <option value="guided_hint">适度引导微修提示 (guided_hint)</option>
              </select>
            </div>
          </div>

          <div class="fg">
            <label>
              <span>Rubric 结构化评分维度配置 <span class="req">*</span></span>
              <span
                class="ec-badge"
                :class="isRubricSumMatched ? 'b-green' : 'b-red'"
              >
                权重合计 {{ rubricWeightSum }} / {{ maxScore }} 分
              </span>
            </label>

            <div class="rubric-editor-list">
              <div
                v-for="(rb, idx) in rubricRows"
                :key="rb.uid"
                class="rubric-edit-card"
              >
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
      </div>

      <!-- 底部错误提示与上一步/下一步/保存栏 -->
      <div class="drawer-footer">
        <div class="err-slot">
          <span v-if="formError" class="err-text">{{ formError }}</span>
        </div>

        <div class="foot-btns">
          <button
            v-if="activeStep > 1"
            type="button"
            class="ec-btn"
            @click="activeStep = (activeStep - 1) as 1 | 2"
          >
            ← 上一步
          </button>
          <button type="button" class="ec-btn" @click="visible = false">取消</button>
          <button
            v-if="activeStep < 3"
            type="button"
            class="ec-btn ec-btn-primary"
            @click="activeStep = (activeStep + 1) as 2 | 3"
          >
            下一步 →
          </button>
          <button
            v-if="activeStep === 3 || isEditMode"
            type="button"
            class="ec-btn ec-btn-green"
            :disabled="saving"
            @click="handleSave"
          >
            <AppIcon v-if="!saving" name="check" :size="14" />
            {{ saving ? "正在保存..." : "保存并生效" }}
          </button>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
.drawer-shell {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 76px);
  margin: -18px -20px;
}

.drawer-steps {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
  padding: 10px 20px;
  background: #f8fafc;
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}

.dstep {
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-2);
  height: 33px;
  border-radius: 7px;
  font-size: 12.6px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.14s;
}

.dstep.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.drawer-scroll-body {
  flex: 1;
  overflow-y: auto;
  padding: 18px 20px;
}

.step-pane {
  display: flex;
  flex-direction: column;
  gap: 15px;
}

.fg {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.fg > label {
  font-size: 13.2px;
  font-weight: 600;
  color: var(--text);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.req {
  color: var(--red);
}

.field-hint {
  font-weight: 400;
  font-size: 12px;
  color: var(--muted);
}

.case-stat-inline {
  font-weight: 500;
  font-size: 12px;
  color: var(--text-2);
}

.fg input,
.fg select,
.fg textarea {
  padding: 8px 11px;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  font-size: 13.2px;
  color: var(--text);
  background: var(--surface);
}

.fg input:focus,
.fg select:focus,
.fg textarea:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.grid2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.grid3 {
  display: grid;
  grid-template-columns: 1.2fr 1fr 1fr;
  gap: 10px;
}

/* ==================== Step 1 结构化题目编辑器样式 ==================== */
.problem-editor-pane {
  gap: 18px;
}

.meta-top-grid {
  display: grid;
  grid-template-columns: minmax(190px, 1.35fr) minmax(132px, 0.85fr) minmax(136px, 0.88fr) minmax(220px, 1.45fr);
  gap: 14px;
  align-items: end;
}

.meta-sub-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}

.sec-label {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.sec-label-main {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.label-bar {
  width: 3px;
  height: 14px;
  border-radius: 2px;
  background: #10b981;
  flex-shrink: 0;
}

.help-dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--muted);
  cursor: help;
  transition: color 0.14s;
}

.help-dot:hover {
  color: var(--text);
}

.unit-input-box {
  display: flex;
  align-items: stretch;
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: var(--surface);
  overflow: hidden;
  height: 36px;
  transition: border-color 0.14s, box-shadow 0.14s;
}

.unit-input-box:focus-within {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.unit-num-inp {
  flex: 1;
  min-width: 0;
  border: none !important;
  border-radius: 0 !important;
  box-shadow: none !important;
  padding: 6px 10px !important;
  font-size: 13.5px;
  appearance: textfield;
  -moz-appearance: textfield;
}

.unit-num-inp::-webkit-outer-spin-button,
.unit-num-inp::-webkit-inner-spin-button {
  -webkit-appearance: none;
  margin: 0;
}

.unit-inline-text {
  display: inline-flex;
  align-items: center;
  padding: 0 10px 0 4px;
  font-size: 13px;
  color: var(--text-2);
  user-select: none;
}

.unit-stepper {
  display: flex;
  flex-direction: column;
  width: 24px;
  border-left: 1px solid var(--border);
  background: #f8fafc;
}

.step-btn {
  flex: 1;
  border: none;
  background: transparent;
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 0;
  transition: background 0.12s, color 0.12s;
}

.step-btn + .step-btn {
  border-top: 1px solid var(--border);
}

.step-btn:hover {
  background: #eef2f7;
  color: var(--text);
}

.unit-addon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 14px;
  background: #f5f7fa;
  border-left: 1px solid var(--border);
  font-size: 13px;
  font-weight: 500;
  color: var(--text-2);
  user-select: none;
}

.rich-editor-shell {
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  background: var(--surface);
  overflow: hidden;
  transition: border-color 0.14s, box-shadow 0.14s;
}

.rich-editor-shell:focus-within {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.rich-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px;
  padding: 6px 10px;
  background: #f3f4f6;
  border-bottom: 1px solid var(--border);
}

.tb-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  height: 26px;
  min-width: 28px;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: #4b5563;
  font-size: 12.5px;
  cursor: pointer;
  transition: background 0.12s, color 0.12s, border-color 0.12s;
}

.tb-btn:hover {
  background: #e5e7eb;
  color: #111827;
}

.tb-code-btn {
  background: #ffffff;
  border-color: #d1d5db;
  padding: 0 8px;
  color: #374151;
  font-weight: 500;
}

.tb-code-btn:hover {
  background: #f9fafb;
  border-color: #9ca3af;
}

.tb-sep {
  width: 1px;
  height: 14px;
  background: #d1d5db;
  margin: 0 4px;
}

.tb-glyph {
  font-family: Georgia, "Times New Roman", serif;
  font-size: 13.5px;
  line-height: 1;
}

.tb-italic {
  font-style: italic;
}

.tb-underline {
  text-decoration: underline;
}

.tb-script {
  font-family: var(--sans);
  font-size: 12px;
}

.rich-textarea {
  width: 100%;
  min-height: 196px;
  border: none !important;
  border-radius: 0 !important;
  box-shadow: none !important;
  padding: 12px 14px !important;
  font-size: 13.5px;
  line-height: 1.65;
  resize: vertical;
  display: block;
}

.rich-preview-body {
  min-height: 196px;
  max-height: 360px;
  overflow-y: auto;
  padding: 14px 16px;
  background: #ffffff;
}

.io-desc-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 14px;
}

.io-textarea {
  min-height: 120px;
  line-height: 1.6;
  resize: vertical;
}

@media (max-width: 820px) {
  .meta-top-grid,
  .meta-sub-grid,
  .io-desc-grid {
    grid-template-columns: 1fr;
  }
}

.md-preview-box {
  min-height: 180px;
  max-height: 300px;
  overflow-y: auto;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #f8fafc;
}

.mode-banner {
  padding: 10px 12px;
  border-radius: 8px;
  font-size: 12.5px;
  line-height: 1.55;
}

.py-banner {
  background: var(--primary-soft);
  border: 1px solid #bfdbfe;
  color: #1e3a8a;
}

.clike-banner {
  background: #f8fafc;
  border: 1px solid var(--border);
  color: var(--text-2);
}

.code-textarea {
  font-family: var(--mono);
  font-size: 12.6px;
  line-height: 1.55;
  background: #0f172a !important;
  color: #f8fafc !important;
}

.cases-editor-list,
.rubric-editor-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.case-edit-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.case-edit-card.hidden {
  background: #f5f9ff;
  border-color: #dbeafe;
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

.mini-inp {
  height: 29px;
  padding: 0 8px !important;
  font-size: 12.3px !important;
  width: 112px;
}

.name-inp {
  width: 138px;
}

.pub-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-2);
  cursor: pointer;
  user-select: none;
}

.mini-fg {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 11.8px;
  color: var(--muted);
}

.io-textarea {
  font-family: var(--mono);
  font-size: 12.2px !important;
  line-height: 1.45;
  resize: vertical;
}

.add-row-btns {
  display: flex;
  gap: 8px;
  margin-top: 2px;
}

.rubric-edit-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  background: #f8fafc;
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
  width: 100%;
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
  height: 31px;
  font-size: 12.5px !important;
}

.drawer-footer {
  padding: 12px 20px;
  border-top: 1px solid var(--border);
  background: var(--surface);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-shrink: 0;
  flex-wrap: wrap;
}

.err-slot {
  flex: 1;
  min-width: 180px;
}

.err-text {
  font-size: 12.5px;
  color: var(--red-text);
  font-weight: 600;
}

.foot-btns {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

.hidden-file-input {
  display: none;
}

.zip-import-bar {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  border: 1px dashed var(--border-strong);
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.zip-warn-box {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--amber-bg);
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
