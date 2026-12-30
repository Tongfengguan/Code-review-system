import type {
  AdminDashboardResponse,
  AdminResetPasswordRequest,
  AdminResetPasswordResponse,
  AdminRevokeTokensResponse,
  AdminSandboxCleanupResponse,
  AdminUserCreateRequest,
  AdminUserItemDTO,
  AdminUserListResponse,
  AdminUserUpdateRequest,
  AdminZombieRecoveryResponse,
  AssignmentCreateRequest,
  AssignmentLanguage,
  AssignmentListItemResponse,
  AssignmentSetCreateRequest,
  AssignmentSetUpdateRequest,
  AssignmentUpdateRequest,
  AvailableStudentDTO,
  BankProblemDetailResponse,
  BankProblemListItemResponse,
  BankProblemStatus,
  BankProblemUpsertRequest,
  ChangePasswordRequest,
  ChangePasswordResponse,
  ClassAddStudentIdsRequest,
  ClassCreateRequest,
  ClassDetailResponse,
  ClassListItemResponse,
  ClassStudentBatchAddRequest,
  ClassStudentBatchAddResponse,
  ClassStudentResetPasswordResponse,
  ClassUpdateRequest,
  DryRunRequest,
  DryRunResponse,
  LeaderboardResponse,
  LoginRequest,
  ProfileOverviewResponse,
  ProfileProblemListResponse,
  ProfileProblemScope,
  ProfileSubmissionListResponse,
  PublicProblemListResponse,
  PublicProblemSortBy,
  PublicProblemStatusFilter,
  SetSubmissionStatus,
  SolutionListResponse,
  SolutionPostCreateRequest,
  SolutionPostItemResponse,
  SolutionPostUpdateRequest,
  StudentAssignmentDetailResponse,
  StudentBatchImportRequest,
  StudentBatchImportResponse,
  StudentCustomRunRequest,
  StudentCustomRunResponse,
  StudentReviewReportDetailResponse,
  StudentSetDetailResponse,
  StudentSetListItemResponse,
  StudentSetSubmitResponse,
  SubmissionDiffResponse,
  SubmissionHistoryItemResponse,
  SubmissionStatus,
  TeacherAssignmentDetailResponse,
  TeacherAssignmentStatsResponse,
  TeacherBatchApproveRequest,
  TeacherBatchApproveResponse,
  TeacherCustomRunRequest,
  TeacherCustomRunResponse,
  TeacherRegisterRequest,
  TeacherReviewDecisionRequest,
  TeacherReviewDecisionResponse,
  TeacherReviewQueueResponse,
  TeacherReviewReportDetailResponse,
  TeacherSetDetailResponse,
  TeacherSetListItemResponse,
  TeacherSetReviewDecisionRequest,
  TeacherSetReviewDecisionResponse,
  TeacherSetReviewDetailResponse,
  TeacherSetReviewQueueResponse,
  TeacherSetStatsResponse,
  TeacherVerifyCasesRequest,
  TeacherVerifyCasesResponse,
  TokenResponse,
  UserProfileResponse,
  UserRole,
  ZipTestCaseParseResponse,
} from "@/types/api";
import {
  httpDelete,
  httpGet,
  httpGetBlob,
  httpPost,
  httpPostFormData,
  httpPut,
} from "@/api/http";

/** 接口 1: POST /api/v1/auth/login */
export function loginApi(payload: LoginRequest): Promise<TokenResponse> {
  return httpPost<TokenResponse, LoginRequest>("/api/v1/auth/login", payload);
}

/** 教师注册：POST /api/v1/auth/register/teacher */
export function registerTeacherApi(
  payload: TeacherRegisterRequest
): Promise<TokenResponse> {
  return httpPost<TokenResponse, TeacherRegisterRequest>(
    "/api/v1/auth/register/teacher",
    payload
  );
}

/** 教师一键批量导入学生账号：POST /api/v1/teacher/students/import */
export function batchImportStudentsApi(
  payload: StudentBatchImportRequest
): Promise<StudentBatchImportResponse> {
  return httpPost<StudentBatchImportResponse, StudentBatchImportRequest>(
    "/api/v1/teacher/students/import",
    payload
  );
}

/** 接口 2: GET /api/v1/auth/me（恢复会话时跳过全局 401 重复重定向） */
export function getMeApi(): Promise<UserProfileResponse> {
  return httpGet<UserProfileResponse>("/api/v1/auth/me", undefined, undefined, {
    skipUnauthorizedRedirect: true,
  });
}

