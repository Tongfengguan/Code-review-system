/**
 * 前后端冻结契约镜像类型（Single Source of Truth Mirror）
 *
 * 严格对齐：
 * 1. backend/review_engine/schemas.py（核心评审流水线、L1/L2 护栏审计、沙箱与静态检查、7 类 SSE StageEvent）
 * 2. backend/app/schemas/（6 张物理表状态枚举与 25 个 /api/v1 REST / POST-SSE 业务与扩展接口 DTO）
 *
 * 严禁使用 any；动态测试输入输出统一使用 JsonValue / unknown。
 */

export const HIDDEN_CASE_REDACTED = "[HIDDEN_CASE_REDACTED]" as const;

export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonValue[] | { [key: string]: JsonValue };

// ============================================================================
// 1. 5 表核心枚举与流水线字面量类型
// ============================================================================

export type UserRole = "student" | "teacher" | "admin";

export type AssignmentLanguage = "python" | "c" | "cpp";
export type ProgrammingLanguage = AssignmentLanguage;

export type AssignmentPolicyLevel = "strict_socratic" | "guided_hint";
export type PolicyLevel = AssignmentPolicyLevel;

export type SubmissionStatus =
  | "ai_reviewing"
  | "ai_rejected"
  | "ai_passed"
  | "pending_teacher"
  | "superseded"
  | "correct"
  | "returned"
  | "failed";

export type StudentAssignmentViewStatus = "unsubmitted" | SubmissionStatus;

export type AssignmentScope = "bank" | "set_item" | "public" | "standalone";
export type BankProblemStatus = "draft" | "ready";
export type SetSubmissionStatus = "in_progress" | "pending_teacher" | "correct" | "returned";

export type TeacherDecision = "correct" | "returned";

export type AnnotationSeverity = "error" | "warning" | "info" | "hint";

export type AnnotationCategory =
  | "logic"
  | "runtime"
  | "style"
  | "complexity"
  | "security"
  | "rubric";

export type StageEventType =
  | "stage_progress"
  | "tool_result"
  | "guardrail"
  | "annotation"
  | "summary_chunk"
  | "done"
  | "error";

export type PipelineStepName =
  | "pre_check"
  | "sandbox_test"
  | "ai_review"
  | "guardrail"
  | "done";

export type GuardrailLayer = "L1_SCHEMA" | "L2_ANTI_LEAK";

export type SandboxStatus =
  | "ok"
  | "runtime_error"
  | "compile_error"
  | "timeout"
  | "oom"
  | "infra_error";

export type HiddenTestCoarseStatus =
  | "not_configured"
  | "not_evaluated"
  | "all_passed"
  | "not_all_passed";

// ============================================================================
// 2. review_engine 静态分析、加固沙箱与 L1/L2 评审报告契约
// ============================================================================

export interface EntrySignatureSpec {
  name: string;
  required_args: number;
  total_args: number;
}

export interface DetectedFunctionSignature {
  name: string;
  required_args: number;
  total_args: number;
  lineno: number;
  end_lineno: number;
}

export interface StaticIssue {
  source: "ast" | "ruff" | "gcc" | "g++" | "security";
  code: string;
  severity: "error" | "warning" | "info";
  line: number;
  col: number;
  end_line?: number | null;
  end_col?: number | null;
  message: string;
}

export interface StaticAnalysisResult {
  language: ProgrammingLanguage;
  syntax_valid: boolean;
  infra_error?: boolean;
  signature_mismatch: boolean;
  signature_error?: string | null;
  file_size_bytes: number;
  total_lines: number;
  cyclomatic_complexity: number;
  max_loop_depth: number;
  signatures: DetectedFunctionSignature[];
  risky_calls: string[];
  issues: StaticIssue[];
  issue_lines: number[];
}

export interface SandboxTestCaseSpec {
  case_id: string;
  name?: string | null;
  is_public: boolean;
  input: JsonValue;
  expected: JsonValue;
  description?: string | null;
}

export interface PublicTestCaseDTO {
  case_id: string;
  name?: string | null;
  is_public: true;
  input: JsonValue;
  expected: JsonValue;
  description?: string | null;
}

export interface PublicCaseExecutionResult {
  case_id: string;
  is_public: true;
  passed: boolean;
  input: JsonValue;
  expected: JsonValue;
  actual?: JsonValue | null;
  error?: string | null;
  error_line?: number | null;
}

export interface StudentSandboxSummary {
  ok: boolean;
  status: SandboxStatus;
  duration_ms: number;
  public_passed: number;
  public_total: number;
  hidden_test_status: HiddenTestCoarseStatus;
  stdout: string;
  stderr: string;
  public_case_results: PublicCaseExecutionResult[];
}

export interface StudentToolEvidenceDTO {
  static: StaticAnalysisResult | Record<string, unknown>;
  tests?: StudentSandboxSummary | null;
}

export interface CaseExecutionResult {
  case_id: string;
  is_public: boolean;
  passed: boolean;
  input: JsonValue;
  expected: JsonValue;
  actual?: JsonValue | null;
  error?: string | null;
  error_line?: number | null;
}

export interface SandboxRunResult {
  ok: boolean;
  status: SandboxStatus;
  exit_code: number;
  duration_ms: number;
  passed_count: number;
  total_count: number;
  pass_rate: number;
  public_passed: number;
  public_total: number;
  hidden_passed: number;
  hidden_total: number;
  stdout: string;
  stderr: string;
  case_results: CaseExecutionResult[];
}

export interface ToolEvidenceBundle {
  static: StaticAnalysisResult | Record<string, unknown>;
  tests?: SandboxRunResult | Record<string, unknown> | null;
}

export interface MinimalFixSnippet {
  original_snippet: string;
  suggested_snippet: string;
  rationale: string;
}

export interface CodeAnnotation {
  annotation_id: string;
  line_start: number;
  line_end: number;
  col_start: number;
  col_end: number;
  severity: AnnotationSeverity;
  category: AnnotationCategory;
  rubric_item_id: string;
  evidence_source: string;
  title: string;
  diagnosis: string;
  socratic_hint: string;
  minimal_fix?: MinimalFixSnippet | null;
}

export interface GuardrailViolation {
  layer: GuardrailLayer;
  rule_id: string;
  field_path: string;
  matched_excerpt: string;
  reason: string;
}

export interface GuardrailAudit {
  l1_l2_triggered: boolean;
  retried_once: boolean;
  fallback_applied: boolean;
  violations: GuardrailViolation[];
}

export interface RubricDimensionSpec {
  item_id: string;
  title: string;
  max_score: number;
  criteria: string;
}

