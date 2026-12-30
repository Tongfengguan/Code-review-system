<script setup lang="ts">
import { ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { changePasswordApi } from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import { useLogout } from "@/composables/useLogout";
import { getApiErrorMessage } from "@/utils/browser";

export type AdminTopbarTab = "dashboard" | "users";

withDefaults(
  defineProps<{
    activeTab: AdminTopbarTab;
  }>(),
  {}
);

const router = useRouter();
const authStore = useAuthStore();
const { handleLogout } = useLogout();

const pwdDialogOpen = ref<boolean>(false);
const oldPassword = ref<string>("");
const newPassword = ref<string>("");
const confirmPassword = ref<string>("");
const pwdSaving = ref<boolean>(false);
const pwdError = ref<string>("");

function goTab(tab: AdminTopbarTab): void {
  if (tab === "dashboard") {
    void router.push("/admin/dashboard");
  } else {
    void router.push("/admin/users");
  }
}

function openChangePassword(): void {
  oldPassword.value = "";
  newPassword.value = "";
  confirmPassword.value = "";
  pwdError.value = "";
  pwdDialogOpen.value = true;
}

async function handleSubmitChangePassword(): Promise<void> {
  if (pwdSaving.value) return;
  pwdError.value = "";
  if (!oldPassword.value) {
    pwdError.value = "请输入当前登录密码";
    return;
  }
  if (newPassword.value.length < 6) {
    pwdError.value = "新密码长度不能少于 6 位";
    return;
  }
  if (newPassword.value !== confirmPassword.value) {
    pwdError.value = "两次输入的新密码不一致";
    return;
  }
  if (newPassword.value === oldPassword.value) {
    pwdError.value = "新密码不能与当前密码相同";
    return;
  }

  pwdSaving.value = true;
  try {
    const res = await changePasswordApi({
      old_password: oldPassword.value,
      new_password: newPassword.value,
    });
    if (res.access_token) {
      authStore.updateAccessToken(res.access_token);
    }
    pwdDialogOpen.value = false;
    ElMessage.success(res.message);
  } catch (err: unknown) {
    pwdError.value = getApiErrorMessage(err, "修改密码失败");
  } finally {
    pwdSaving.value = false;
  }
}
</script>

<template>
  <header class="admin-topbar">
    <div class="tb-l">
      <button type="button" class="brand" @click="goTab('dashboard')">
        <span class="brand-logo">管</span>
        <span>EduCode 系统管理</span>
      </button>

      <nav class="nav-links" aria-label="系统管理员主导航">
        <button
          type="button"
          class="nav-item"
          :class="{ active: activeTab === 'dashboard' }"
          @click="goTab('dashboard')"
        >
          系统运维看板
        </button>
        <button
          type="button"
          class="nav-item"
          :class="{ active: activeTab === 'users' }"
          @click="goTab('users')"
        >
          全站账号管理
        </button>
      </nav>
    </div>

    <div class="tb-r">
      <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="openChangePassword">
        修改密码
      </button>
      <div class="admin-chip">
        <span class="admin-name">{{ authStore.user?.display_name ?? "系统管理员" }}</span>
        <span class="admin-role-tag">{{ authStore.user?.username ?? "admin" }}</span>
      </div>
      <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="handleLogout">
        退出
      </button>
    </div>
  </header>

  <el-dialog
    v-model="pwdDialogOpen"
    title="修改管理员登录密码"
    width="min(420px, 92vw)"
    append-to-body
  >
    <div v-if="pwdError" class="pwd-err">{{ pwdError }}</div>
    <form class="pwd-form" @submit.prevent="handleSubmitChangePassword">
      <div class="fg">
        <label for="adm-old-pwd">当前密码</label>
        <input
          id="adm-old-pwd"
          v-model="oldPassword"
          type="password"
          maxlength="128"
          placeholder="请输入当前登录密码"
          @input="pwdError = ''"
        />
      </div>
      <div class="fg">
        <label for="adm-new-pwd">新密码（至少 6 位）</label>
        <input
          id="adm-new-pwd"
          v-model="newPassword"
          type="password"
          maxlength="128"
          placeholder="请输入新密码"
          @input="pwdError = ''"
        />
      </div>
      <div class="fg">
        <label for="adm-cfm-pwd">确认新密码</label>
        <input
          id="adm-cfm-pwd"
          v-model="confirmPassword"
          type="password"
          maxlength="128"
          placeholder="请再次输入新密码"
          @input="pwdError = ''"
        />
      </div>
    </form>
    <template #footer>
      <button type="button" class="ec-btn" :disabled="pwdSaving" @click="pwdDialogOpen = false">
        取消
      </button>
      <button
        type="button"
        class="ec-btn ec-btn-primary"
        :disabled="pwdSaving"
        @click="handleSubmitChangePassword"
      >
        {{ pwdSaving ? "保存中..." : "确认修改" }}
      </button>
    </template>
  </el-dialog>
</template>

<style scoped>
.admin-topbar {
  height: 54px;
  background: var(--topbar-bg);
  backdrop-filter: blur(12px);
  border-bottom: 1.5px solid var(--border);
  padding: 0 22px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  position: sticky;
  top: 0;
  z-index: 60;
}

.tb-l,
.tb-r {
  display: flex;
  align-items: center;
  gap: 10px;
}

.brand {
  border: none;
  background: transparent;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 700;
  color: var(--text);
  cursor: pointer;
  padding: 0;
}

.brand-logo {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: linear-gradient(135deg, #2e2c34 0%, #6c618a 100%);
  color: #fffdf9;
  font-size: 13px;
  font-weight: 800;
  display: inline-grid;
  place-items: center;
  box-shadow: var(--shadow-xs);
}

.nav-links {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-left: 8px;
}

.nav-item {
  border: none;
  background: transparent;
  color: var(--text-2);
  padding: 6px 12px;
  border-radius: 8px;
  font-size: 13.4px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
}

.nav-item:hover {
  background: var(--subtle);
  color: var(--text);
}

.nav-item.active {
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-weight: 600;
}

.admin-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--subtle);
  border: 1px solid var(--border);
  font-size: 12.6px;
}

.admin-name {
  font-weight: 600;
  color: var(--text);
}

.admin-role-tag {
  font-family: var(--mono);
  font-size: 11.4px;
  color: var(--primary-hover);
  background: var(--primary-soft);
  padding: 1px 6px;
  border-radius: 999px;
}

.pwd-err {
  padding: 9px 12px;
  margin-bottom: 12px;
  border-radius: 8px;
  background: var(--red-soft);
  border: 1px solid var(--red-border);
  color: var(--red-text);
  font-size: 12.6px;
}

.pwd-form {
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

.fg input {
  height: 36px;
  padding: 0 11px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--subtle-2);
  color: var(--text);
  font-size: 13.4px;
}

.fg input:focus {
  outline: none;
  border-color: var(--primary);
  background: var(--surface);
}
</style>