/** 已登录用户自助修改密码：POST /api/v1/auth/change-password */
export function changePasswordApi(
  payload: ChangePasswordRequest
): Promise<ChangePasswordResponse> {
  return httpPost<ChangePasswordResponse, ChangePasswordRequest>(
    "/api/v1/auth/change-password",
    payload
  );
}

/** 接口 3: GET /api/v1/assignments */
export function listAssignmentsApi(): Promise<AssignmentListItemResponse[]> {
  return httpGet<AssignmentListItemResponse[]>("/api/v1/assignments");
}

/** 接口 4 (学生视角): GET /api/v1/assignments/{id} */
export function getStudentAssignmentDetailApi(
  assignmentId: string
): Promise<StudentAssignmentDetailResponse> {
  return httpGet<StudentAssignmentDetailResponse>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}`
  );
}

/** 接口 4 (教师视角): GET /api/v1/assignments/{id} */
export function getTeacherAssignmentDetailApi(
  assignmentId: string
): Promise<TeacherAssignmentDetailResponse> {
  return httpGet<TeacherAssignmentDetailResponse>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}`
  );
}

/** 接口 5: GET /api/v1/assignments/{id}/leaderboard */
export function getAssignmentLeaderboardApi(
  assignmentId: string
): Promise<LeaderboardResponse> {
  return httpGet<LeaderboardResponse>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}/leaderboard`
  );
}

/** 接口 6: POST /api/v1/teacher/assignments */
export function createTeacherAssignmentApi(
  payload: AssignmentCreateRequest
): Promise<TeacherAssignmentDetailResponse> {
  return httpPost<TeacherAssignmentDetailResponse, AssignmentCreateRequest>(
    "/api/v1/teacher/assignments",
    payload
  );
}

/** 接口 7: PUT /api/v1/teacher/assignments/{id} */
export function updateTeacherAssignmentApi(
  assignmentId: string,
  payload: AssignmentUpdateRequest
): Promise<TeacherAssignmentDetailResponse> {
  return httpPut<TeacherAssignmentDetailResponse, AssignmentUpdateRequest>(
    `/api/v1/teacher/assignments/${encodeURIComponent(assignmentId)}`,
    payload
  );
}

/** 接口 8: GET /api/v1/teacher/assignments/{id}/stats */
export function getTeacherAssignmentStatsApi(
  assignmentId: string,
  query?: { class_id?: string; status?: string; keyword?: string }
): Promise<TeacherAssignmentStatsResponse> {
  return httpGet<TeacherAssignmentStatsResponse>(
    `/api/v1/teacher/assignments/${encodeURIComponent(assignmentId)}/stats`,
    query
  );
}

/** 教师出题阶段参考答案 (std) 一键验题：POST /api/v1/teacher/assignments/verify-cases */
export function verifyTeacherCasesApi(
  payload: TeacherVerifyCasesRequest
): Promise<TeacherVerifyCasesResponse> {
  return httpPost<TeacherVerifyCasesResponse, TeacherVerifyCasesRequest>(
    "/api/v1/teacher/assignments/verify-cases",
    payload
  );
}

/** 接口 9: POST /api/v1/assignments/{id}/dry-run */
export function dryRunAssignmentApi(
  assignmentId: string,
  payload: DryRunRequest,
  signal?: AbortSignal
): Promise<DryRunResponse> {
  return httpPost<DryRunResponse, DryRunRequest>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}/dry-run`,
    payload,
    signal
  );
}

/** 学生端自定义输入沙箱自测（0 AI）：POST /api/v1/assignments/{id}/custom-run */
export function customRunAssignmentApi(
  assignmentId: string,
  payload: StudentCustomRunRequest
): Promise<StudentCustomRunResponse> {
  return httpPost<StudentCustomRunResponse, StudentCustomRunRequest>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}/custom-run`,
    payload
  );
}

/** 接口 11: GET /api/v1/assignments/{id}/submissions/mine */
export function listMySubmissionsApi(
  assignmentId: string
): Promise<SubmissionHistoryItemResponse[]> {
  return httpGet<SubmissionHistoryItemResponse[]>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}/submissions/mine`
  );
}