export interface RubricItemScore {
  item_id: string;
  title: string;
  max_score?: number | null;
  awarded_score: number;
  rationale: string;
}

export interface ReviewResultSchema {
  overall_score: number;
  pass_rate: number;
  rubric_scores: RubricItemScore[];
  annotations: CodeAnnotation[];
  summary_markdown: string;
  guardrail_audit: GuardrailAudit;
  short_circuited: boolean;
  signature_gated: boolean;
  is_degraded: boolean;
  total_tokens: number;
  latency_ms: number;
}

// ============================================================================
// 3. POST-SSE 7 类流式事件载荷与可辨识联合契约
// ============================================================================

export interface SSEStageProgressPayload {
  message: string;
  submission_id?: string | null;
  version_no?: number | null;
}

export interface SSEToolResultPayload {
  static?: StaticAnalysisResult | Record<string, unknown> | null;
  tests?: StudentSandboxSummary | Record<string, unknown> | null;
}

export interface SSEGuardrailPayload {
  action: "passed" | "retry_once" | "safe_template_fallback" | "degraded_fallback";
  reason: string;
  violations: GuardrailViolation[];
}

export interface SSEAnnotationPayload {
  annotation: CodeAnnotation;
}

export interface SSESummaryChunkPayload {
  chunk: string;
  is_final: boolean;
}

export interface SSEDonePayload {
  submission_id: string;
  version_no: number;
  status: SubmissionStatus;
  overall_score: number;
  ai_pass_threshold: number;
  passed_ai_gate: boolean;
  public_passed: number;
  public_total: number;
  hidden_test_status: HiddenTestCoarseStatus;
  rubric_scores: RubricItemScore[];
  short_circuited: boolean;
  signature_gated: boolean;
  is_degraded: boolean;
  superseded_submission_id?: string | null;
  total_tokens: number;
  latency_ms: number;
  message: string;
}

export interface SSEErrorPayload {
  code: string;
  message: string;
  submission_id?: string | null;
}

interface SSEEventBase<TType extends StageEventType, TPayload> {
  id?: string | null;
  event_type: TType;
  step_name: PipelineStepName;
  payload: TPayload;
  duration_ms: number;
  timestamp: string;
}

export type SSEStageProgressEvent = SSEEventBase<"stage_progress", SSEStageProgressPayload>;
export type SSEToolResultEvent = SSEEventBase<"tool_result", SSEToolResultPayload>;
export type SSEGuardrailEvent = SSEEventBase<"guardrail", SSEGuardrailPayload>;
export type SSEAnnotationEvent = SSEEventBase<"annotation", SSEAnnotationPayload>;
export type SSESummaryChunkEvent = SSEEventBase<"summary_chunk", SSESummaryChunkPayload>;
export type SSEDoneEvent = SSEEventBase<"done", SSEDonePayload>;
export type SSEErrorEvent = SSEEventBase<"error", SSEErrorPayload>;

export type StageEvent =
  | SSEStageProgressEvent
  | SSEToolResultEvent
  | SSEGuardrailEvent
  | SSEAnnotationEvent
  | SSESummaryChunkEvent
  | SSEDoneEvent
  | SSEErrorEvent;

// ============================================================================
// 4. 15 个 RESTful / POST-SSE 业务接口请求与响应 DTO
// ============================================================================

/** 接口 1: POST /api/v1/auth/login */
export interface LoginRequest {
  username: string;
  password: string;
}

/** 接口 2: GET /api/v1/auth/me */
export interface UserProfileResponse {
  id: string;
  username: string;
  display_name: string;
  student_no?: string | null;
  phone?: string | null;
  role: UserRole;
  created_at?: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: UserProfileResponse;
}

/** 教师注册请求：POST /api/v1/auth/register/teacher */
export interface TeacherRegisterRequest {
  teacher_no: string;
  phone: string;
  display_name?: string | null;
  password: string;
}

/** 教师一键批量导入学生账号：POST /api/v1/teacher/students/import */
export interface StudentImportItem {
  student_no: string;
  display_name?: string | null;
}

export interface StudentBatchImportRequest {
  students: StudentImportItem[];
}

export interface StudentImportInvalidItem {
  student_no: string;
  reason: string;
}

export interface StudentBatchImportResponse {
  created_count: number;
  skipped_count: number;
  invalid_count: number;
  created_student_nos: string[];
  skipped_student_nos: string[];
  invalid_items: StudentImportInvalidItem[];
}

/** 接口 3: GET /api/v1/assignments */
export interface AssignmentListItemResponse {
  id: string;
  teacher_id: string;
  title: string;
  language: AssignmentLanguage;
  entry_signature: EntrySignatureSpec | Record<string, never>;
  ai_pass_threshold: number;
  max_score: number;
  policy_level: AssignmentPolicyLevel;
  deadline?: string | null;
  is_published: boolean;
  is_public_training?: boolean;
  passed_count: number;
  participant_count: number;
  pending_teacher_count: number;
  my_latest_status: StudentAssignmentViewStatus;
  my_latest_ai_score?: number | null;
  my_final_score?: number | null;
  created_at: string;
  updated_at: string;
}

export interface StudentSetSiblingNavDTO {
  assignment_id: string;
  title: string;
  weight_percent: number;
  is_ai_passed: boolean;
  needs_revision: boolean;
}

export interface StudentAssignmentSetContextDTO {
  set_id: string;
  set_title: string;
  weight_percent: number;
  set_status: SetSubmissionStatus;
  is_set_locked: boolean;
  is_ai_passed: boolean;
  needs_revision: boolean;
  best_ai_passed_score?: number | null;
  siblings: StudentSetSiblingNavDTO[];
}

/** 接口 4 (学生视角): GET /api/v1/assignments/{id} */
export interface StudentAssignmentDetailResponse {
  id: string;
  teacher_id: string;
  title: string;
  description_md: string;
  language: AssignmentLanguage;
  starter_code: string;
  entry_signature: EntrySignatureSpec | Record<string, never>;
  rubric_config: RubricDimensionSpec[];
  public_test_cases: PublicTestCaseDTO[];
  hidden_case_count: number;
  ai_pass_threshold: number;
  max_score: number;
  policy_level: AssignmentPolicyLevel;
  deadline?: string | null;
  is_published: boolean;
  is_public_training?: boolean;
  is_deadline_passed: boolean;
  has_reference_solution: boolean;
  reference_solution?: string | null;
  passed_count: number;
  participant_count: number;
  my_latest_status: StudentAssignmentViewStatus;
  my_latest_ai_score?: number | null;
  my_final_score?: number | null;
  is_locked_correct: boolean;
  set_context?: StudentAssignmentSetContextDTO | null;
  created_at: string;
  updated_at: string;
}

