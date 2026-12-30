<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import type {
  AvailableStudentDTO,
  ClassDetailResponse,
  ClassListItemResponse,
} from "@/types/api";
import {
  addStudentIdsToClassApi,
  createTeacherClassApi,
  deleteTeacherClassApi,
  getTeacherClassDetailApi,
  listAvailableStudentsForClassApi,
  listTeacherClassesApi,
  removeStudentFromClassApi,
  resetClassStudentPasswordApi,
  updateTeacherClassApi,
} from "@/api/endpoints";
import { isAbortError } from "@/api/sseClient";
import { useDebouncedWatch } from "@/composables/useDebouncedWatch";
import { getApiErrorMessage } from "@/utils/browser";
import { formatDateTime, formatShortDateTime } from "@/utils/format";
import TeacherTopbar from "@/components/teacher/TeacherTopbar.vue";
import StudentImportDialog from "@/components/teacher/StudentImportDialog.vue";
import SetComposeDrawer from "@/components/teacher/SetComposeDrawer.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import AppIcon from "@/components/AppIcon.vue";

const router = useRouter();

const loadingList = ref<boolean>(false);
const listError = ref<string>("");
const classes = ref<ClassListItemResponse[]>([]);
const selectedClassId = ref<string | null>(null);

const loadingDetail = ref<boolean>(false);
const detailError = ref<string>("");
const classDetail = ref<ClassDetailResponse | null>(null);
const activeDetailTab = ref<"students" | "sets">("students");
const studentSearch = ref<string>("");

// 新建 / 编辑班级弹窗
const classDialogOpen = ref<boolean>(false);
const editingClassId = ref<string | null>(null);
const classFormName = ref<string>("");
const classFormCode = ref<string>("");
const classFormDesc = ref<string>("");
const savingClass = ref<boolean>(false);

// 班级内一键导入学生弹窗
const classImportOpen = ref<boolean>(false);

// 从已有学生勾选入班弹窗
const addExistingOpen = ref<boolean>(false);
const availableSearch = ref<string>("");
const loadingAvailable = ref<boolean>(false);
const availableStudents = ref<AvailableStudentDTO[]>([]);
const pickedStudentIds = ref<string[]>([]);
const addingExisting = ref<boolean>(false);
const removingStudentId = ref<string | null>(null);
const resettingPwdStudentId = ref<string | null>(null);
let availableFetchSeq = 0;
let availableAbortCtrl: AbortController | null = null;

// 客户端实时二次过滤，确保输入瞬间即可筛选且绝不被乱序响应回写
const filteredAvailableStudents = computed<AvailableStudentDTO[]>(() => {
  const kw = availableSearch.value.trim().toLowerCase();
  if (!kw) return availableStudents.value;
  return availableStudents.value.filter(
    (s) =>
      s.display_name.toLowerCase().includes(kw) ||
      (s.student_no ?? "").toLowerCase().includes(kw) ||
      s.username.toLowerCase().includes(kw)
  );
});

// 快速为本班组卷抽屉
const composeDrawerOpen = ref<boolean>(false);

const filteredStudents = computed(() => {
  const list = classDetail.value?.students ?? [];
  const kw = studentSearch.value.trim().toLowerCase();
  if (!kw) return list;
  return list.filter(
    (s) =>
      s.display_name.toLowerCase().includes(kw) ||
      (s.student_no ?? "").toLowerCase().includes(kw) ||
      s.username.toLowerCase().includes(kw)
  );
});

async function loadClasses(preserveSelection = true): Promise<void> {
  loadingList.value = true;
  listError.value = "";
  try {
    classes.value = await listTeacherClassesApi();
    if (classes.value.length === 0) {
      selectedClassId.value = null;
      classDetail.value = null;
      return;
    }
    if (
      !preserveSelection ||
      !selectedClassId.value ||
      !classes.value.some((c) => c.id === selectedClassId.value)
    ) {
      selectedClassId.value = classes.value[0].id;
    }
    if (selectedClassId.value) {
      await loadClassDetail(selectedClassId.value);
    }
  } catch (err: unknown) {
    listError.value = getApiErrorMessage(err, "加载班级列表失败");
  } finally {
    loadingList.value = false;
  }
}

let detailSeq = 0;

