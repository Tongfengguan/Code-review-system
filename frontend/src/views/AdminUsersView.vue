<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { AdminUserItemDTO, UserRole } from "@/types/api";
import {
  createAdminUserApi,
  deleteAdminUserApi,
  listAdminUsersApi,
  resetAdminUserPasswordApi,
  revokeAdminUserTokensApi,
  updateAdminUserApi,
} from "@/api/endpoints";
import { isAbortError } from "@/api/sseClient";
import { useAuthStore } from "@/stores/auth";
import { useDebouncedWatch } from "@/composables/useDebouncedWatch";
import { copyTextToClipboard, getApiErrorMessage } from "@/utils/browser";
import { formatShortDateTime } from "@/utils/format";
import AdminTopbar from "@/components/admin/AdminTopbar.vue";
import ErrorBanner from "@/components/common/ErrorBanner.vue";
import SimplePagerBar from "@/components/common/SimplePagerBar.vue";
import AppIcon from "@/components/AppIcon.vue";

type RoleFilter = "" | UserRole;

const authStore = useAuthStore();

const loading = ref<boolean>(false);
const errorMsg = ref<string>("");
const users = ref<AdminUserItemDTO[]>([]);
const total = ref<number>(0);
const adminCount = ref<number>(0);
const teacherCount = ref<number>(0);
const studentCount = ref<number>(0);

const roleFilter = ref<RoleFilter>("");
const searchKeyword = ref<string>("");
const page = ref<number>(1);
const pageSize = 20;

let fetchSeq = 0;
let fetchAbortCtrl: AbortController | null = null;

// 新建 / 编辑账号弹窗
const userDialogOpen = ref<boolean>(false);
const editingUser = ref<AdminUserItemDTO | null>(null);
const formUsername = ref<string>("");
const formDisplayName = ref<string>("");
const formRole = ref<UserRole>("teacher");
const formPhone = ref<string>("");
const formStudentNo = ref<string>("");
const formPassword = ref<string>("");
const formError = ref<string>("");
const savingUser = ref<boolean>(false);

// 重置密码弹窗
const resetDialogOpen = ref<boolean>(false);
const resetTargetUser = ref<AdminUserItemDTO | null>(null);
const resetCustomPassword = ref<string>("");
const resetResultTempPwd = ref<string>("");
const resettingPwd = ref<boolean>(false);

// 防连点锁
const busyUserId = ref<string | null>(null);

const USERNAME_RE = /^[A-Za-z0-9_.-]{3,64}$/;
const PHONE_RE = /^1[3-9]\d{9}$/;

const roleTabs = computed(() => [
  { key: "" as RoleFilter, label: `全部账号 (${adminCount.value + teacherCount.value + studentCount.value})` },
  { key: "teacher" as RoleFilter, label: `教师 (${teacherCount.value})` },
  { key: "student" as RoleFilter, label: `学生 (${studentCount.value})` },
  { key: "admin" as RoleFilter, label: `管理员 (${adminCount.value})` },
]);

function roleMeta(role: UserRole): { label: string; cls: string } {
  if (role === "admin") return { label: "管理员", cls: "b-red" };
  if (role === "teacher") return { label: "教师", cls: "b-blue" };
  return { label: "学生", cls: "b-green" };
}

async function fetchUsers(): Promise<void> {
  fetchAbortCtrl?.abort();
  const ctrl = new AbortController();
  fetchAbortCtrl = ctrl;
  const seq = ++fetchSeq;

  loading.value = true;
  errorMsg.value = "";
  try {
    const res = await listAdminUsersApi(
      {
        role: roleFilter.value || undefined,
        keyword: searchKeyword.value.trim() || undefined,
        page: page.value,
        page_size: pageSize,
      },
      ctrl.signal
    );
    if (seq !== fetchSeq) return;
    users.value = res.items;
    total.value = res.total;
    adminCount.value = res.admin_count;
    teacherCount.value = res.teacher_count;
    studentCount.value = res.student_count;
  } catch (err: unknown) {
    if (isAbortError(err) || seq !== fetchSeq) return;
    errorMsg.value = getApiErrorMessage(err, "加载全站用户列表失败");
  } finally {
    if (seq === fetchSeq) {
      loading.value = false;
    }
  }
}

function selectRoleFilter(r: RoleFilter): void {
  roleFilter.value = r;
  page.value = 1;
  void fetchUsers();
}

function handlePageChange(nextPage: number): void {
  page.value = nextPage;
  void fetchUsers();
}

useDebouncedWatch(searchKeyword, () => {
  page.value = 1;
  void fetchUsers();
}, 260);