/** 接口 4 (教师视角): GET /api/v1/assignments/{id} */
export interface TeacherAssignmentDetailResponse {
  id: string;
  teacher_id: string;
  title: string;
  description_md: string;
  language: AssignmentLanguage;
  starter_code: string;
  reference_solution?: string | null;
  entry_signature: EntrySignatureSpec | Record<string, never>;
  rubric_config: RubricDimensionSpec[];
  test_cases_config: SandboxTestCaseSpec[];
  ai_pass_threshold: number;
  max_score: number;
  policy_level: AssignmentPolicyLevel;
  deadline?: string | null;
  is_published: boolean;
  is_public_training?: boolean;
  passed_count: number;
  participant_count: number;
  pending_teacher_count: number;
  created_at: string;
  updated_at: string;
}

/** 接口 5: GET /api/v1/assignments/{id}/leaderboard */
export interface LeaderboardEntryResponse {
  rank_no: number;
  masked_display_name: string;
  masked_student_no?: string | null;
  final_score: number;
  reviewed_at: string;
  submit_attempts: number;
  is_me: boolean;
}

export interface LeaderboardResponse {
  assignment_id: string;
  is_public_training?: boolean;
  passed_count: number;
  participant_count: number;
  my_rank?: number | null;
  my_final_score?: number | null;
  my_status_hint: string;
  top_entries: LeaderboardEntryResponse[];
}

/** 接口 6 & 7: POST / PUT /api/v1/teacher/assignments */
export interface AssignmentCreateRequest {
  title: string;
  description_md: string;
  language: AssignmentLanguage;
  starter_code: string;
  reference_solution?: string | null;
  entry_signature?: EntrySignatureSpec | Record<string, never> | null;
  rubric_config: RubricDimensionSpec[];
  test_cases_config: SandboxTestCaseSpec[];
  ai_pass_threshold: number;
  max_score: number;
  policy_level: AssignmentPolicyLevel;
  deadline?: string | null;
  is_published: boolean;
}

export type AssignmentUpdateRequest = AssignmentCreateRequest;

/** 教师端 .zip 样例压缩包解析响应 */
export interface ZipTestCaseParseResponse {
  parsed_cases: SandboxTestCaseSpec[];
  warnings: string[];
  skipped_files: string[];
}

/** 题解区相关类型 */
export interface SolutionPostItemResponse {
  id: string;
  assignment_id: string;
  author_id: string;
  author_display_name: string;
  author_role: UserRole;
  author_student_no?: string | null;
  title: string;
  content_md: string;
  code: string;
  language: AssignmentLanguage;
  can_edit: boolean;
  can_delete: boolean;
  created_at: string;
  updated_at: string;
}

export interface SolutionListResponse {
  can_access: boolean;
  can_post: boolean;
  access_reason?: string | null;
  total: number;
  items: SolutionPostItemResponse[];
}

export interface SolutionPostCreateRequest {
  title: string;
  content_md: string;
  code: string;
}

export type SolutionPostUpdateRequest = SolutionPostCreateRequest;

/** 公开题目列表（GET /api/v1/problems/public） */
export type PublicProblemStatusFilter = "all" | "passed" | "attempted" | "unsubmitted";
export type PublicProblemSortBy =
  | "default"
  | "pass_rate_desc"
  | "participants_desc"
  | "newest";

export interface PublicProblemItemDTO {
  id: string;
  problem_code: string;
  teacher_id: string;
  teacher_display_name: string;
  title: string;
  language: AssignmentLanguage;
  entry_signature: EntrySignatureSpec | Record<string, never>;
  ai_pass_threshold: number;
  max_score: number;
  policy_level: AssignmentPolicyLevel;
  deadline?: string | null;
  is_published: boolean;
  is_public_training?: boolean;
  passed_count: number;
  participant_count: number;
  pass_rate: number;
  my_latest_status: StudentAssignmentViewStatus;
  my_latest_ai_score?: number | null;
  my_final_score?: number | null;
  created_at: string;
  updated_at: string;
}

export interface PublicProblemListResponse {
  total: number;
  page: number;
  page_size: number;
  total_public: number;
  python_count: number;
  clike_count: number;
  passed_count: number;
  attempted_count: number;
  unsubmitted_count: number;
  items: PublicProblemItemDTO[];
}

/** 个人中心相关类型（/api/v1/profile/*） */
export type ProfileProblemScope = "submitted" | "passed" | "unpassed" | "all";

export interface ProfileStatsDTO {
  total_public_assignments: number;
  submitted_assignment_count: number;
  passed_assignment_count: number;
  unpassed_assignment_count: number;
  total_submission_count: number;
  pass_rate: number;
  avg_final_score?: number | null;
  dominant_language?: AssignmentLanguage | null;
  latest_submitted_at?: string | null;
}

export interface StudentClassSummaryDTO {
  class_no: string;
  class_type: string;
  class_name: string;
  teacher_id: string;
  creator: string;
  assignment_count: number;
  passed_count: number;
  submission_count: number;
  updated_at?: string | null;
}

export interface ScoreTrendPointDTO {
  submission_id: string;
  assignment_id: string;
  assignment_title: string;
  version_no: number;
  score: number;
  status: SubmissionStatus;
  created_at: string;
}

export interface ProfileSubmissionItemDTO {
  id: string;
  assignment_id: string;
  assignment_title: string;
  source_type?: "public" | "set";
  is_public_training?: boolean;
  set_id?: string | null;
  set_title?: string | null;
  language: AssignmentLanguage;
  max_score: number;
  version_no: number;
  filename: string;
  status: SubmissionStatus;
  ai_score?: number | null;
  passed_ai_gate?: boolean | null;
  public_passed_count?: number | null;
  public_total_count?: number | null;
  hidden_test_status?: HiddenTestCoarseStatus | null;
  short_circuited: boolean;
  signature_gated: boolean;
  is_degraded: boolean;
  final_score?: number | null;
  teacher_decision?: TeacherDecision | null;
  teacher_comment?: string | null;
  created_at: string;
  reviewed_at?: string | null;
}

export interface ProfileOverviewResponse {
  user: UserProfileResponse;
  stats: ProfileStatsDTO;
  classes: StudentClassSummaryDTO[];
  score_trend: ScoreTrendPointDTO[];
  recent_submissions: ProfileSubmissionItemDTO[];
}

