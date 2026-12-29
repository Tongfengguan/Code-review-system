<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type {
  AssignmentCreateRequest,
  AssignmentLanguage,
  AssignmentPolicyLevel,
  BankProblemDetailResponse,
  BankProblemStatus,
  BankProblemUpsertRequest,
  EntrySignatureSpec,
  RubricDimensionSpec,
  SandboxTestCaseSpec,
  TeacherAssignmentDetailResponse,
} from "@/types/api";
import {
  createTeacherAssignmentApi,
  createTeacherBankProblemApi,
  getTeacherAssignmentDetailApi,
  getTeacherBankProblemDetailApi,
  updateTeacherAssignmentApi,
  updateTeacherBankProblemApi,
} from "@/api/endpoints";
import { getApiErrorMessage } from "@/utils/browser";
import { serializeCaseValueForLanguage } from "@/utils/evidence";
import { isEntrySignatureSpec, parseCaseInputForLanguage } from "@/utils/format";
import { renderSafeMarkdown } from "@/utils/markdown";
import AppIcon from "@/components/AppIcon.vue";
import MarkdownRichEditor from "@/components/teacher/MarkdownRichEditor.vue";
import AssignmentTestCasesStep, {
  type EditableCaseRow,
} from "@/components/teacher/AssignmentTestCasesStep.vue";
import AssignmentRubricStep, {
  type EditableRubricRow,
} from "@/components/teacher/AssignmentRubricStep.vue";

const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    editingAssignmentId: string | null;
    mode?: "assignment" | "bank";
  }>(),
  {
    mode: "assignment",
  }
);

const emit = defineEmits<{
  (e: "update:modelValue", val: boolean): void;
  (e: "saved", detail: TeacherAssignmentDetailResponse | BankProblemDetailResponse): void;
}>();

const isBankMode = computed<boolean>(() => props.mode === "bank");

const STARTER_TEMPLATES: Record<AssignmentLanguage, string> = {
  python: "def solve(nums):\n    # 请在此处实现函数逻辑\n    pass\n",
  c: "#include <stdio.h>\n\nint main(void) {\n    /* 请从标准输入读取数据并输出结果 */\n    return 0;\n}\n",
  cpp: "#include <iostream>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n    // 请从标准输入读取数据并输出结果\n    return 0;\n}\n",
};

const LOCKED_SANDBOX_SPECS = [
  {
    label: "时间限制",
    ariaLabel: "时间限制说明",
    tooltip: "加固沙箱全局锁定单用例挂钟时限 5 秒（超时自动强杀，无需单独填写）",
    text: "单用例时限：5 秒（加固沙箱锁定）",
  },
  {
    label: "内存限制",
    ariaLabel: "内存限制说明",
    tooltip: "加固沙箱容器级硬内存与交换区限额统一锁定为 256 MB（无需单独填写）",
    text: "内存上限：256 MB（加固沙箱锁定）",
  },
] as const;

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
const casesStepRef = ref<InstanceType<typeof AssignmentTestCasesStep> | null>(null);

// 表单核心字段
const title = ref<string>("");
const language = ref<AssignmentLanguage>("python");
const noDeadline = ref<boolean>(false);
const deadlineLocal = ref<string>("");
const isPublished = ref<boolean>(true);
const bankStatus = ref<BankProblemStatus>("draft");
const problemStatement = ref<string>("");
const inputDesc = ref<string>("");
const outputDesc = ref<string>("");
const extraNote = ref<string>("");

const entryFnName = ref<string>("solve");
const entryRequiredArgs = ref<number>(1);
const entryTotalArgs = ref<number>(1);
const starterCode = ref<string>(STARTER_TEMPLATES.python);
const referenceSolution = ref<string>("");

const maxScore = ref<number>(100);
const aiPassThreshold = ref<number>(60);
const policyLevel = ref<AssignmentPolicyLevel>("strict_socratic");
const caseRows = ref<EditableCaseRow[]>([]);
const rubricRows = ref<EditableRubricRow[]>([]);