function openCreateDialog(defaultRole: UserRole = "teacher"): void {
  editingUser.value = null;
  formUsername.value = "";
  formDisplayName.value = "";
  formRole.value = defaultRole;
  formPhone.value = "";
  formStudentNo.value = "";
  formPassword.value = "";
  formError.value = "";
  userDialogOpen.value = true;
}

function openEditDialog(u: AdminUserItemDTO): void {
  editingUser.value = u;
  formUsername.value = u.username;
  formDisplayName.value = u.display_name;
  formRole.value = u.role;
  formPhone.value = u.phone ?? "";
  formStudentNo.value = u.student_no ?? "";
  formPassword.value = "";
  formError.value = "";
  userDialogOpen.value = true;
}

async function handleSaveUser(): Promise<void> {
  if (savingUser.value) return;
  formError.value = "";

  const uname = formUsername.value.trim();
  const dname = formDisplayName.value.trim();
  const phone = formPhone.value.trim();
  const stuNo = formStudentNo.value.trim();

  if (!editingUser.value && !USERNAME_RE.test(uname)) {
    formError.value = "登录账号需为 3~64 位字母、数字、下划线、点或连字符";
    return;
  }
  if (!dname) {
    formError.value = "请填写显示姓名";
    return;
  }
  if (phone && !PHONE_RE.test(phone)) {
    formError.value = "请输入有效的 11 位中国大陆手机号";
    return;
  }
  if (!editingUser.value && formPassword.value.length < 5) {
    formError.value = "初始密码长度至少为 5 位（建议 6 位以上）";
    return;
  }

  savingUser.value = true;
  try {
    if (editingUser.value) {
      await updateAdminUserApi(editingUser.value.id, {
        display_name: dname,
        role: formRole.value,
        phone: phone || null,
        student_no: formRole.value === "student" ? stuNo || editingUser.value.username : null,
      });
      ElMessage.success(`账号 ${editingUser.value.username} 已更新`);
    } else {
      await createAdminUserApi({
        username: uname,
        display_name: dname,
        role: formRole.value,
        password: formPassword.value,
        phone: phone || null,
        student_no: formRole.value === "student" ? stuNo || uname : null,
      });
      ElMessage.success(`账号 ${uname} 创建成功`);
    }
    userDialogOpen.value = false;
    await fetchUsers();
  } catch (err: unknown) {
    formError.value = getApiErrorMessage(err, "保存账号失败");
  } finally {
    savingUser.value = false;
  }
}

function openResetPasswordDialog(u: AdminUserItemDTO): void {
  resetTargetUser.value = u;
  resetCustomPassword.value = "";
  resetResultTempPwd.value = "";
  resetDialogOpen.value = true;
}

async function handleConfirmResetPassword(): Promise<void> {
  if (!resetTargetUser.value || resettingPwd.value) return;
  const custom = resetCustomPassword.value.trim();
  if (custom && custom.length < 5) {
    ElMessage.warning("自定义密码长度至少为 5 位");
    return;
  }
  resettingPwd.value = true;
  try {
    const res = await resetAdminUserPasswordApi(resetTargetUser.value.id, {
      new_password: custom || null,
    });
    resetResultTempPwd.value = res.temporary_password;
    ElMessage.success(res.message);
    await fetchUsers();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "重置密码失败"));
  } finally {
    resettingPwd.value = false;
  }
}

async function handleRevokeTokens(u: AdminUserItemDTO): Promise<void> {
  if (busyUserId.value) return;
  try {
    await ElMessageBox.confirm(
      `确定强制注销「${u.display_name}（${u.username}）」当前所有已登录会话吗？对方须重新输入密码登录。`,
      "强制下线确认",
      { confirmButtonText: "确认下线", cancelButtonText: "取消", type: "warning" }
    );
  } catch {
    return;
  }
  busyUserId.value = u.id;
  try {
    const res = await revokeAdminUserTokensApi(u.id);
    ElMessage.success(res.message);
    await fetchUsers();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "强制下线失败"));
  } finally {
    busyUserId.value = null;
  }
}

async function handleDeleteUser(u: AdminUserItemDTO): Promise<void> {
  if (busyUserId.value) return;
  try {
    await ElMessageBox.confirm(
      `确定永久删除账号「${u.display_name}（${u.username}）」吗？该账号关联的提交或班级关系将被级联清理，此操作不可撤销。`,
      "删除账号确认",
      { confirmButtonText: "确认删除", cancelButtonText: "取消", type: "warning" }
    );
  } catch {
    return;
  }
  busyUserId.value = u.id;
  try {
    await deleteAdminUserApi(u.id);
    ElMessage.success(`已删除账号 ${u.username}`);
    await fetchUsers();
  } catch (err: unknown) {
    ElMessage.error(getApiErrorMessage(err, "删除账号失败"));
  } finally {
    busyUserId.value = null;
  }
}