export interface ProfileProblemItemDTO {
  id: string;
  problem_code?: string;
  teacher_id: string;
  title: string;
  source_type?: "public" | "set";
  is_public_training?: boolean;
  set_id?: string | null;
  set_title?: string | null;
  language: AssignmentLanguage;
  ai_pass_threshold: number;
  max_score: number;
  deadline?: string | null;
  passed_count: number;
  participant_count: number;
  my_latest_status: StudentAssignmentViewStatus;
  my_latest_ai_score?: number | null;
  my_final_score?: number | null;
  my_submission_count: number;
  my_latest_submitted_at?: string | null;
}

export interface ProfileProblemListResponse {
  scope: ProfileProblemScope;
  total: number;
  submitted_count: number;
  passed_count: number;
  unpassed_count: number;
  all_count: number;
  items: ProfileProblemItemDTO[];
}

export interface ProfileSubmissionListResponse {
  total: number;
  page: number;
  page_size: number;
  items: ProfileSubmissionItemDTO[];
}

/** 教师端自定义样例运行学生代码 */
export interface TeacherCustomRunRequest {
  custom_input: JsonValue;
  expected_output?: JsonValue | null;
}

export interface TeacherCustomRunResponse {
  submission_id: string;
  language: AssignmentLanguage;
  status: SandboxStatus;
  duration_ms: number;
  matched_expected?: boolean | null;
  actual?: JsonValue | null;
  stdout: string;
  stderr: string;
  error?: string | null;
  error_line?: number | null;
}

/** 接口 8: GET /api/v1/teacher/assignments/{id}/stats */
export interface StatusDistributionDTO {
  unsubmitted: number;
  ai_reviewing: number;
  ai_rejected: number;
  pending_teacher: number;
  superseded: number;
  correct: number;
  returned: number;
  failed: number;
}

export interface TopFailedCaseStatDTO {
  case_id: string;
  name?: string | null;
  is_public: boolean;
  fail_count: number;
  evaluated_count: number;
  fail_rate: number;
}

export interface StudentAssignmentStatRowDTO {
  student_id: string;
  display_name: string;
  student_no?: string | null;
  latest_status: StudentAssignmentViewStatus;
  attempt_count: number;
  latest_submission_id?: string | null;
  latest_version_no?: number | null;
  test_passed_count?: number | null;
  test_total_count?: number | null;
  ai_score?: number | null;
  final_score?: number | null;
  latest_submitted_at?: string | null;
  reviewed_at?: string | null;
}

export interface TeacherAssignmentStatsResponse {
  assignment_id: string;
  title: string;
  language: AssignmentLanguage;
  is_public_training?: boolean;
  ai_pass_threshold: number;
  classes?: SetClassBriefDTO[];
  selected_class_id?: string | null;
  total_students: number;
  submitted_students: number;
  submission_rate: number;
  correct_students: number;
  correct_rate: number;
  ai_passed_students: number;
  ai_pass_rate: number;
  avg_correct_score?: number | null;
  avg_attempts_per_participant: number;
  status_distribution: StatusDistributionDTO;
  top_failed_cases: TopFailedCaseStatDTO[];
  students: StudentAssignmentStatRowDTO[];
}

/** 接口 9: POST /api/v1/assignments/{id}/dry-run */
export interface DryRunRequest {
  filename: string;
  source_code: string;
}

export interface DryRunResponse {
  assignment_id: string;
  language: AssignmentLanguage;
  static_check: StaticAnalysisResult;
  sandbox_result?: SandboxRunResult | null;
  short_circuited: boolean;
  signature_gated: boolean;
  total_tokens: 0;
}

export interface StudentCustomRunRequest {
  filename: string;
  source_code: string;
  custom_input: JsonValue;
  expected_output?: JsonValue | null;
}

export interface StudentCustomRunResponse {
  assignment_id: string;
  language: AssignmentLanguage;
  static_check: StaticAnalysisResult;
  status?: SandboxStatus | null;
  duration_ms: number;
  matched_expected?: boolean | null;
  actual?: JsonValue | null;
  stdout: string;
  stderr: string;
  error?: string | null;
  error_line?: number | null;
  short_circuited: boolean;
  signature_gated: boolean;
  total_tokens: 0;
}

export interface ChangePasswordRequest {
  old_password: string;
  new_password: string;
}

export interface ChangePasswordResponse {
  message: string;
  access_token?: string | null;
  expires_in?: number | null;
}

/** 接口 10: POST /api/v1/assignments/{id}/submissions/stream */
export interface SubmissionStreamRequest {
  filename: string;
  source_code: string;
}

/** 接口 11: GET /api/v1/assignments/{id}/submissions/mine */
export interface SubmissionHistoryItemResponse {
  id: string;
  assignment_id: string;
  version_no: number;
  filename: string;
  code_sha256: string;
  status: SubmissionStatus;
  ai_score?: number | null;
  passed_ai_gate?: boolean | null;
  public_passed_count?: number | null;
  public_total_count?: number | null;
  hidden_test_status?: HiddenTestCoarseStatus | null;
  short_circuited: boolean;
  signature_gated: boolean;
  is_degraded: boolean;
  final_score?: number | null;
  teacher_decision?: TeacherDecision | null;
  teacher_comment?: string | null;
  reviewed_at?: string | null;
  created_at: string;
  updated_at: string;
}

/** 接口 12: GET /api/v1/submissions/diff */
export interface SubmissionDiffResponse {
  assignment_id: string;
  language: AssignmentLanguage;
  filename: string;
  base_submission_id: string;
  base_version_no: number;
  base_source_code: string;
  target_submission_id: string;
  target_version_no: number;
  target_source_code: string;
  unified_diff: string;
}

/** 接口 13: GET /api/v1/submissions/{id}/report */
export interface TeacherReviewSummaryDTO {
  id: string;
  submission_id: string;
  teacher_id: string;
  teacher_display_name?: string | null;
  decision: TeacherDecision;
  final_score?: number | null;
  teacher_comment: string;
  reviewed_at: string;
}

// ============================================================================
// 系统管理员（admin）看板、账号管理与系统维护契约
// ============================================================================

export interface AdminUserItemDTO {
  id: string;
  username: string;
  display_name: string;
  student_no?: string | null;
  phone?: string | null;
  role: UserRole;
  created_at: string;
  updated_at: string;
  token_valid_after?: string | null;
}

export interface AdminUserListResponse {
  items: AdminUserItemDTO[];
  total: number;
  page: number;
  page_size: number;
  admin_count: number;
  teacher_count: number;
  student_count: number;
}

export interface AdminUserCreateRequest {
  username: string;
  display_name: string;
  role: UserRole;
  password: string;
  student_no?: string | null;
  phone?: string | null;
}