async function loadClassDetail(classId: string): Promise<void> {
  const seq = ++detailSeq;
  loadingDetail.value = true;
  detailError.value = "";
  try {
    const det = await getTeacherClassDetailApi(classId);
    if (seq !== detailSeq) return;
    classDetail.value = det;
  } catch (err: unknown) {
    if (seq !== detailSeq) return;
    detailError.value = getApiErrorMessage(err, "加载班级详情失败");
    classDetail.value = null;
  } finally {
    if (seq === detailSeq) {
      loadingDetail.value = false;
    }
  }
}

function selectClass(classId: string): void {
  if (selectedClassId.value === classId && classDetail.value) return;
  selectedClassId.value = classId;
  studentSearch.value = "";
  void loadClassDetail(classId);
}

function openCreateClassDialog(): void {
  editingClassId.value = null;
  classFormName.value = "";
  classFormCode.value = "";
  classFormDesc.value = "";
  classDialogOpen.value = true;
}

function openEditClassDialog(cls: ClassListItemResponse): void {
  editingClassId.value = cls.id;
  classFormName.value = cls.name;
  classFormCode.value = cls.class_code;
  classFormDesc.value = cls.description;
  classDialogOpen.value = true;
}

async function handleSaveClass(): Promise<void> {
  if (savingClass.value) return;
  const name = classFormName.value.trim();
  if (!name) {
    ElMessage.warning("请填写班级名称");
    return;
  }
  savingClass.value = true;
  try {
    const payload = {
      name,
      class_code: classFormCode.value.trim() || null,
      description: classFormDesc.value.trim(),
    };
    const saved = editingClassId.value
      ? await updateTeacherClassApi(editingClassId.value, payload)
      : await createTeacherClassApi(payload);
    ElMessage.success(editingClassId.value ? "班级信息已更新" : "新班级创建成功");
    classDialogOpen.value = false;
    selectedClassId.value = saved.id;
    await loadClasses(true);
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "保存班级失败"));
  } finally {
    savingClass.value = false;
  }
}