onMounted(() => {
  void fetchUsers();
});

onBeforeUnmount(() => {
  fetchAbortCtrl?.abort();
});
</script>

<template>
  <div class="admin-page">
    <AdminTopbar active-tab="users" />

    <main class="admin-wrap">
      <div class="page-head">
        <div>
          <h1>全站账号管理</h1>
          <p class="sub">
            统一管理系统管理员、任课教师与学生账号；支持开通教师账号、重置高熵临时密码与强制会话下线
          </p>
        </div>

        <div class="head-actions">
          <button type="button" class="ec-btn ec-btn-sm" :disabled="loading" @click="fetchUsers">
            <AppIcon name="refresh" :size="13" />
            刷新
          </button>
          <button type="button" class="ec-btn ec-btn-sm" @click="openCreateDialog('student')">
            + 新建学生
          </button>
          <button type="button" class="ec-btn ec-btn-primary ec-btn-sm" @click="openCreateDialog('teacher')">
            + 开通教师账号
          </button>
        </div>
      </div>

      <div class="ec-filter-bar">
        <div class="ec-pills">
          <button
            v-for="tab in roleTabs"
            :key="tab.key || 'all'"
            type="button"
            class="ec-pill"
            :class="{ active: roleFilter === tab.key }"
            @click="selectRoleFilter(tab.key)"
          >
            {{ tab.label }}
          </button>
        </div>

        <div class="ec-search-wrap">
          <AppIcon name="search" :size="14" class="ec-search-ico" />
          <input
            v-model="searchKeyword"
            class="ec-search-inp"
            type="text"
            placeholder="搜索账号、姓名、学号或手机号..."
          />
        </div>
      </div>

      <ErrorBanner :message="errorMsg" retry-text="重新加载" @retry="fetchUsers" />

      <div v-loading="loading" class="ec-table-card">
        <table class="ec-table">
          <thead>
            <tr>
              <th style="width: 170px">登录账号</th>
              <th style="width: 130px">姓名</th>
              <th style="width: 90px">角色</th>
              <th style="width: 150px">学号 / 手机号</th>
              <th style="width: 150px">创建时间</th>
              <th style="text-align: right">维护操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && users.length === 0">
              <td colspan="6" class="ec-empty-td">当前筛选条件下暂无账号记录</td>
            </tr>
            <tr v-for="u in users" :key="u.id">
              <td class="ec-mono">
                <strong>{{ u.username }}</strong>
                <span v-if="u.id === authStore.user?.id" class="ec-badge b-gray self-tag">当前</span>
              </td>
              <td>{{ u.display_name }}</td>
              <td>
                <span class="ec-badge" :class="roleMeta(u.role).cls">
                  {{ roleMeta(u.role).label }}
                </span>
              </td>
              <td class="ec-mono muted">
                {{ u.student_no || u.phone || "—" }}
              </td>
              <td class="muted">{{ formatShortDateTime(u.created_at) }}</td>
              <td style="text-align: right">
                <div class="ec-row-actions">
                  <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="openEditDialog(u)">
                    编辑
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm"
                    @click="openResetPasswordDialog(u)"
                  >
                    重置密码
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm"
                    :disabled="busyUserId === u.id || u.id === authStore.user?.id"
                    @click="handleRevokeTokens(u)"
                  >
                    强制下线
                  </button>
                  <button
                    type="button"
                    class="ec-btn ec-btn-ghost ec-btn-sm danger-text"
                    :disabled="busyUserId === u.id || u.id === authStore.user?.id"
                    @click="handleDeleteUser(u)"
                  >
                    删除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <SimplePagerBar
        :page="page"
        :page-size="pageSize"
        :total="total"
        @update:page="handlePageChange"
      />
    </main>

    <!-- 新建 / 编辑账号弹窗 -->
    <el-dialog
      v-model="userDialogOpen"
      :title="editingUser ? `编辑账号 · ${editingUser.username}` : '开通新账号'"
      width="min(460px, 92vw)"
      append-to-body
    >
      <div v-if="formError" class="dlg-err">{{ formError }}</div>
      <div class="dlg-form">
        <div v-if="!editingUser" class="fg">
          <label>登录账号 *</label>
          <input
            v-model="formUsername"
            type="text"
            maxlength="64"
            placeholder="教师工号（如 T2026001）或学生学号"
            @input="formError = ''"
          />
        </div>

        <div class="fg">
          <label>账号角色 *</label>
          <select
            v-model="formRole"
            :disabled="editingUser?.id === authStore.user?.id"
            @change="formError = ''"
          >
            <option value="teacher">教师 (teacher)</option>
            <option value="student">学生 (student)</option>
            <option value="admin">系统管理员 (admin)</option>
          </select>
        </div>

        <div class="fg">
          <label>显示姓名 *</label>
          <input
            v-model="formDisplayName"
            type="text"
            maxlength="64"
            placeholder="请输入真实姓名"
            @input="formError = ''"
          />
        </div>

        <div v-if="formRole === 'student'" class="fg">
          <label>学号（留空默认同登录账号）</label>
          <input
            v-model="formStudentNo"
            type="text"
            maxlength="32"
            placeholder="例如：2023300101"
            @input="formError = ''"
          />
        </div>

        <div class="fg">
          <label>手机号（选填）</label>
          <input
            v-model="formPhone"
            type="tel"
            maxlength="11"
            placeholder="11 位中国大陆手机号"
            @input="formError = ''"
          />
        </div>

        <div v-if="!editingUser" class="fg">
          <label>初始登录密码 *</label>
          <input
            v-model="formPassword"
            type="password"
            maxlength="128"
            placeholder="至少 5 位（建议 6 位以上）"
            @input="formError = ''"
          />
        </div>
      </div>

      <template #footer>
        <button type="button" class="ec-btn" :disabled="savingUser" @click="userDialogOpen = false">
          取消
        </button>
        <button
          type="button"
          class="ec-btn ec-btn-primary"
          :disabled="savingUser"
          @click="handleSaveUser"
        >
          {{ savingUser ? "保存中..." : "确认保存" }}
        </button>
      </template>
    </el-dialog>

    <!-- 重置密码弹窗 -->
    <el-dialog
      v-model="resetDialogOpen"
      :title="`重置密码 · ${resetTargetUser?.display_name ?? ''}`"
      width="min(440px, 92vw)"
      append-to-body
    >
      <div class="dlg-form">
        <p class="rst-hint">
          重置密码后会立即吊销账号 <strong class="ec-mono">{{ resetTargetUser?.username }}</strong> 的全部既有登录凭证。
        </p>

        <div v-if="!resetResultTempPwd" class="fg">
          <label>新密码（留空则自动生成 10 位随机临时密码）</label>
          <input
            v-model="resetCustomPassword"
            type="text"
            maxlength="128"
            placeholder="留空自动生成随机强密码"
          />
        </div>

        <div v-else class="temp-pwd-box">
          <div class="tp-lbl">一次性临时密码（请通过安全渠道告知用户并提醒及时修改）：</div>
          <div class="tp-row">
            <code class="tp-code">{{ resetResultTempPwd }}</code>
            <button
              type="button"
              class="ec-btn ec-btn-sm"
              @click="copyTextToClipboard(resetResultTempPwd, '临时密码已复制')"
            >
              复制密码
            </button>
          </div>
        </div>
      </div>

      <template #footer>
        <button type="button" class="ec-btn" @click="resetDialogOpen = false">
          {{ resetResultTempPwd ? "关闭" : "取消" }}
        </button>
        <button
          v-if="!resetResultTempPwd"
          type="button"
          class="ec-btn ec-btn-primary"
          :disabled="resettingPwd"
          @click="handleConfirmResetPassword"
        >
          {{ resettingPwd ? "重置中..." : "确认重置并吊销旧会话" }}
        </button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.admin-page {
  min-height: 100vh;
  background: var(--bg);
}