export interface AdminUserUpdateRequest {
  display_name: string;
  role: UserRole;
  student_no?: string | null;
  phone?: string | null;
}

export interface AdminResetPasswordRequest {
  new_password?: string | null;
}

export interface AdminResetPasswordResponse {
  user_id: string;
  username: string;
  display_name: string;
  temporary_password: string;
  revoked_existing_tokens: boolean;
  message: string;
}

export interface AdminRevokeTokensResponse {
  user_id: string;
  username: string;
  token_valid_after: string;
  message: string;
}

export interface AdminDailySubmissionPoint {
  date: string;
  total_submissions: number;
  passed_submissions: number;
  failed_or_rejected: number;
}

export interface AdminSystemHealthDTO {
  app_env: string;
  database_status: "ok" | "error";
  docker_status: "ok" | "error";
  sandbox_image: string;
  sandbox_image_ready: boolean;
  active_sandbox_containers: number;
  orphan_sandbox_containers: number;
  runtime_dir_path: string;
  runtime_dir_entries: number;
  runtime_dir_bytes: number;
  ruff_available: boolean;
  llm_model: string;
  llm_configured: boolean;
  review_concurrency_limit: number;
  sandbox_concurrency_limit: number;
  zombie_review_timeout_sec: number;
  orphan_container_max_age_sec: number;
}

export interface AdminDashboardResponse {
  generated_at: string;
  total_users: number;
  admin_count: number;
  teacher_count: number;
  student_count: number;
  total_classes: number;
  total_public_assignments: number;
  total_bank_problems: number;
  total_assignment_sets: number;
  total_solution_posts: number;
  total_submissions: number;
  total_set_submissions: number;
  submission_status_counts: Record<string, number>;
  zombie_reviewing_count: number;
  active_reviewing_count: number;
  pending_teacher_submissions: number;
  pending_teacher_sets: number;
  total_review_reports: number;
  degraded_reports_count: number;
  guardrail_triggered_count: number;
  avg_ai_score?: number | null;
  avg_final_score?: number | null;
  daily_trend: AdminDailySubmissionPoint[];
  health: AdminSystemHealthDTO;
}

export interface AdminZombieRecoveryResponse {
  recovered_count: number;
  recovered_submission_ids: string[];
  message: string;
}

export interface AdminSandboxCleanupResponse {
  removed_containers_count: number;
  removed_container_ids: string[];
  removed_runtime_dirs_count: number;
  freed_bytes: number;
  message: string;
}

/** 接口 13 (学生视角): GET /api/v1/submissions/{id}/report */
export interface StudentReviewReportDetailResponse {
  viewer_role: "student";
  report_id: string;
  submission_id: string;
  assignment_id: string;
  student_id: string;
  version_no: number;
  filename: string;
  language: AssignmentLanguage;
  is_public_training?: boolean;
  source_code: string;
  code_sha256: string;
  status: SubmissionStatus;
  model_name: string;
  ai_score: number;
  ai_pass_threshold: number;
  passed_ai_gate: boolean;
  public_passed_count: number;
  public_total_count: number;
  hidden_test_status: HiddenTestCoarseStatus;
  rubric_scores: RubricItemScore[];
  annotations: CodeAnnotation[];
  tool_evidence: StudentToolEvidenceDTO;
  guardrail_audit: GuardrailAudit;
  summary_markdown: string;
  short_circuited: boolean;
  signature_gated: boolean;
  is_degraded: boolean;
  total_tokens: number;
  latency_ms: number;
  teacher_review?: TeacherReviewSummaryDTO | null;
  created_at: string;
}

/** 接口 13 (教师视角): GET /api/v1/submissions/{id}/report */
export interface TeacherReviewReportDetailResponse {
  viewer_role: "teacher";
  report_id: string;
  submission_id: string;
  assignment_id: string;
  student_id: string;
  version_no: number;
  filename: string;
  language: AssignmentLanguage;
  is_public_training?: boolean;
  source_code: string;
  code_sha256: string;
  status: SubmissionStatus;
  model_name: string;
  ai_score: number;
  ai_pass_threshold: number;
  passed_ai_gate: boolean;
  test_pass_rate: number;
  public_passed_count: number;
  public_total_count: number;
  hidden_passed_count: number;
  hidden_total_count: number;
  rubric_scores: RubricItemScore[];
  annotations: CodeAnnotation[];
  tool_evidence: ToolEvidenceBundle | Record<string, unknown>;
  guardrail_audit: GuardrailAudit;
  summary_markdown: string;
  short_circuited: boolean;
  signature_gated: boolean;
  is_degraded: boolean;
  total_tokens: number;
  latency_ms: number;
  teacher_review?: TeacherReviewSummaryDTO | null;
  created_at: string;
}

export type ReviewReportDetailResponse =
  | StudentReviewReportDetailResponse
  | TeacherReviewReportDetailResponse;

/** 接口 14: GET /api/v1/teacher/reviews/queue */
export interface TeacherQueueItemDTO {
  submission_id: string;
  assignment_id: string;
  assignment_title: string;
  language: AssignmentLanguage;
  ai_pass_threshold: number;
  student_id: string;
  student_display_name: string;
  student_no?: string | null;
  version_no: number;
  prev_submission_id?: string | null;
  status: SubmissionStatus;
  ai_score: number;
  test_pass_rate: number;
  public_passed_count: number;
  public_total_count: number;
  hidden_passed_count: number;
  hidden_total_count: number;
  is_degraded: boolean;
  guardrail_triggered: boolean;
  final_score?: number | null;
  teacher_comment?: string | null;
  submitted_at: string;
  reviewed_at?: string | null;
}

export interface TeacherReviewQueueResponse {
  total: number;
  page: number;
  page_size: number;
  pending_total_count: number;
  items: TeacherQueueItemDTO[];
}

/** 接口 15: POST /api/v1/teacher/reviews/{submission_id} */
export interface TeacherReviewDecisionRequest {
  decision: TeacherDecision;
  final_score?: number | null;
  teacher_comment: string;
}

export interface TeacherReviewDecisionResponse {
  review_id: string;
  submission_id: string;
  assignment_id: string;
  student_id: string;
  status: SubmissionStatus;
  decision: TeacherDecision;
  final_score?: number | null;
  teacher_comment: string;
  reviewed_at: string;
}

// ============================================================================
// 系统管理员（admin）看板、账号管理与系统维护契约
// ============================================================================