async function handleDeleteClass(cls: ClassListItemResponse): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定删除班级「${cls.name}（${cls.class_code}）」吗？不会删除学生账号与题库原题，但该班与套题的关联将被解除。`,
      "删除班级确认",
      { confirmButtonText: "确认删除", cancelButtonText: "取消", type: "warning" }
    );
    await deleteTeacherClassApi(cls.id);
    ElMessage.success(`已删除班级「${cls.name}」`);
    await loadClasses(false);
  } catch (err: unknown) {
    if (err !== "cancel") {
      ElMessage.error(getApiErrorMessage(err, "删除班级失败"));
    }
  }
}

async function handleResetStudentPassword(
  studentId: string,
  displayName: string,
  username: string
): Promise<void> {
  if (!classDetail.value || resettingPwdStudentId.value) return;
  try {
    await ElMessageBox.confirm(
      `确定将学生「${displayName}（${username}）」的登录密码重置为初始学号吗？重置后请提醒学生及时登录并在个人中心修改密码。`,
      "重置学生登录密码",
      { confirmButtonText: "确认重置", cancelButtonText: "取消", type: "warning" }
    );
    resettingPwdStudentId.value = studentId;
    const res = await resetClassStudentPasswordApi(classDetail.value.id, studentId);
    ElMessage.success(res.message);
  } catch (err: unknown) {
    if (err !== "cancel") {
      ElMessage.error(getApiErrorMessage(err, "重置学生密码失败"));
    }
  } finally {
    resettingPwdStudentId.value = null;
  }
}

async function handleRemoveStudent(studentId: string, displayName: string): Promise<void> {
  if (!classDetail.value || removingStudentId.value) return;
  try {
    await ElMessageBox.confirm(
      `确定将「${displayName}」从班级「${classDetail.value.name}」移出吗？（不会删除该学生账号）`,
      "移出学生确认",
      { confirmButtonText: "移出", cancelButtonText: "取消", type: "warning" }
    );
    removingStudentId.value = studentId;
    await removeStudentFromClassApi(classDetail.value.id, studentId);
    ElMessage.success(`已将 ${displayName} 移出本班`);
    await loadClasses(true);
  } catch (err: unknown) {
    if (err !== "cancel") {
      ElMessage.error(getApiErrorMessage(err, "移出学生失败"));
    }
  } finally {
    removingStudentId.value = null;
  }
}

async function loadAvailableStudents(): Promise<void> {
  if (!classDetail.value) return;
  if (availableAbortCtrl) {
    availableAbortCtrl.abort();
  }
  const ctrl = new AbortController();
  availableAbortCtrl = ctrl;
  const seq = ++availableFetchSeq;
  loadingAvailable.value = true;
  try {
    const res = await listAvailableStudentsForClassApi(
      classDetail.value.id,
      {
        keyword: availableSearch.value.trim() || undefined,
        limit: 100,
      },
      ctrl.signal
    );
    if (seq !== availableFetchSeq) return;
    availableStudents.value = res;
  } catch (err: unknown) {
    if (isAbortError(err) || ctrl.signal.aborted || seq !== availableFetchSeq) return;
    ElMessage.error(getApiErrorMessage(err, "查询待选学生失败"));
  } finally {
    if (seq === availableFetchSeq) {
      loadingAvailable.value = false;
      availableAbortCtrl = null;
    }
  }
}

function openAddExistingDialog(): void {
  if (!classDetail.value) return;
  availableSearch.value = "";
  pickedStudentIds.value = [];
  addExistingOpen.value = true;
  void loadAvailableStudents();
}

function togglePickedStudent(studentId: string): void {
  const idx = pickedStudentIds.value.indexOf(studentId);
  if (idx >= 0) {
    pickedStudentIds.value.splice(idx, 1);
  } else {
    pickedStudentIds.value.push(studentId);
  }
}

async function handleConfirmAddExisting(): Promise<void> {
  if (!classDetail.value || pickedStudentIds.value.length === 0 || addingExisting.value) return;
  addingExisting.value = true;
  try {
    const res = await addStudentIdsToClassApi(classDetail.value.id, {
      student_ids: pickedStudentIds.value,
    });
    ElMessage.success(`已将 ${res.added_to_class_count} 名学生加入本班`);
    addExistingOpen.value = false;
    await loadClasses(true);
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "添加学生到班级失败"));
  } finally {
    addingExisting.value = false;
  }
}

useDebouncedWatch(
  availableSearch,
  () => {
    if (addExistingOpen.value) {
      void loadAvailableStudents();
    }
  },
  220
);

onBeforeUnmount(() => {
  if (availableAbortCtrl) {
    availableAbortCtrl.abort();
    availableAbortCtrl = null;
  }
});

function goSetStats(setId: string): void {
  if (!classDetail.value) return;
  void router.push({
    path: `/teacher/sets/${encodeURIComponent(setId)}/stats`,
    query: { class_id: classDetail.value.id },
  });
}

function goSetQueue(setId: string): void {
  if (!classDetail.value) return;
  void router.push({
    path: "/teacher/queue",
    query: { mode: "sets", class_id: classDetail.value.id, set_id: setId },
  });
}

onMounted(() => {
  void loadClasses(false);
});
</script>

<template>
  <div class="classes-page">
    <TeacherTopbar active-tab="classes" />

    <main class="page-wrap">
      <div class="page-top">
        <div>
          <h1>班级与学生名单管理</h1>
          <p class="page-subtitle">
            按教学班级组织学生与专属作业套题，各班作业与学情统计完全隔离
          </p>
        </div>

        <div style="display: flex; align-items: center; gap: 8px">
          <button
            type="button"
            class="ec-btn ec-btn-ghost ec-btn-sm"
            :disabled="loadingList"
            @click="loadClasses(true)"
          >
            <AppIcon name="refresh" :size="13" />
            刷新
          </button>
          <button type="button" class="ec-btn ec-btn-primary" @click="openCreateClassDialog">
            + 新建班级
          </button>
        </div>
      </div>

      <ErrorBanner :message="listError" retry-text="重新加载" @retry="loadClasses(true)" />

      <div class="classes-layout">
        <!-- 左栏：班级列表 -->
        <aside v-loading="loadingList" class="class-list-panel">
          <div class="panel-head">
            <span>我的班级 ({{ classes.length }})</span>
          </div>

          <div v-if="!loadingList && classes.length === 0" class="empty-box">
            尚未创建班级，点击右上角「+ 新建班级」开始分班教学
          </div>

          <div v-else class="class-cards">
            <div
              v-for="cls in classes"
              :key="cls.id"
              class="class-card"
              :class="{ active: selectedClassId === cls.id }"
              @click="selectClass(cls.id)"
            >
              <div class="cc-top">
                <strong class="cc-name">{{ cls.name }}</strong>
                <span class="cc-code ec-mono">{{ cls.class_code }}</span>
              </div>
              <p v-if="cls.description" class="cc-desc">{{ cls.description }}</p>
              <div class="cc-meta">
                <span class="ec-badge b-blue">{{ cls.student_count }} 名学生</span>
                <span class="ec-badge b-gray">{{ cls.set_count }} 套作业</span>
              </div>
            </div>
          </div>
        </aside>

        <!-- 右栏：选中班级详情 -->
        <section v-loading="loadingDetail" class="class-detail-panel">
          <ErrorBanner :message="detailError" />

          <div v-if="!classDetail && !loadingDetail" class="empty-box large">
            请在左侧选择一个班级，或先创建新班级
          </div>

          <template v-else-if="classDetail">
            <div class="detail-header">
              <div class="dh-left">
                <div class="dh-title-row">
                  <h2>{{ classDetail.name }}</h2>
                  <span class="ec-badge b-blue ec-mono">{{ classDetail.class_code }}</span>
                </div>
                <p class="dh-desc">
                  {{ classDetail.description || "暂无班级简介" }} · 创建于
                  {{ formatDateTime(classDetail.created_at) }}
                </p>
              </div>

              <div class="dh-actions">
                <button
                  type="button"
                  class="ec-btn ec-btn-sm"
                  @click="openEditClassDialog(classDetail)"
                >
                  编辑班级
                </button>
                <button
                  type="button"
                  class="ec-btn ec-btn-primary ec-btn-sm"
                  @click="composeDrawerOpen = true"
                >
                  + 为本班组题发卷
                </button>
                <button
                  type="button"
                  class="ec-btn ec-btn-ghost ec-btn-sm danger-text"
                  @click="handleDeleteClass(classDetail)"
                >
                  删除
                </button>
              </div>
            </div>

            <div class="detail-tabs">
              <div class="ec-pills">
                <button
                  type="button"
                  class="ec-pill"
                  :class="{ active: activeDetailTab === 'students' }"
                  @click="activeDetailTab = 'students'"
                >
                  班级学生名单 ({{ classDetail.students.length }})
                </button>
                <button
                  type="button"
                  class="ec-pill"
                  :class="{ active: activeDetailTab === 'sets' }"
                  @click="activeDetailTab = 'sets'"
                >
                  本班已分配作业套题 ({{ classDetail.assigned_sets.length }})
                </button>
              </div>

              <div v-if="activeDetailTab === 'students'" class="stu-tools">
                <div class="ec-search-wrap compact">
                  <AppIcon name="search" :size="13" class="ec-search-ico" />
                  <input
                    v-model="studentSearch"
                    class="ec-search-inp"
                    type="text"
                    placeholder="搜索学号或姓名..."
                  />
                </div>
                <button type="button" class="ec-btn ec-btn-sm" @click="openAddExistingDialog">
                  勾选已有学生
                </button>
                <button
                  type="button"
                  class="ec-btn ec-btn-primary ec-btn-sm"
                  @click="classImportOpen = true"
                >
                  一键批量导入入班
                </button>
              </div>
            </div>

            <!-- Tab 1: 学生名单 -->
            <div v-if="activeDetailTab === 'students'" class="ec-table-card">
              <table class="ec-table">
                <thead>
                  <tr>
                    <th style="width: 150px">学号</th>
                    <th style="width: 140px">姓名</th>
                    <th style="width: 150px">登录账号</th>
                    <th style="width: 150px">加入时间</th>
                    <th style="text-align: right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-if="filteredStudents.length === 0">
                    <td colspan="5" class="ec-empty-td">
                      {{
                        classDetail.students.length === 0
                          ? "本班暂无学生，点击右上角「一键批量导入入班」或「勾选已有学生」添加"
                          : "没有匹配搜索条件的学生"
                      }}
                    </td>
                  </tr>
                  <tr v-for="stu in filteredStudents" :key="stu.student_id">
                    <td class="ec-mono">{{ stu.student_no || "—" }}</td>
                    <td><strong>{{ stu.display_name }}</strong></td>
                    <td class="ec-mono muted">{{ stu.username }}</td>
                    <td class="muted">{{ formatShortDateTime(stu.joined_at) }}</td>
                    <td style="text-align: right">
                      <div class="ec-row-actions">
                        <button
                          type="button"
                          class="ec-btn ec-btn-ghost ec-btn-sm"
                          :disabled="resettingPwdStudentId === stu.student_id"
                          @click="
                            handleResetStudentPassword(
                              stu.student_id,
                              stu.display_name,
                              stu.student_no || stu.username
                            )
                          "
                        >
                          {{ resettingPwdStudentId === stu.student_id ? "重置中..." : "重置密码" }}
                        </button>
                        <button
                          type="button"
                          class="ec-btn ec-btn-ghost ec-btn-sm danger-text"
                          :disabled="removingStudentId === stu.student_id"
                          @click="handleRemoveStudent(stu.student_id, stu.display_name)"
                        >
                          {{ removingStudentId === stu.student_id ? "移出中..." : "移出班级" }}
                        </button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>

            <!-- Tab 2: 本班已分配套题 -->
            <div v-else class="ec-table-card">
              <table class="ec-table">
                <thead>
                  <tr>
                    <th>作业套题名称</th>
                    <th style="width: 84px">题数</th>
                    <th style="width: 90px">状态</th>
                    <th style="width: 140px">本班进度（通过 / 提交）</th>
                    <th style="width: 100px">待终审</th>
                    <th style="width: 136px">截止时间</th>
                    <th style="width: 190px; text-align: right">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-if="classDetail.assigned_sets.length === 0">
                    <td colspan="7" class="ec-empty-td">
                      本班尚未分配作业套题，点击上方「+ 为本班组题发卷」从私有题库拉题组卷
                    </td>
                  </tr>
                  <tr v-for="s in classDetail.assigned_sets" :key="s.set_id">
                    <td><strong>{{ s.title }}</strong></td>
                    <td>{{ s.item_count }} 题</td>
                    <td>
                      <span class="ec-badge" :class="s.is_published ? 'b-green' : 'b-gray'">
                        {{ s.is_published ? "已发布" : "草稿" }}
                      </span>
                    </td>
                    <td class="ec-mono">
                      {{ s.correct_count }} 通过 / {{ s.submitted_count }} 提交（共 {{ s.total_students }} 人）
                    </td>
                    <td>
                      <span
                        class="ec-badge"
                        :class="s.pending_teacher_count > 0 ? 'b-blue' : 'b-gray'"
                      >
                        {{ s.pending_teacher_count }} 份
                      </span>
                    </td>
                    <td class="muted">{{ s.deadline ? formatShortDateTime(s.deadline) : "长期有效" }}</td>
                    <td style="text-align: right">
                      <div class="row-actions">
                        <button
                          type="button"
                          class="ec-btn ec-btn-sm"
                          @click="goSetStats(s.set_id)"
                        >
                          分班学情
                        </button>
                        <button
                          type="button"
                          class="ec-btn ec-btn-primary ec-btn-sm"
                          @click="goSetQueue(s.set_id)"
                        >
                          去核验
                        </button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </section>
      </div>
    </main>

    <!-- 新建 / 编辑班级弹窗 -->
    <el-dialog
      v-model="classDialogOpen"
      :title="editingClassId ? '编辑班级信息' : '新建教学班级'"
      width="min(460px, 92vw)"
      append-to-body
    >
      <div class="form-stack">
        <div class="fg">
          <label>班级名称 <span class="req">*</span></label>
          <input
            v-model="classFormName"
            type="text"
            maxlength="128"
            placeholder="例如：2023级软件工程1班"
          />
        </div>
        <div class="fg">
          <label>班级编号（选填，留空自动生成）</label>
          <input
            v-model="classFormCode"
            type="text"
            maxlength="32"
            placeholder="例如：SE2023-01"
          />
        </div>
        <div class="fg">
          <label>班级说明（选填）</label>
          <textarea
            v-model="classFormDesc"
            rows="3"
            maxlength="1000"
            placeholder="例如：数据结构与算法课程主修班"
          ></textarea>
        </div>
      </div>
      <template #footer>
        <button type="button" class="ec-btn" @click="classDialogOpen = false">取消</button>
        <button
          type="button"
          class="ec-btn ec-btn-primary"
          :disabled="savingClass"
          @click="handleSaveClass"
        >
          {{ savingClass ? "保存中..." : "确认保存" }}
        </button>
      </template>
    </el-dialog>

    <!-- 从已有学生中勾选加入班级 -->
    <el-dialog
      v-model="addExistingOpen"
      :title="`勾选已有学生加入 · ${classDetail?.name ?? ''}`"
      width="min(540px, 92vw)"
      append-to-body
    >
      <div class="avail-shell">
        <div class="ec-search-wrap avail-search-wrap">
          <AppIcon name="search" :size="14" class="ec-search-ico" />
          <input
            v-model="availableSearch"
            class="ec-search-inp"
            type="text"
            placeholder="按学号、姓名或用户名筛选尚未入班的学生..."
          />
        </div>

        <div v-loading="loadingAvailable" class="avail-list">
          <div v-if="!loadingAvailable && filteredAvailableStudents.length === 0" class="empty-box">
            {{
              availableSearch.trim()
                ? "没有匹配当前关键词的待选学生"
                : "没有更多可添加的学生账号（可改用「一键批量导入入班」自动建号并入班）"
            }}
          </div>
          <label
            v-for="stu in filteredAvailableStudents"
            :key="stu.id"
            class="avail-row"
            :class="{ checked: pickedStudentIds.includes(stu.id) }"
          >
            <input
              type="checkbox"
              :checked="pickedStudentIds.includes(stu.id)"
              @change="togglePickedStudent(stu.id)"
            />
            <strong>{{ stu.display_name }}</strong>
            <span class="ec-mono muted">{{ stu.student_no || stu.username }}</span>
          </label>
        </div>
      </div>
      <template #footer>
        <button type="button" class="ec-btn" @click="addExistingOpen = false">取消</button>
        <button
          type="button"
          class="ec-btn ec-btn-primary"
          :disabled="addingExisting || pickedStudentIds.length === 0"
          @click="handleConfirmAddExisting"
        >
          {{ addingExisting ? "添加中..." : `确认添加 (${pickedStudentIds.length} 人)` }}
        </button>
      </template>
    </el-dialog>

    <!-- 班级内一键导入学生 -->
    <StudentImportDialog
      v-model="classImportOpen"
      :class-id="classDetail?.id ?? null"
      :class-name="classDetail?.name ?? ''"
      @class-imported="loadClasses(true)"
    />

    <!-- 快速为当前班级组卷 -->
    <SetComposeDrawer
      v-model="composeDrawerOpen"
      :editing-set-id="null"
      :default-class-ids="classDetail ? [classDetail.id] : []"
      @saved="loadClasses(true)"
    />
  </div>
</template>

<style scoped>
.classes-page {
  min-height: 100vh;
  background: var(--bg);
}

.page-wrap {
  max-width: 1280px;
  margin: 0 auto;
  padding: 22px 24px 40px;
}

.page-top {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}

.page-top h1 {
  margin: 0 0 4px;
  font-size: 21px;
  font-weight: 700;
  color: var(--text);
}

.page-subtitle {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}

.classes-layout {
  display: grid;
  grid-template-columns: 310px 1fr;
  gap: 18px;
  align-items: start;
}

.class-list-panel,
.class-detail-panel {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
  min-height: 460px;
}

.panel-head {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text);
  margin-bottom: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border-subtle);
}

.class-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.class-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 11px 12px;
  cursor: pointer;
  background: var(--surface);
  transition: all 0.14s ease;
}

.class-card:hover {
  border-color: var(--primary-border);
  background: var(--subtle-2);
}

.class-card.active {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.cc-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.cc-name {
  font-size: 13.8px;
  color: var(--text);
}

.cc-code {
  font-size: 11.4px;
  color: var(--muted);
}

.cc-desc {
  margin: 5px 0 8px;
  font-size: 12px;
  color: var(--muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.cc-meta {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.detail-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  padding-bottom: 14px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--border-subtle);
}

.dh-title-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.dh-title-row h2 {
  margin: 0;
  font-size: 18px;
  color: var(--text);
}

.dh-desc {
  margin: 6px 0 0;
  font-size: 12.6px;
  color: var(--muted);
}

.dh-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.detail-tabs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.stu-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ec-search-wrap.compact {
  width: 200px;
}

.row-actions {
  display: inline-flex;
  gap: 6px;
}

.empty-box {
  padding: 28px 16px;
  text-align: center;
  color: var(--muted);
  font-size: 13px;
}

.empty-box.large {
  padding: 72px 16px;
}

.muted {
  color: var(--muted);
}

.danger-text {
  color: var(--red, #dc2626);
}

.form-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.fg {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.fg label {
  font-size: 12.6px;
  font-weight: 600;
  color: var(--text-2);
}

.fg input,
.fg textarea {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 10px;
  font-size: 13px;
  color: var(--text);
  background: var(--surface);
  font-family: inherit;
}

.req {
  color: #dc2626;
}

.avail-shell {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.avail-search-wrap {
  width: 100%;
  --ec-search-w: 100%;
}

.avail-search-wrap .ec-search-inp {
  width: 100%;
}

.avail-list {
  max-height: 300px;
  overflow-y: auto;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.avail-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 10px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
}

.avail-row:hover {
  background: var(--subtle);
}

.avail-row.checked {
  background: var(--primary-soft);
}

@media (max-width: 960px) {
  .classes-layout {
    grid-template-columns: 1fr;
  }
}
</style>