.admin-wrap {
  max-width: 1320px;
  margin: 0 auto;
  padding: 20px 24px 48px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.page-head h1 {
  margin: 0 0 4px;
  font-size: 21px;
  font-weight: 700;
}

.sub {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.self-tag {
  margin-left: 6px;
  font-size: 10.5px;
  padding: 1px 5px;
}

.muted {
  color: var(--muted);
}

.danger-text {
  color: var(--red-text);
}

.dlg-err {
  padding: 9px 12px;
  margin-bottom: 12px;
  border-radius: 8px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.6px;
}

.dlg-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.fg {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.fg label {
  font-size: 12.6px;
  font-weight: 600;
  color: var(--text-2);
}

.fg input,
.fg select {
  height: 36px;
  padding: 0 11px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--subtle-2);
  color: var(--text);
  font-size: 13.4px;
}

.fg input:focus,
.fg select:focus {
  outline: none;
  border-color: var(--primary);
  background: var(--surface);
}

.rst-hint {
  margin: 0;
  font-size: 13px;
  color: var(--text-2);
  line-height: 1.55;
}

.temp-pwd-box {
  padding: 12px;
  border-radius: 10px;
  background: var(--green-soft);
  border: 1px solid var(--green-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tp-lbl {
  font-size: 12.3px;
  color: var(--green-text);
  font-weight: 600;
}

.tp-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.tp-code {
  font-size: 16px;
  font-weight: 800;
  letter-spacing: 0.06em;
  padding: 4px 10px;
  background: var(--surface);
}
</style>