export interface AdminUserItemDTO {
  id: string;
  username: string;
  display_name: string;
  student_no?: string | null;
  phone?: string | null;
  role: UserRole;
  created_at: string;
  updated_at: string;
  token_valid_after?: string | null;
}

export interface AdminUserListResponse {
  items: AdminUserItemDTO[];
  total: number;
  page: number;
  page_size: number;
  admin_count: number;
  teacher_count: number;
  student_count: number;
}

export interface AdminUserCreateRequest {
  username: string;
  display_name: string;
  role: UserRole;
  password: string;
  student_no?: string | null;
  phone?: string | null;
}

export interface AdminUserUpdateRequest {
  display_name: string;
  role: UserRole;
  student_no?: string | null;
  phone?: string | null;
}

export interface AdminResetPasswordRequest {
  new_password?: string | null;
}

export interface AdminResetPasswordResponse {
  user_id: string;
  username: string;
  display_name: string;
  temporary_password: string;
  revoked_existing_tokens: boolean;
  message: string;
}

export interface AdminRevokeTokensResponse {
  user_id: string;
  username: string;
  token_valid_after: string;
  message: string;
}

export interface AdminDailySubmissionPoint {
  date: string;
  total_submissions: number;
  passed_submissions: number;
  failed_or_rejected: number;
}

export interface AdminSystemHealthDTO {
  app_env: string;
  database_status: "ok" | "error";
  docker_status: "ok" | "error";
  sandbox_image: string;
  sandbox_image_ready: boolean;
  active_sandbox_containers: number;
  orphan_sandbox_containers: number;
  runtime_dir_path: string;
  runtime_dir_entries: number;
  runtime_dir_bytes: number;
  ruff_available: boolean;
  llm_model: string;
  llm_configured: boolean;
  review_concurrency_limit: number;
  sandbox_concurrency_limit: number;
  zombie_review_timeout_sec: number;
  orphan_container_max_age_sec: number;
}

export interface AdminDashboardResponse {
  generated_at: string;
  total_users: number;
  admin_count: number;
  teacher_count: number;
  student_count: number;
  total_classes: number;
  total_public_assignments: number;
  total_bank_problems: number;
  total_assignment_sets: number;
  total_solution_posts: number;
  total_submissions: number;
  total_set_submissions: number;
  submission_status_counts: Record<string, number>;
  zombie_reviewing_count: number;
  active_reviewing_count: number;
  pending_teacher_submissions: number;
  pending_teacher_sets: number;
  total_review_reports: number;
  degraded_reports_count: number;
  guardrail_triggered_count: number;
  avg_ai_score?: number | null;
  avg_final_score?: number | null;
  daily_trend: AdminDailySubmissionPoint[];
  health: AdminSystemHealthDTO;
}

export interface AdminZombieRecoveryResponse {
  recovered_count: number;
  recovered_submission_ids: string[];
  message: string;
}

export interface AdminSandboxCleanupResponse {
  removed_containers_count: number;
  removed_container_ids: string[];
  removed_runtime_dirs_count: number;
  freed_bytes: number;
  message: string;
}

export interface TeacherBatchApproveRequest {
  submission_ids: string[];
  teacher_comment?: string;
}

export interface TeacherBatchApproveSkippedItem {
  submission_id: string;
  reason: string;
}

export interface TeacherBatchApproveResponse {
  approved_count: number;
  skipped_count: number;
  approved_ids: string[];
  skipped_items: TeacherBatchApproveSkippedItem[];
}

export interface TeacherVerifyCasesRequest {
  language: AssignmentLanguage;
  entry_signature?: EntrySignatureSpec | Record<string, never> | null;
  reference_solution: string;
  test_cases_config: SandboxTestCaseSpec[];
}

export interface TeacherVerifyCasesResponse {
  language: AssignmentLanguage;
  static_check: StaticAnalysisResult;
  sandbox_result?: SandboxRunResult | null;
  short_circuited: boolean;
  signature_gated: boolean;
  all_passed: boolean;
  passed_count: number;
  total_count: number;
  duration_ms: number;
}

// ============================================================================
// 5. 班级管理、教师私有题库、作业组卷与套题整组核验契约
// ============================================================================

export interface ClassCreateRequest {
  name: string;
  class_code?: string | null;
  description?: string;
}

export interface ClassUpdateRequest {
  name: string;
  class_code?: string | null;
  description?: string;
}

export interface ClassStudentItemDTO {
  student_id: string;
  username: string;
  display_name: string;
  student_no?: string | null;
  joined_at: string;
}

export interface ClassAssignedSetSummaryDTO {
  set_id: string;
  title: string;
  deadline?: string | null;
  is_published: boolean;
  item_count: number;
  total_students: number;
  submitted_count: number;
  pending_teacher_count: number;
  correct_count: number;
  assigned_at: string;
}

export interface ClassListItemResponse {
  id: string;
  teacher_id: string;
  name: string;
  class_code: string;
  description: string;
  student_count: number;
  set_count: number;
  created_at: string;
  updated_at: string;
}

export interface ClassDetailResponse extends ClassListItemResponse {
  students: ClassStudentItemDTO[];
  assigned_sets: ClassAssignedSetSummaryDTO[];
}

export interface ClassStudentBatchAddRequest {
  students: StudentImportItem[];
}

export interface ClassStudentBatchAddResponse {
  created_accounts_count: number;
  added_to_class_count: number;
  already_in_class_count: number;
  invalid_count: number;
  created_student_nos: string[];
  added_student_nos: string[];
  already_in_class_nos: string[];
  invalid_items: StudentImportInvalidItem[];
}

export interface ClassAddStudentIdsRequest {
  student_ids: string[];
}

export interface AvailableStudentDTO {
  id: string;
  username: string;
  display_name: string;
  student_no?: string | null;
}

export interface ClassStudentResetPasswordResponse {
  student_id: string;
  username: string;
  display_name: string;
  reset_password_hint: string;
  message: string;
}

export interface BankProblemListItemResponse {
  id: string;
  teacher_id: string;
  title: string;
  language: AssignmentLanguage;
  entry_signature: EntrySignatureSpec | Record<string, never>;
  ai_pass_threshold: number;
  max_score: number;
  policy_level: AssignmentPolicyLevel;
  bank_status: BankProblemStatus;
  public_case_count: number;
  hidden_case_count: number;
  used_in_sets_count: number;
  created_at: string;
  updated_at: string;
}