/** 接口 12: GET /api/v1/submissions/diff */
export function getSubmissionDiffApi(
  baseId: string,
  targetId: string
): Promise<SubmissionDiffResponse> {
  return httpGet<SubmissionDiffResponse>("/api/v1/submissions/diff", {
    base_id: baseId,
    target_id: targetId,
  });
}

/** 接口 13 (学生视角): GET /api/v1/submissions/{id}/report */
export function getStudentSubmissionReportApi(
  submissionId: string
): Promise<StudentReviewReportDetailResponse> {
  return httpGet<StudentReviewReportDetailResponse>(
    `/api/v1/submissions/${encodeURIComponent(submissionId)}/report`
  );
}

/** 接口 13 (教师视角): GET /api/v1/submissions/{id}/report */
export function getTeacherSubmissionReportApi(
  submissionId: string,
  signal?: AbortSignal
): Promise<TeacherReviewReportDetailResponse> {
  return httpGet<TeacherReviewReportDetailResponse>(
    `/api/v1/submissions/${encodeURIComponent(submissionId)}/report`,
    undefined,
    signal
  );
}

/** 接口 14: GET /api/v1/teacher/reviews/queue */
export function getTeacherReviewQueueApi(query?: {
  assignment_id?: string;
  class_id?: string;
  status?: SubmissionStatus;
  page?: number;
  page_size?: number;
}): Promise<TeacherReviewQueueResponse> {
  return httpGet<TeacherReviewQueueResponse>("/api/v1/teacher/reviews/queue", query);
}

/** 教师批量终审通过：POST /api/v1/teacher/reviews/batch-approve */
export function batchApproveTeacherReviewsApi(
  payload: TeacherBatchApproveRequest
): Promise<TeacherBatchApproveResponse> {
  return httpPost<TeacherBatchApproveResponse, TeacherBatchApproveRequest>(
    "/api/v1/teacher/reviews/batch-approve",
    payload
  );
}

/** 接口 15: POST /api/v1/teacher/reviews/{submission_id} */
export function submitTeacherReviewDecisionApi(
  submissionId: string,
  payload: TeacherReviewDecisionRequest
): Promise<TeacherReviewDecisionResponse> {
  return httpPost<TeacherReviewDecisionResponse, TeacherReviewDecisionRequest>(
    `/api/v1/teacher/reviews/${encodeURIComponent(submissionId)}`,
    payload
  );
}

/** 教师端自定义样例运行学生代码：POST /api/v1/teacher/reviews/{submission_id}/run */
export function runTeacherCustomSubmissionApi(
  submissionId: string,
  payload: TeacherCustomRunRequest
): Promise<TeacherCustomRunResponse> {
  return httpPost<TeacherCustomRunResponse, TeacherCustomRunRequest>(
    `/api/v1/teacher/reviews/${encodeURIComponent(submissionId)}/run`,
    payload
  );
}

/** 教师端下载标准测试样例 .zip 模板（1.in/1.out ~ 6.in/6.out） */
export function downloadTeacherTestcasesTemplateZipApi(
  language: AssignmentLanguage
): Promise<Blob> {
  return httpGetBlob("/api/v1/teacher/assignments/testcases-template-zip", {
    language,
  });
}

/** 教师端上传 .zip 压缩包一键解析隐藏测试样例 */
export function parseTeacherTestcasesZipApi(
  file: File,
  language: AssignmentLanguage,
  existingCaseIds: string[] = []
): Promise<ZipTestCaseParseResponse> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("language", language);
  formData.append("existing_case_ids", existingCaseIds.join(","));
  return httpPostFormData<ZipTestCaseParseResponse>(
    "/api/v1/teacher/assignments/parse-testcases-zip",
    formData
  );
}

/** 题解区：获取作业题解列表 */
export function listAssignmentSolutionsApi(assignmentId: string): Promise<SolutionListResponse> {
  return httpGet<SolutionListResponse>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}/solutions`
  );
}

/** 题解区：发布题解 */
export function createAssignmentSolutionApi(
  assignmentId: string,
  payload: SolutionPostCreateRequest
): Promise<SolutionPostItemResponse> {
  return httpPost<SolutionPostItemResponse, SolutionPostCreateRequest>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}/solutions`,
    payload
  );
}