const composedDescriptionMd = computed<string>(() => {
  const parts: string[] = [];
  if (problemStatement.value.trim()) parts.push(problemStatement.value.trim());
  if (inputDesc.value.trim()) parts.push(`### 输入描述\n${inputDesc.value.trim()}`);
  if (outputDesc.value.trim()) parts.push(`### 输出描述\n${outputDesc.value.trim()}`);
  if (extraNote.value.trim()) parts.push(`### 补充说明\n${extraNote.value.trim()}`);
  return parts.join("\n\n");
});

const safePreviewHtml = computed<string>(() => renderSafeMarkdown(composedDescriptionMd.value));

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

function parseStructuredDescription(md: string): {
  statement: string;
  input: string;
  output: string;
  extra: string;
} {
  const normalized = (md || "").replace(/\r\n/g, "\n").trim();
  if (!normalized) return { statement: "", input: "", output: "", extra: "" };

  const headingRe = /^#{2,3}\s*(输入描述|输出描述|补充说明)\s*$/gm;
  const matches: Array<{ key: "input" | "output" | "extra"; start: number; contentStart: number }> = [];
  let m: RegExpExecArray | null;
  while ((m = headingRe.exec(normalized)) !== null) {
    const key = m[1] === "输入描述" ? "input" : m[1] === "输出描述" ? "output" : "extra";
    matches.push({ key, start: m.index, contentStart: m.index + m[0].length });
  }
  if (matches.length === 0) {
    return { statement: normalized, input: "", output: "", extra: "" };
  }

  const result = {
    statement: normalized.slice(0, matches[0].start).trim(),
    input: "",
    output: "",
    extra: "",
  };
  for (let i = 0; i < matches.length; i += 1) {
    const cur = matches[i];
    const nextStart = i + 1 < matches.length ? matches[i + 1].start : normalized.length;
    result[cur.key] = normalized.slice(cur.contentStart, nextStart).trim();
  }
  return result;
}