export interface BankProblemDetailResponse {
  id: string;
  teacher_id: string;
  title: string;
  description_md: string;
  language: AssignmentLanguage;
  starter_code: string;
  reference_solution?: string | null;
  entry_signature: EntrySignatureSpec | Record<string, never>;
  rubric_config: RubricDimensionSpec[];
  test_cases_config: SandboxTestCaseSpec[];
  ai_pass_threshold: number;
  max_score: number;
  policy_level: AssignmentPolicyLevel;
  bank_status: BankProblemStatus;
  used_in_sets_count: number;
  created_at: string;
  updated_at: string;
}

export interface BankProblemUpsertRequest {
  title: string;
  description_md: string;
  language: AssignmentLanguage;
  starter_code: string;
  reference_solution?: string | null;
  entry_signature?: EntrySignatureSpec | Record<string, never> | null;
  rubric_config: RubricDimensionSpec[];
  test_cases_config: SandboxTestCaseSpec[];
  ai_pass_threshold: number;
  max_score: number;
  policy_level: AssignmentPolicyLevel;
  bank_status: BankProblemStatus;
}

export interface SetClassBriefDTO {
  id: string;
  name: string;
  class_code: string;
}

export interface SetItemInputDTO {
  source_problem_id: string;
  weight_percent: number;
  sort_order: number;
}

export interface SetItemWeightPatchDTO {
  set_item_id?: string | null;
  source_problem_id?: string | null;
  weight_percent: number;
  sort_order: number;
}

export interface AssignmentSetCreateRequest {
  title: string;
  description_md?: string;
  deadline?: string | null;
  is_published: boolean;
  class_ids: string[];
  items: SetItemInputDTO[];
}

export interface AssignmentSetUpdateRequest {
  title: string;
  description_md?: string;
  deadline?: string | null;
  is_published: boolean;
  class_ids: string[];
  items?: SetItemWeightPatchDTO[] | null;
}

export interface TeacherSetItemDetailDTO {
  id: string;
  assignment_id: string;
  source_problem_id?: string | null;
  title: string;
  language: AssignmentLanguage;
  entry_signature: EntrySignatureSpec | Record<string, never>;
  weight_percent: number;
  sort_order: number;
  ai_pass_threshold: number;
  max_score: number;
  public_case_count: number;
  hidden_case_count: number;
}

export interface TeacherSetItemPassRateDTO {
  assignment_id: string;
  title: string;
  sort_order: number;
  weight_percent: number;
  passed_count: number;
  attempted_count: number;
  total_students: number;
  pass_rate: number;
}

export interface TeacherSetListItemResponse {
  id: string;
  teacher_id: string;
  title: string;
  description_md: string;
  deadline?: string | null;
  is_published: boolean;
  classes: SetClassBriefDTO[];
  item_count: number;
  total_students: number;
  submitted_count: number;
  pending_teacher_count: number;
  correct_count: number;
  highest_pass_rate_item?: TeacherSetItemPassRateDTO | null;
  lowest_pass_rate_item?: TeacherSetItemPassRateDTO | null;
  created_at: string;
  updated_at: string;
}

export interface TeacherSetDetailResponse {
  id: string;
  teacher_id: string;
  title: string;
  description_md: string;
  deadline?: string | null;
  is_published: boolean;
  classes: SetClassBriefDTO[];
  items: TeacherSetItemDetailDTO[];
  has_student_submissions: boolean;
  created_at: string;
  updated_at: string;
}