/** 题解区：编辑本人题解 */
export function updateAssignmentSolutionApi(
  assignmentId: string,
  postId: string,
  payload: SolutionPostUpdateRequest
): Promise<SolutionPostItemResponse> {
  return httpPut<SolutionPostItemResponse, SolutionPostUpdateRequest>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}/solutions/${encodeURIComponent(postId)}`,
    payload
  );
}

/** 题解区：删除题解 */
export function deleteAssignmentSolutionApi(assignmentId: string, postId: string): Promise<void> {
  return httpDelete<void>(
    `/api/v1/assignments/${encodeURIComponent(assignmentId)}/solutions/${encodeURIComponent(postId)}`
  );
}

/** 公开题目列表：GET /api/v1/problems/public */
export function listPublicProblemsApi(query?: {
  keyword?: string;
  language?: AssignmentLanguage | "";
  status?: PublicProblemStatusFilter;
  sort_by?: PublicProblemSortBy;
  page?: number;
  page_size?: number;
}): Promise<PublicProblemListResponse> {
  return httpGet<PublicProblemListResponse>("/api/v1/problems/public", query);
}

/** 个人中心总览：GET /api/v1/profile/overview */
export function getProfileOverviewApi(): Promise<ProfileOverviewResponse> {
  return httpGet<ProfileOverviewResponse>("/api/v1/profile/overview");
}

/** 个人中心「我的题目」：GET /api/v1/profile/problems */
export function listProfileProblemsApi(query?: {
  scope?: ProfileProblemScope;
  language?: AssignmentLanguage | "";
  keyword?: string;
}): Promise<ProfileProblemListResponse> {
  return httpGet<ProfileProblemListResponse>("/api/v1/profile/problems", query);
}

/** 个人中心全局「提交记录」：GET /api/v1/profile/submissions */
export function listProfileSubmissionsApi(query?: {
  keyword?: string;
  status?: SubmissionStatus | "";
  language?: AssignmentLanguage | "";
  page?: number;
  page_size?: number;
}): Promise<ProfileSubmissionListResponse> {
  return httpGet<ProfileSubmissionListResponse>("/api/v1/profile/submissions", query);
}

// ============================================================================
// 班级管理 API（教师端）
// ============================================================================

export function listTeacherClassesApi(): Promise<ClassListItemResponse[]> {
  return httpGet<ClassListItemResponse[]>("/api/v1/teacher/classes");
}

export function createTeacherClassApi(
  payload: ClassCreateRequest
): Promise<ClassListItemResponse> {
  return httpPost<ClassListItemResponse, ClassCreateRequest>("/api/v1/teacher/classes", payload);
}

export function getTeacherClassDetailApi(classId: string): Promise<ClassDetailResponse> {
  return httpGet<ClassDetailResponse>(`/api/v1/teacher/classes/${encodeURIComponent(classId)}`);
}

export function updateTeacherClassApi(
  classId: string,
  payload: ClassUpdateRequest
): Promise<ClassListItemResponse> {
  return httpPut<ClassListItemResponse, ClassUpdateRequest>(
    `/api/v1/teacher/classes/${encodeURIComponent(classId)}`,
    payload
  );
}

export function deleteTeacherClassApi(classId: string): Promise<void> {
  return httpDelete<void>(`/api/v1/teacher/classes/${encodeURIComponent(classId)}`);
}

export function batchAddStudentsToClassApi(
  classId: string,
  payload: ClassStudentBatchAddRequest
): Promise<ClassStudentBatchAddResponse> {
  return httpPost<ClassStudentBatchAddResponse, ClassStudentBatchAddRequest>(
    `/api/v1/teacher/classes/${encodeURIComponent(classId)}/students`,
    payload
  );
}

export function addStudentIdsToClassApi(
  classId: string,
  payload: ClassAddStudentIdsRequest
): Promise<ClassStudentBatchAddResponse> {
  return httpPost<ClassStudentBatchAddResponse, ClassAddStudentIdsRequest>(
    `/api/v1/teacher/classes/${encodeURIComponent(classId)}/students/by-ids`,
    payload
  );
}

export function removeStudentFromClassApi(classId: string, studentId: string): Promise<void> {
  return httpDelete<void>(
    `/api/v1/teacher/classes/${encodeURIComponent(classId)}/students/${encodeURIComponent(studentId)}`
  );
}

export function resetClassStudentPasswordApi(
  classId: string,
  studentId: string
): Promise<ClassStudentResetPasswordResponse> {
  return httpPost<ClassStudentResetPasswordResponse, Record<string, never>>(
    `/api/v1/teacher/classes/${encodeURIComponent(classId)}/students/${encodeURIComponent(studentId)}/reset-password`,
    {}
  );
}

export function listAvailableStudentsForClassApi(
  classId: string,
  query?: { keyword?: string; limit?: number },
  signal?: AbortSignal
): Promise<AvailableStudentDTO[]> {
  return httpGet<AvailableStudentDTO[]>(
    `/api/v1/teacher/classes/${encodeURIComponent(classId)}/available-students`,
    query,
    signal
  );
}

// ============================================================================
// 教师私有题库 API（仅教师可见，学生不可见）
// ============================================================================

export function listTeacherBankProblemsApi(query?: {
  bank_status?: BankProblemStatus | "all" | "";
  language?: AssignmentLanguage | "";
  keyword?: string;
}): Promise<BankProblemListItemResponse[]> {
  return httpGet<BankProblemListItemResponse[]>("/api/v1/teacher/bank", query);
}

export function createTeacherBankProblemApi(
  payload: BankProblemUpsertRequest
): Promise<BankProblemDetailResponse> {
  return httpPost<BankProblemDetailResponse, BankProblemUpsertRequest>(
    "/api/v1/teacher/bank",
    payload
  );
}

export function getTeacherBankProblemDetailApi(
  problemId: string
): Promise<BankProblemDetailResponse> {
  return httpGet<BankProblemDetailResponse>(
    `/api/v1/teacher/bank/${encodeURIComponent(problemId)}`
  );
}

export function updateTeacherBankProblemApi(
  problemId: string,
  payload: BankProblemUpsertRequest
): Promise<BankProblemDetailResponse> {
  return httpPut<BankProblemDetailResponse, BankProblemUpsertRequest>(
    `/api/v1/teacher/bank/${encodeURIComponent(problemId)}`,
    payload
  );
}

export function deleteTeacherBankProblemApi(problemId: string): Promise<void> {
  return httpDelete<void>(`/api/v1/teacher/bank/${encodeURIComponent(problemId)}`);
}

export function cloneTeacherBankProblemApi(problemId: string): Promise<BankProblemDetailResponse> {
  return httpPost<BankProblemDetailResponse, Record<string, never>>(
    `/api/v1/teacher/bank/${encodeURIComponent(problemId)}/clone`,
    {}
  );
}

export function publishTeacherBankProblemToPublicApi(
  problemId: string
): Promise<TeacherAssignmentDetailResponse> {
  return httpPost<TeacherAssignmentDetailResponse, Record<string, never>>(
    `/api/v1/teacher/bank/${encodeURIComponent(problemId)}/publish-public`,
    {}
  );
}

// ============================================================================
// 作业组卷 / 套题管理与分班学情 API（教师端）
// ============================================================================

export function listTeacherSetsApi(query?: {
  class_id?: string;
  is_published?: boolean;
  keyword?: string;
}): Promise<TeacherSetListItemResponse[]> {
  return httpGet<TeacherSetListItemResponse[]>("/api/v1/teacher/sets", query);
}

export function createTeacherSetApi(
  payload: AssignmentSetCreateRequest
): Promise<TeacherSetDetailResponse> {
  return httpPost<TeacherSetDetailResponse, AssignmentSetCreateRequest>(
    "/api/v1/teacher/sets",
    payload
  );
}

export function getTeacherSetDetailApi(setId: string): Promise<TeacherSetDetailResponse> {
  return httpGet<TeacherSetDetailResponse>(`/api/v1/teacher/sets/${encodeURIComponent(setId)}`);
}

export function updateTeacherSetApi(
  setId: string,
  payload: AssignmentSetUpdateRequest
): Promise<TeacherSetDetailResponse> {
  return httpPut<TeacherSetDetailResponse, AssignmentSetUpdateRequest>(
    `/api/v1/teacher/sets/${encodeURIComponent(setId)}`,
    payload
  );
}

export function deleteTeacherSetApi(setId: string): Promise<void> {
  return httpDelete<void>(`/api/v1/teacher/sets/${encodeURIComponent(setId)}`);
}

export function getTeacherSetStatsApi(
  setId: string,
  query?: { class_id?: string; status?: string; keyword?: string }
): Promise<TeacherSetStatsResponse> {
  return httpGet<TeacherSetStatsResponse>(
    `/api/v1/teacher/sets/${encodeURIComponent(setId)}/stats`,
    query
  );
}

// ============================================================================
// 教师端套题整组核验台 API
// ============================================================================

export function getTeacherSetReviewQueueApi(query?: {
  class_id?: string;
  set_id?: string;
  status?: SetSubmissionStatus | "reviewed" | "all";
  page?: number;
  page_size?: number;
}): Promise<TeacherSetReviewQueueResponse> {
  return httpGet<TeacherSetReviewQueueResponse>("/api/v1/teacher/set-reviews/queue", query);
}

export function getTeacherSetReviewDetailApi(
  setSubmissionId: string
): Promise<TeacherSetReviewDetailResponse> {
  return httpGet<TeacherSetReviewDetailResponse>(
    `/api/v1/teacher/set-reviews/${encodeURIComponent(setSubmissionId)}`
  );
}

export function submitTeacherSetReviewDecisionApi(
  setSubmissionId: string,
  payload: TeacherSetReviewDecisionRequest
): Promise<TeacherSetReviewDecisionResponse> {
  return httpPost<TeacherSetReviewDecisionResponse, TeacherSetReviewDecisionRequest>(
    `/api/v1/teacher/set-reviews/${encodeURIComponent(setSubmissionId)}`,
    payload
  );
}

// ============================================================================
// 学生端班级作业套题与整组提交 API
// ============================================================================

export function listStudentSetsApi(): Promise<StudentSetListItemResponse[]> {
  return httpGet<StudentSetListItemResponse[]>("/api/v1/sets");
}

export function getStudentSetDetailApi(setId: string): Promise<StudentSetDetailResponse> {
  return httpGet<StudentSetDetailResponse>(`/api/v1/sets/${encodeURIComponent(setId)}`);
}

export function submitStudentSetApi(setId: string): Promise<StudentSetSubmitResponse> {
  return httpPost<StudentSetSubmitResponse, Record<string, never>>(
    `/api/v1/sets/${encodeURIComponent(setId)}/submit`,
    {}
  );
}

// ============================================================================
// 系统管理员（admin）看板、账号管理与运维维护 API
// ============================================================================

export function getAdminDashboardApi(): Promise<AdminDashboardResponse> {
  return httpGet<AdminDashboardResponse>("/api/v1/admin/dashboard");
}

export function listAdminUsersApi(
  query?: {
    role?: UserRole | "";
    keyword?: string;
    page?: number;
    page_size?: number;
  },
  signal?: AbortSignal
): Promise<AdminUserListResponse> {
  return httpGet<AdminUserListResponse>("/api/v1/admin/users", query, signal);
}

export function createAdminUserApi(
  payload: AdminUserCreateRequest
): Promise<AdminUserItemDTO> {
  return httpPost<AdminUserItemDTO, AdminUserCreateRequest>("/api/v1/admin/users", payload);
}

export function updateAdminUserApi(
  userId: string,
  payload: AdminUserUpdateRequest
): Promise<AdminUserItemDTO> {
  return httpPut<AdminUserItemDTO, AdminUserUpdateRequest>(
    `/api/v1/admin/users/${encodeURIComponent(userId)}`,
    payload
  );
}

export function resetAdminUserPasswordApi(
  userId: string,
  payload: AdminResetPasswordRequest = {}
): Promise<AdminResetPasswordResponse> {
  return httpPost<AdminResetPasswordResponse, AdminResetPasswordRequest>(
    `/api/v1/admin/users/${encodeURIComponent(userId)}/reset-password`,
    payload
  );
}

export function revokeAdminUserTokensApi(
  userId: string
): Promise<AdminRevokeTokensResponse> {
  return httpPost<AdminRevokeTokensResponse, Record<string, never>>(
    `/api/v1/admin/users/${encodeURIComponent(userId)}/revoke-tokens`,
    {}
  );
}

export function deleteAdminUserApi(userId: string): Promise<void> {
  return httpDelete<void>(`/api/v1/admin/users/${encodeURIComponent(userId)}`);
}

export function triggerAdminRecoverZombiesApi(): Promise<AdminZombieRecoveryResponse> {
  return httpPost<AdminZombieRecoveryResponse, Record<string, never>>(
    "/api/v1/admin/maintenance/recover-zombies",
    {}
  );
}

export function triggerAdminCleanupSandboxApi(): Promise<AdminSandboxCleanupResponse> {
  return httpPost<AdminSandboxCleanupResponse, Record<string, never>>(
    "/api/v1/admin/maintenance/cleanup-sandbox",
    {}
  );
}