function defaultFutureDeadlineLocal(daysAhead = 14): string {
  const d = new Date(Date.now() + daysAhead * 24 * 60 * 60 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T23:59`;
}

function isoToDatetimeLocal(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return defaultFutureDeadlineLocal();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function datetimeLocalToIso(localVal: string): string {
  const d = new Date(localVal);
  if (Number.isNaN(d.getTime())) {
    return new Date(Date.now() + 14 * 24 * 60 * 60 * 1000).toISOString();
  }
  return d.toISOString();
}

function initCreateDefaults(): void {
  activeStep.value = 1;
  formError.value = "";
  previewMarkdown.value = false;
  casesStepRef.value?.resetZipState();

  title.value = "";
  language.value = "python";
  noDeadline.value = true;
  deadlineLocal.value = "";
  isPublished.value = true;
  bankStatus.value = "draft";
  problemStatement.value = "";
  inputDesc.value = "";
  outputDesc.value = "";
  extraNote.value = "";

  entryFnName.value = "solve";
  entryRequiredArgs.value = 1;
  entryTotalArgs.value = 1;
  starterCode.value = STARTER_TEMPLATES.python;
  referenceSolution.value = "";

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
  casesStepRef.value?.resetZipState();
  loadingDetail.value = true;

  try {
    const detail = isBankMode.value
      ? await getTeacherBankProblemDetailApi(assignmentId)
      : await getTeacherAssignmentDetailApi(assignmentId);
    title.value = detail.title;
    language.value = detail.language;
    if ("bank_status" in detail) {
      bankStatus.value = detail.bank_status;
      noDeadline.value = true;
      deadlineLocal.value = "";
      isPublished.value = false;
    } else {
      noDeadline.value = !detail.deadline;
      deadlineLocal.value = detail.deadline ? isoToDatetimeLocal(detail.deadline) : "";
      isPublished.value = detail.is_published;
    }
    const parsedDesc = parseStructuredDescription(detail.description_md);
    problemStatement.value = parsedDesc.statement;
    inputDesc.value = parsedDesc.input;
    outputDesc.value = parsedDesc.output;
    extraNote.value = parsedDesc.extra;
    starterCode.value = detail.starter_code;
    referenceSolution.value = detail.reference_solution ?? "";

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
      raw_input: serializeCaseValueForLanguage(tc.input, detail.language),
      raw_expected: serializeCaseValueForLanguage(tc.expected, detail.language),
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
    formError.value = getApiErrorMessage(err, "读取作业配置详情失败，请关闭后重试");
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

watch(noDeadline, (isNoDeadline) => {
  if (!isNoDeadline && !deadlineLocal.value) {
    deadlineLocal.value = defaultFutureDeadlineLocal(14);
  }
});

function handleLanguageChange(nextLang: AssignmentLanguage): void {
  const prevLang = language.value;
  language.value = nextLang;
  formError.value = "";
  if (!starterCode.value.trim() || starterCode.value === STARTER_TEMPLATES[prevLang]) {
    starterCode.value = STARTER_TEMPLATES[nextLang];
  }
}

function failValidation(step: 1 | 2 | 3, msg: string): null {
  activeStep.value = step;
  formError.value = msg;
  return null;
}

function buildValidatedPayload(): AssignmentCreateRequest | null {
  formError.value = "";

  const trimmedTitle = title.value.trim();
  if (!trimmedTitle) return failValidation(1, "请填写作业标题（步骤 1）");
  if (!noDeadline.value && !deadlineLocal.value) {
    return failValidation(1, "请配置作业截止时间，或勾选“不设截止时间”（步骤 1）");
  }
  if (!problemStatement.value.trim()) return failValidation(1, "请填写题目描述（题干内容，步骤 1）");
  if (!isEditMode.value && !inputDesc.value.trim()) return failValidation(1, "请填写输入描述（步骤 1）");
  if (!isEditMode.value && !outputDesc.value.trim()) return failValidation(1, "请填写输出描述（步骤 1）");
  const trimmedDesc = composedDescriptionMd.value.trim();
  if (!trimmedDesc) return failValidation(1, "请填写题目描述与输入输出说明（步骤 1）");

  if (language.value === "python") {
    const fn = entryFnName.value.trim();
    if (!fn || !PYTHON_IDENTIFIER_RE.test(fn)) {
      return failValidation(2, "Python 模式必须填写合法的入口函数名（字母或下划线开头，步骤 2）");
    }
    const reqArgs = Math.floor(Number(entryRequiredArgs.value));
    const totArgs = Math.floor(Number(entryTotalArgs.value));
    if (!Number.isFinite(reqArgs) || !Number.isFinite(totArgs) || reqArgs < 0 || totArgs < reqArgs) {
      return failValidation(2, "Python 入口函数最多传参个数必须 ≥ 必填参数数 ≥ 0");
    }
  }

  if (!starterCode.value.trim()) return failValidation(2, "请填写学生端初始代码模板 starter_code（步骤 2）");
  if (caseRows.value.length === 0) return failValidation(2, "请至少配置 1 条测试用例（步骤 2）");
  if (caseRows.value.length > 50) {
    return failValidation(2, "单题测试用例总数不得超过 50 组（步骤 2）");
  }

  const seenCaseIds = new Set<string>();
  let hasPublicCase = false;
  const compiledCases: SandboxTestCaseSpec[] = [];

  for (let i = 0; i < caseRows.value.length; i += 1) {
    const row = caseRows.value[i];
    const cid = row.case_id.trim();
    if (!cid) return failValidation(2, `第 ${i + 1} 条测试用例的 case_id 不能为空`);
    if (seenCaseIds.has(cid)) {
      return failValidation(2, `测试用例 case_id "${cid}" 存在重复，请保持唯一（步骤 2）`);
    }
    seenCaseIds.add(cid);
    if (row.is_public) hasPublicCase = true;

    compiledCases.push({
      case_id: cid,
      name: row.name.trim() || null,
      is_public: row.is_public,
      input: parseCaseInputForLanguage(row.raw_input, language.value),
      expected: parseCaseInputForLanguage(row.raw_expected, language.value),
      description: row.description.trim() || null,
    });
  }
  if (!hasPublicCase) {
    return failValidation(2, "至少需要配置 1 条公开测试用例 (is_public=true) 供学生在线自测（步骤 2）");
  }

  const maxScoreNum = Number(maxScore.value);
  const thresholdNum = Number(aiPassThreshold.value);
  if (!Number.isFinite(maxScoreNum) || maxScoreNum <= 0 || maxScoreNum > 100) {
    return failValidation(3, "作业满分 max_score 需在 1 ~ 100 分之间（步骤 3）");
  }
  if (!Number.isFinite(thresholdNum) || thresholdNum < 0 || thresholdNum > maxScoreNum) {
    return failValidation(3, `AI 初审门槛分需在 0 ~ ${maxScoreNum} 分之间（步骤 3）`);
  }
  if (rubricRows.value.length === 0) {
    return failValidation(3, "请至少配置 1 个 Rubric 评分维度（步骤 3）");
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
      return failValidation(3, `第 ${i + 1} 项 Rubric 评分维度的标识、名称与评分标准均不能为空（步骤 3）`);
    }
    if (seenRubricIds.has(rid)) {
      return failValidation(3, `Rubric 维度标识 "${rid}" 重复，请确保唯一（步骤 3）`);
    }
    if (!Number.isFinite(rScore) || rScore <= 0) {
      return failValidation(3, `Rubric 维度 "${rTitle}" 的分值权重必须大于 0（步骤 3）`);
    }
    seenRubricIds.add(rid);
    compiledRubrics.push({ item_id: rid, title: rTitle, max_score: rScore, criteria: rCriteria });
  }

  if (!isRubricSumMatched.value) {
    return failValidation(
      3,
      `Rubric 各维度权重总和（当前 ${rubricWeightSum.value} 分）必须等于作业满分（${maxScoreNum} 分）`
    );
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

function buildBankDraftPayload(): BankProblemUpsertRequest | null {
  formError.value = "";
  const trimmedTitle = title.value.trim();
  if (!trimmedTitle) return failValidation(1, "请至少填写题目标题再存为草稿（步骤 1）");

  const maxScoreNum = Number(maxScore.value || 100);
  const thresholdNum = Number(aiPassThreshold.value || 60);
  if (thresholdNum > maxScoreNum) {
    return failValidation(3, `AI 初审门槛分不得超过题目满分（${maxScoreNum} 分）`);
  }

  const seenCaseIds = new Set<string>();
  const compiledCases: SandboxTestCaseSpec[] = [];
  for (const row of caseRows.value) {
    const cid = row.case_id.trim();
    if (!cid) continue;
    if (seenCaseIds.has(cid)) {
      return failValidation(2, `测试用例 case_id "${cid}" 存在重复（步骤 2）`);
    }
    seenCaseIds.add(cid);
    compiledCases.push({
      case_id: cid,
      name: row.name.trim() || null,
      is_public: row.is_public,
      input: parseCaseInputForLanguage(row.raw_input, language.value),
      expected: parseCaseInputForLanguage(row.raw_expected, language.value),
      description: row.description.trim() || null,
    });
  }
  if (compiledCases.length > 50) {
    return failValidation(2, "单题测试用例总数不得超过 50 组（步骤 2）");
  }

  const compiledRubrics: RubricDimensionSpec[] = rubricRows.value
    .filter((r) => r.item_id.trim() && r.title.trim() && r.criteria.trim() && Number(r.max_score) > 0)
    .map((r) => ({
      item_id: r.item_id.trim(),
      title: r.title.trim(),
      max_score: Number(r.max_score),
      criteria: r.criteria.trim(),
    }));

  const fnName = entryFnName.value.trim();
  const entrySig: EntrySignatureSpec | Record<string, never> =
    language.value === "python" && fnName && PYTHON_IDENTIFIER_RE.test(fnName)
      ? {
          name: fnName,
          required_args: Math.max(0, Math.floor(Number(entryRequiredArgs.value || 0))),
          total_args: Math.max(
            Math.max(0, Math.floor(Number(entryRequiredArgs.value || 0))),
            Math.floor(Number(entryTotalArgs.value || 0))
          ),
        }
      : {};

  return {
    title: trimmedTitle,
    description_md: composedDescriptionMd.value.trim(),
    language: language.value,
    starter_code: starterCode.value.replace(/\r\n/g, "\n"),
    reference_solution: referenceSolution.value.trim()
      ? referenceSolution.value.replace(/\r\n/g, "\n")
      : null,
    entry_signature: entrySig,
    rubric_config: compiledRubrics,
    test_cases_config: compiledCases,
    ai_pass_threshold: thresholdNum,
    max_score: maxScoreNum,
    policy_level: policyLevel.value,
    bank_status: "draft",
  };
}

async function handleSaveBank(targetStatus: BankProblemStatus): Promise<void> {
  if (saving.value || loadingDetail.value) return;
  let bankPayload: BankProblemUpsertRequest | null = null;

  if (targetStatus === "draft") {
    bankPayload = buildBankDraftPayload();
  } else {
    // 标记为「已完成」时复用完整校验，确保可直接被拉入作业套题
    const prevNoDeadline = noDeadline.value;
    noDeadline.value = true;
    const full = buildValidatedPayload();
    noDeadline.value = prevNoDeadline;
    if (!full) return;
    bankPayload = {
      title: full.title,
      description_md: full.description_md,
      language: full.language,
      starter_code: full.starter_code,
      reference_solution: full.reference_solution,
      entry_signature: full.entry_signature,
      rubric_config: full.rubric_config,
      test_cases_config: full.test_cases_config,
      ai_pass_threshold: full.ai_pass_threshold,
      max_score: full.max_score,
      policy_level: full.policy_level,
      bank_status: "ready",
    };
  }
  if (!bankPayload) return;

  saving.value = true;
  try {
    const saved = props.editingAssignmentId
      ? await updateTeacherBankProblemApi(props.editingAssignmentId, bankPayload)
      : await createTeacherBankProblemApi(bankPayload);
    ElMessage.success(
      targetStatus === "ready"
        ? "私有题库题目已保存并标记为「已完成」，现在可用于作业组卷"
        : "已暂存到私有题库（编辑中草稿，学生不可见）"
    );
    emit("saved", saved);
    visible.value = false;
  } catch (err: unknown) {
    formError.value = getApiErrorMessage(err, "保存题库题目失败，请检查表单字段后重试");
  } finally {
    saving.value = false;
  }
}

async function handleSave(): Promise<void> {
  if (isBankMode.value) {
    await handleSaveBank(bankStatus.value);
    return;
  }
  if (saving.value || loadingDetail.value) return;
  const payload = buildValidatedPayload();
  if (!payload) return;

  saving.value = true;
  try {
    const saved = props.editingAssignmentId
      ? await updateTeacherAssignmentApi(props.editingAssignmentId, payload)
      : await createTeacherAssignmentApi(payload);

    ElMessage.success(
      props.editingAssignmentId ? "公开练习题配置已更新并生效" : "新公开练习题已创建成功"
    );
    emit("saved", saved);
    visible.value = false;
  } catch (err: unknown) {
    formError.value = getApiErrorMessage(err, "保存作业配置失败，请检查表单字段后重试");
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-drawer
    v-model="visible"
    size="min(960px, 94vw)"
    class="ec-form-drawer"
    append-to-body
    :title="
      isBankMode
        ? isEditMode
          ? '编辑私有题库题目（仅教师可见）'
          : '新建私有题库题目（仅教师可见）'
        : isEditMode
          ? '编辑公开练习题配置'
          : '新建公开练习题'
    "
  >
    <div v-loading="loadingDetail" class="drawer-shell">
      <div class="drawer-steps">
        <button type="button" class="dstep" :class="{ active: activeStep === 1 }" @click="activeStep = 1">
          1. 基本信息与题面
        </button>
        <button type="button" class="dstep" :class="{ active: activeStep === 2 }" @click="activeStep = 2">
          2. 代码与测试用例 ({{ caseRows.length }})
        </button>
        <button type="button" class="dstep" :class="{ active: activeStep === 3 }" @click="activeStep = 3">
          3. AI 策略与 Rubric
        </button>
      </div>

      <div class="drawer-scroll-body">
        <!-- Step 1: 基本信息与结构化题面 -->
        <div v-if="activeStep === 1" key="asg-step-1" class="step-pane problem-editor-pane">
          <div class="meta-top-grid">
            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>标题</span>
                  <span class="req">*</span>
                </span>
              </label>
              <input v-model="title" type="text" maxlength="128" placeholder="请输入标题" />
            </div>

            <div v-for="spec in LOCKED_SANDBOX_SPECS" :key="spec.label" class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>{{ spec.label }}</span>
                  <el-tooltip :content="spec.tooltip" placement="top">
                    <span class="help-dot" tabindex="0" :aria-label="spec.ariaLabel">
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <circle cx="12" cy="12" r="10" />
                        <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
                        <path d="M12 17h.01" />
                      </svg>
                    </span>
                  </el-tooltip>
                </span>
              </label>
              <div class="sandbox-locked-spec" title="加固沙箱全局固定规格，不可修改" aria-readonly="true">
                <AppIcon name="lock" :size="12" />
                <span>{{ spec.text }}</span>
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

          <div v-if="isBankMode" class="meta-sub-grid">
            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>题库编辑状态</span>
                </span>
              </label>
              <select v-model="bankStatus">
                <option value="draft">编辑中（草稿：可随时暂存，暂不可被组卷拉取）</option>
                <option value="ready">已完成（就绪：通过完整校验后可在组题时拉取）</option>
              </select>
            </div>

            <div class="fg">
              <label class="sec-label">
                <span class="sec-label-main">
                  <span class="label-bar"></span>
                  <span>可见范围</span>
                </span>
              </label>
              <div class="sandbox-locked-spec">
                <AppIcon name="lock" :size="12" />
                <span>教师私有题库（学生端物理隔离不可见，组题时按快照复制）</span>
              </div>
            </div>
          </div>

          <div v-else class="meta-sub-grid">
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
              <input v-model="deadlineLocal" type="datetime-local" :disabled="noDeadline" />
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
                @change="isPublished = ($event.target as HTMLSelectElement).value === 'true'"
              >
                <option value="true">立即发布（学生端公开题库可见并可作答）</option>
                <option value="false">暂存为草稿（学生端隐藏）</option>
              </select>
            </div>
          </div>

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

            <MarkdownRichEditor
              v-model="problemStatement"
              v-model:preview="previewMarkdown"
              :language="language"
              :preview-html="safePreviewHtml"
            />
          </div>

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

        <!-- Step 2: 入口函数签名 / 初始代码 / 公开与隐藏用例 -->
        <AssignmentTestCasesStep
          v-else-if="activeStep === 2"
          key="asg-step-2"
          ref="casesStepRef"
          :language="language"
          :is-bank-mode="isBankMode"
          v-model:entry-fn-name="entryFnName"
          v-model:entry-required-args="entryRequiredArgs"
          v-model:entry-total-args="entryTotalArgs"
          v-model:starter-code="starterCode"
          v-model:reference-solution="referenceSolution"
          v-model:case-rows="caseRows"
          :next-uid="nextUid"
          @mark-ready="
            bankStatus = 'ready';
            ElMessage.success('已切换状态为「已完成 · 可组卷」，保存后即可在作业组卷中拉取');
          "
          @error="(msg) => (formError = msg)"
        />

        <!-- Step 3: AI 初审策略与 Rubric 维度 -->
        <AssignmentRubricStep
          v-else
          key="asg-step-3"
          v-model:max-score="maxScore"
          v-model:ai-pass-threshold="aiPassThreshold"
          v-model:policy-level="policyLevel"
          v-model:rubric-rows="rubricRows"
          :rubric-weight-sum="rubricWeightSum"
          :is-rubric-sum-matched="isRubricSumMatched"
          :next-uid="nextUid"
        />
      </div>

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
          <template v-if="isBankMode">
            <button
              type="button"
              class="ec-btn"
              :disabled="saving"
              @click="handleSaveBank('draft')"
            >
              {{ saving ? "正在保存..." : "暂存为草稿（编辑中）" }}
            </button>
            <button
              type="button"
              class="ec-btn ec-btn-green"
              :disabled="saving"
              @click="handleSaveBank('ready')"
            >
              <AppIcon v-if="!saving" name="check" :size="14" />
              {{ saving ? "正在保存..." : "保存并标为已完成" }}
            </button>
          </template>
          <button
            v-else-if="activeStep === 3 || isEditMode"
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
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.drawer-steps {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
  padding: 11px 22px;
  background: #fafbfd;
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}

.dstep {
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text-2);
  height: 35px;
  border-radius: 8px;
  font-size: 12.6px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
}

.dstep:hover {
  border-color: var(--border-strong);
  color: var(--text);
}

.dstep.active {
  border-color: var(--primary);
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.drawer-scroll-body {
  flex: 1;
  overflow-y: auto;
  padding: 20px 22px;
}

/* 共享给 Step 1 / 2 / 3 子组件的基础表单原语 */
.drawer-scroll-body :deep(.step-pane) {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.drawer-scroll-body :deep(.fg) {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.drawer-scroll-body :deep(.fg > label) {
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.drawer-scroll-body :deep(.req) {
  color: var(--red);
}

.drawer-scroll-body :deep(.field-hint) {
  font-weight: 400;
  font-size: 11.8px;
  color: var(--muted);
}

.drawer-scroll-body :deep(.fg input),
.drawer-scroll-body :deep(.fg select),
.drawer-scroll-body :deep(.fg textarea) {
  padding: 8px 11px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  font-size: 13.2px;
  color: var(--text);
  background: var(--surface);
  transition: border-color 0.14s, box-shadow 0.14s;
}

.drawer-scroll-body :deep(.fg input:focus),
.drawer-scroll-body :deep(.fg select:focus),
.drawer-scroll-body :deep(.fg textarea:focus) {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.drawer-scroll-body :deep(.grid2) {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.drawer-scroll-body :deep(.grid3) {
  display: grid;
  grid-template-columns: 1.2fr 1fr 1fr;
  gap: 10px;
}

.drawer-scroll-body :deep(.mini-inp) {
  height: 29px;
  padding: 0 8px !important;
  font-size: 12.3px !important;
  width: 112px;
}

.drawer-scroll-body :deep(.pub-toggle) {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--text-2);
  cursor: pointer;
  user-select: none;
}

.drawer-scroll-body :deep(.io-textarea) {
  min-height: 120px;
  font-family: var(--mono);
  font-size: 12.2px !important;
  line-height: 1.48;
  resize: vertical;
}

.problem-editor-pane {
  gap: 18px !important;
}

.meta-top-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  align-items: end;
}

.sandbox-locked-spec {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 36px;
  padding: 4px 11px;
  border: 1px dashed var(--border-strong);
  border-radius: 8px;
  background: #fafbfd;
  color: var(--text-2);
  font-size: 12.4px;
  font-weight: 500;
  line-height: 1.35;
  user-select: none;
}

.meta-sub-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}

.sec-label {
  font-size: 13.2px;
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
  background: var(--primary);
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

.io-desc-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 14px;
}

@media (max-width: 820px) {
  .meta-top-grid,
  .meta-sub-grid,
  .io-desc-grid {
    grid-template-columns: 1fr;
  }
}

.drawer-footer {
  padding: 13px 22px;
  border-top: 1px solid var(--border);
  background: #fafbfd;
  box-shadow: 0 -4px 12px -4px rgba(15, 23, 42, 0.05);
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
</style>