export interface StudentSetListItemResponse {
  id: string;
  title: string;
  description_md: string;
  teacher_display_name: string;
  classes: SetClassBriefDTO[];
  deadline?: string | null;
  is_deadline_passed: boolean;
  item_count: number;
  ai_passed_count: number;
  status: SetSubmissionStatus;
  current_ai_weighted_score: number;
  final_weighted_score?: number | null;
  can_submit: boolean;
  submitted_at?: string | null;
  reviewed_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface StudentSetItemProgressDTO {
  set_item_id: string;
  assignment_id: string;
  title: string;
  language: AssignmentLanguage;
  entry_signature: EntrySignatureSpec | Record<string, never>;
  weight_percent: number;
  sort_order: number;
  ai_pass_threshold: number;
  max_score: number;
  is_ai_passed: boolean;
  needs_revision: boolean;
  best_submission_id?: string | null;
  best_version_no?: number | null;
  best_ai_score?: number | null;
  weighted_ai_score: number;
  final_score?: number | null;
  weighted_final_score?: number | null;
  latest_status: StudentAssignmentViewStatus;
  latest_ai_score?: number | null;
  attempt_count: number;
}

export interface StudentSetDetailResponse {
  id: string;
  title: string;
  description_md: string;
  teacher_display_name: string;
  classes: SetClassBriefDTO[];
  deadline?: string | null;
  is_deadline_passed: boolean;
  status: SetSubmissionStatus;
  attempt_count: number;
  item_count: number;
  ai_passed_count: number;
  current_ai_weighted_score: number;
  submitted_ai_weighted_score?: number | null;
  final_weighted_score?: number | null;
  can_submit: boolean;
  missing_requirements: string[];
  teacher_comment: string;
  submitted_at?: string | null;
  reviewed_at?: string | null;
  items: StudentSetItemProgressDTO[];
}

export interface StudentSetSubmitResponse {
  set_submission_id: string;
  set_id: string;
  status: SetSubmissionStatus;
  attempt_count: number;
  ai_weighted_score: number;
  submitted_at: string;
  message: string;
}

export interface TeacherSetStatsItemHeaderDTO {
  set_item_id: string;
  assignment_id: string;
  title: string;
  language: AssignmentLanguage;
  weight_percent: number;
  ai_pass_threshold: number;
  max_score: number;
  passed_count?: number;
  attempted_count?: number;
  pass_rate?: number;
}

export interface TeacherSetStudentItemScoreDTO {
  assignment_id: string;
  is_ai_passed: boolean;
  best_ai_score?: number | null;
  final_score?: number | null;
  weighted_score: number;
  latest_status: StudentAssignmentViewStatus;
  latest_submission_id?: string | null;
  best_submission_id?: string | null;
}

export interface TeacherSetTopFailedCaseDTO {
  assignment_id: string;
  assignment_title: string;
  case_id: string;
  name?: string | null;
  is_public: boolean;
  fail_count: number;
  evaluated_count: number;
  fail_rate: number;
}

export interface TeacherSetRubricWeaknessDTO {
  assignment_id: string;
  assignment_title: string;
  item_id: string;
  title: string;
  avg_score: number;
  max_score: number;
  avg_rate: number;
  sample_count: number;
}

export interface TeacherSetStudentRowDTO {
  student_id: string;
  display_name: string;
  student_no?: string | null;
  class_names: string[];
  set_submission_id?: string | null;
  status: SetSubmissionStatus;
  ai_passed_count: number;
  item_count: number;
  ai_weighted_score: number;
  final_weighted_score?: number | null;
  submitted_at?: string | null;
  reviewed_at?: string | null;
  item_scores: TeacherSetStudentItemScoreDTO[];
}

export interface TeacherSetStatsResponse {
  set_id: string;
  title: string;
  deadline?: string | null;
  is_published: boolean;
  classes: SetClassBriefDTO[];
  selected_class_id?: string | null;
  items: TeacherSetStatsItemHeaderDTO[];
  total_students: number;
  submitted_count: number;
  pending_teacher_count: number;
  correct_count: number;
  returned_count: number;
  in_progress_count: number;
  avg_ai_weighted_score?: number | null;
  avg_final_weighted_score?: number | null;
  highest_pass_rate_item?: TeacherSetItemPassRateDTO | null;
  lowest_pass_rate_item?: TeacherSetItemPassRateDTO | null;
  top_failed_cases?: TeacherSetTopFailedCaseDTO[];
  rubric_weaknesses?: TeacherSetRubricWeaknessDTO[];
  students: TeacherSetStudentRowDTO[];
}

export interface TeacherSetReviewQueueItemDTO {
  set_submission_id: string;
  set_id: string;
  set_title: string;
  student_id: string;
  student_display_name: string;
  student_no?: string | null;
  class_names: string[];
  status: SetSubmissionStatus;
  attempt_count: number;
  item_count: number;
  ai_weighted_score: number;
  final_weighted_score?: number | null;
  teacher_comment: string;
  submitted_at?: string | null;
  reviewed_at?: string | null;
}

export interface TeacherSetReviewQueueResponse {
  total: number;
  page: number;
  page_size: number;
  pending_total_count: number;
  items: TeacherSetReviewQueueItemDTO[];
}

export interface TeacherSetReviewItemDetailDTO {
  set_item_id: string;
  assignment_id: string;
  title: string;
  language: AssignmentLanguage;
  weight_percent: number;
  sort_order: number;
  ai_pass_threshold: number;
  max_score: number;
  submission_id?: string | null;
  version_no?: number | null;
  ai_score: number;
  final_score?: number | null;
  weighted_ai_score: number;
  needs_revision: boolean;
  prev_submission_id?: string | null;
}

export interface TeacherSetReviewDetailResponse {
  set_submission_id: string;
  set_id: string;
  set_title: string;
  student_id: string;
  student_display_name: string;
  student_no?: string | null;
  class_names: string[];
  status: SetSubmissionStatus;
  attempt_count: number;
  ai_weighted_score: number;
  final_weighted_score?: number | null;
  teacher_comment: string;
  submitted_at?: string | null;
  reviewed_at?: string | null;
  items: TeacherSetReviewItemDetailDTO[];
}

export interface TeacherSetReviewItemScoreInput {
  assignment_id: string;
  final_score: number;
}

export interface TeacherSetReviewDecisionRequest {
  decision: TeacherDecision;
  item_scores?: TeacherSetReviewItemScoreInput[];
  revision_assignment_ids?: string[];
  teacher_comment: string;
}

export interface TeacherSetReviewDecisionResponse {
  set_submission_id: string;
  set_id: string;
  student_id: string;
  status: SetSubmissionStatus;
  decision: TeacherDecision;
  ai_weighted_score: number;
  final_weighted_score?: number | null;
  teacher_comment: string;
  reviewed_at: string;
}

// ============================================================================
// 系统管理员（admin）看板、账号管理与系统维护契约
// ============================================================================

export interface AdminUserItemDTO {
  id: string;
  username: string;
  display_name: string;
  student_no?: string | null;
  phone?: string | null;
  role: UserRole;
  created_at: string;
  updated_at: string;
  token_valid_after?: string | null;
}

export interface AdminUserListResponse {
  items: AdminUserItemDTO[];
  total: number;
  page: number;
  page_size: number;
  admin_count: number;
  teacher_count: number;
  student_count: number;
}

export interface AdminUserCreateRequest {
  username: string;
  display_name: string;
  role: UserRole;
  password: string;
  student_no?: string | null;
  phone?: string | null;
}

export interface AdminUserUpdateRequest {
  display_name: string;
  role: UserRole;
  student_no?: string | null;
  phone?: string | null;
}

export interface AdminResetPasswordRequest {
  new_password?: string | null;
}

export interface AdminResetPasswordResponse {
  user_id: string;
  username: string;
  display_name: string;
  temporary_password: string;
  revoked_existing_tokens: boolean;
  message: string;
}

export interface AdminRevokeTokensResponse {
  user_id: string;
  username: string;
  token_valid_after: string;
  message: string;
}

export interface AdminDailySubmissionPoint {
  date: string;
  total_submissions: number;
  passed_submissions: number;
  failed_or_rejected: number;
}

export interface AdminSystemHealthDTO {
  app_env: string;
  database_status: "ok" | "error";
  docker_status: "ok" | "error";
  sandbox_image: string;
  sandbox_image_ready: boolean;
  active_sandbox_containers: number;
  orphan_sandbox_containers: number;
  runtime_dir_path: string;
  runtime_dir_entries: number;
  runtime_dir_bytes: number;
  ruff_available: boolean;
  llm_model: string;
  llm_configured: boolean;
  review_concurrency_limit: number;
  sandbox_concurrency_limit: number;
  zombie_review_timeout_sec: number;
  orphan_container_max_age_sec: number;
}

export interface AdminDashboardResponse {
  generated_at: string;
  total_users: number;
  admin_count: number;
  teacher_count: number;
  student_count: number;
  total_classes: number;
  total_public_assignments: number;
  total_bank_problems: number;
  total_assignment_sets: number;
  total_solution_posts: number;
  total_submissions: number;
  total_set_submissions: number;
  submission_status_counts: Record<string, number>;
  zombie_reviewing_count: number;
  active_reviewing_count: number;
  pending_teacher_submissions: number;
  pending_teacher_sets: number;
  total_review_reports: number;
  degraded_reports_count: number;
  guardrail_triggered_count: number;
  avg_ai_score?: number | null;
  avg_final_score?: number | null;
  daily_trend: AdminDailySubmissionPoint[];
  health: AdminSystemHealthDTO;
}

export interface AdminZombieRecoveryResponse {
  recovered_count: number;
  recovered_submission_ids: string[];
  message: string;
}

export interface AdminSandboxCleanupResponse {
  removed_containers_count: number;
  removed_container_ids: string[];
  removed_runtime_dirs_count: number;
  freed_bytes: number;
  message: string;
}
