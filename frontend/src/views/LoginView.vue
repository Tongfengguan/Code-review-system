<script setup lang="ts">
import { computed, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import type { UserRole } from "@/types/api";
import { getApiErrorMessage } from "@/utils/browser";
import { useAuthStore } from "@/stores/auth";
import AppIcon from "@/components/AppIcon.vue";
import mascotPassImg from "@/assets/mascot/mascot-pass.png";

const router = useRouter();
const route = useRoute();
const authStore = useAuthStore();

const activeRole = ref<UserRole>("student");
const roleDrafts = ref<Record<UserRole, { username: string; password: string }>>({
  student: { username: "", password: "" },
  teacher: { username: "", password: "" },
});
const username = computed<string>({
  get: () => roleDrafts.value[activeRole.value].username,
  set: (v) => {
    roleDrafts.value[activeRole.value].username = v;
  },
});
const password = computed<string>({
  get: () => roleDrafts.value[activeRole.value].password,
  set: (v) => {
    roleDrafts.value[activeRole.value].password = v;
  },
});
const showPassword = ref<boolean>(false);
const rememberMe = ref<boolean>(true);
const capsLockOn = ref<boolean>(false);
const submitting = ref<boolean>(false);
const errorMessage = ref<string>("");

// 教师注册弹窗状态
const registerDialogOpen = ref<boolean>(false);
const regTeacherNo = ref<string>("");
const regPhone = ref<string>("");
const regDisplayName = ref<string>("");
const regPassword = ref<string>("");
const regConfirmPassword = ref<string>("");
const regShowPassword = ref<boolean>(false);
const regShowConfirmPassword = ref<boolean>(false);
const regSubmitting = ref<boolean>(false);
const regError = ref<string>("");

const TEACHER_NO_RE = /^[A-Za-z0-9_-]{3,64}$/;
const PHONE_RE = /^1[3-9]\d{9}$/;

function openTeacherRegisterDialog(): void {
  regTeacherNo.value = "";
  regPhone.value = "";
  regDisplayName.value = "";
  regPassword.value = "";
  regConfirmPassword.value = "";
  regShowPassword.value = false;
  regShowConfirmPassword.value = false;
  regError.value = "";
  registerDialogOpen.value = true;
}

async function handleTeacherRegisterSubmit(): Promise<void> {
  if (regSubmitting.value) return;
  const teacherNo = regTeacherNo.value.trim();
  const phone = regPhone.value.trim();
  const displayName = regDisplayName.value.trim();
  const pwd = regPassword.value;
  const confirmPwd = regConfirmPassword.value;

  if (!TEACHER_NO_RE.test(teacherNo)) {
    regError.value = "教师号需为 3~64 位字母、数字、下划线或连字符（如 T2026001）";
    return;
  }
  if (!PHONE_RE.test(phone)) {
    regError.value = "请输入有效的 11 位中国大陆手机号";
    return;
  }
  if (pwd.length < 6) {
    regError.value = "登录密码长度至少为 6 位";
    return;
  }
  if (pwd !== confirmPwd) {
    regError.value = "两次输入的登录密码不一致";
    return;
  }

  regSubmitting.value = true;
  regError.value = "";
  try {
    const profile = await authStore.registerTeacher(
      {
        teacher_no: teacherNo,
        phone,
        display_name: displayName || undefined,
        password: pwd,
      },
      rememberMe.value
    );
    registerDialogOpen.value = false;
    ElMessage.success(`教师账号 ${profile.username} 注册成功，欢迎进入教师工作台`);
    await router.replace(authStore.getHomePathForRole(profile.role));
  } catch (err: unknown) {
    regError.value = getApiErrorMessage(err, "教师注册失败，请检查网络连接后重试");
  } finally {
    regSubmitting.value = false;
  }
}

const accountInputRef = ref<HTMLInputElement | null>(null);
const passwordInputRef = ref<HTMLInputElement | null>(null);

const accountLabel = computed<string>(() =>
  activeRole.value === "student" ? "学生学号" : "教师工号"
);

const accountPlaceholder = computed<string>(() =>
  activeRole.value === "student" ? "请输入 10 位学号" : "请输入教师工号"
);

const submitButtonText = computed<string>(() => {
  if (submitting.value) return "正在验证身份...";
  return activeRole.value === "student" ? "进入课程作业大厅" : "进入教师工作台";
});

function switchRole(nextRole: UserRole): void {
  activeRole.value = nextRole;
  showPassword.value = false;
  errorMessage.value = "";
}

function clearAccount(): void {
  username.value = "";
  errorMessage.value = "";
  accountInputRef.value?.focus();
}

function togglePasswordVisibility(): void {
  showPassword.value = !showPassword.value;
  passwordInputRef.value?.focus();
}

function handlePasswordKeyEvent(event: KeyboardEvent): void {
  if (typeof event.getModifierState === "function") {
    capsLockOn.value = event.getModifierState("CapsLock");
  }
}

function clearAlert(): void {
  if (errorMessage.value) {
    errorMessage.value = "";
  }
}

function quickFillDemo(demoRole: UserRole): void {
  activeRole.value = demoRole;
  username.value = demoRole === "student" ? "2023300057" : "T2018042";
  password.value = "123456";
  errorMessage.value = "";
}

async function quickEnterDemo(demoRole: UserRole): Promise<void> {
  quickFillDemo(demoRole);
  await handleLoginSubmit();
}

async function handleLoginSubmit(): Promise<void> {
  if (submitting.value) return;

  const trimmedUsername = username.value.trim();
  const trimmedPassword = password.value.trim();

  if (!trimmedUsername) {
    errorMessage.value = "请输入学号或教师工号";
    accountInputRef.value?.focus();
    return;
  }
  if (!trimmedPassword) {
    errorMessage.value = "请输入登录密码";
    passwordInputRef.value?.focus();
    return;
  }

  submitting.value = true;
  errorMessage.value = "";

  try {
    const profile = await authStore.login(
      {
        username: trimmedUsername,
        password: trimmedPassword,
      },
      rememberMe.value
    );

    const redirectQuery =
      typeof route.query.redirect === "string" ? route.query.redirect.trim() : "";

    const isSafeInternalRedirect =
      redirectQuery.startsWith("/") &&
      !redirectQuery.startsWith("//") &&
      !redirectQuery.startsWith("/\\") &&
      !redirectQuery.startsWith("/login") &&
      !/[\r\n\t]/.test(redirectQuery);

    if (
      isSafeInternalRedirect &&
      ((profile.role === "teacher" && redirectQuery.startsWith("/teacher")) ||
        (profile.role === "student" && !redirectQuery.startsWith("/teacher")))
    ) {
      await router.replace(redirectQuery);
    } else {
      await router.replace(authStore.getHomePathForRole(profile.role));
    }
  } catch (err: unknown) {
    errorMessage.value = getApiErrorMessage(
      err,
      "无法连接后端鉴权服务，请确认后端已启动（127.0.0.1:8000）"
    );
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="login-page-wrap">
    <main class="login-card">
      <div class="brand">
        <div class="mascot-crest">
          <img :src="mascotPassImg" alt="EduCode 幽灵小助手" class="mascot-crest-img" />
        </div>
        <h1>EduCode 代码作业平台</h1>
        <p>《数据结构与程序设计实践》课程系统</p>
      </div>

      <div class="role-switch" role="tablist">
        <button
          type="button"
          class="role-btn"
          :class="{ active: activeRole === 'student' }"
          @click="switchRole('student')"
        >
          我是学生
        </button>
        <button
          type="button"
          class="role-btn"
          :class="{ active: activeRole === 'teacher' }"
          @click="switchRole('teacher')"
        >
          我是教师
        </button>
      </div>

      <div v-if="errorMessage" class="alert-msg err" role="alert">
        {{ errorMessage }}
      </div>

      <form @submit.prevent="handleLoginSubmit">
        <div class="field">
          <label for="educode-account">
            <span>{{ accountLabel }}</span>
          </label>
          <div class="input-box">
            <input
              id="educode-account"
              ref="accountInputRef"
              v-model="username"
              type="text"
              :placeholder="accountPlaceholder"
              autocomplete="username"
              @input="clearAlert"
            />
            <button
              v-if="username.length > 0"
              type="button"
              class="input-action"
              title="清空账号"
              @click="clearAccount"
            >
              清空
            </button>
          </div>
        </div>

        <div class="field">
          <label for="educode-password">
            <span>登录密码</span>
            <span v-show="capsLockOn" class="caps-tip">
              <AppIcon name="capslock" :size="12" />
              大写锁定已开启
            </span>
          </label>
          <div class="input-box">
            <input
              id="educode-password"
              ref="passwordInputRef"
              v-model="password"
              :type="showPassword ? 'text' : 'password'"
              placeholder="请输入登录密码"
              autocomplete="current-password"
              @input="clearAlert"
              @keydown="handlePasswordKeyEvent"
              @keyup="handlePasswordKeyEvent"
            />
            <button
              type="button"
              class="input-action"
              @click="togglePasswordVisibility"
            >
              {{ showPassword ? "隐藏" : "显示" }}
            </button>
          </div>
        </div>

        <div class="aux-row">
          <label class="remember-lbl">
            <input v-model="rememberMe" type="checkbox" />
            <span>记住登录状态</span>
          </label>
          <span class="forgot-hint">
            {{ activeRole === "student" ? "忘记密码请联系任课教师" : "忘记密码请联系教务管理员" }}
          </span>
        </div>

        <button type="submit" class="submit-btn" :disabled="submitting">
          {{ submitButtonText }}
        </button>

        <button
          v-if="activeRole === 'teacher'"
          type="button"
          class="register-btn"
          @click="openTeacherRegisterDialog"
        >
          教师注册（使用教师号与手机号）
        </button>
      </form>

      <div class="demo-section">
        <div class="demo-caption">
          <span>体验账号（单击自动填入，双击直接登录进入）</span>
        </div>
        <div class="demo-cards">
          <button
            type="button"
            class="demo-card"
            :class="{ selected: activeRole === 'student' && username === '2023300057' }"
            @click="quickFillDemo('student')"
            @dblclick="quickEnterDemo('student')"
          >
            <div class="dc-title">学生 · 郑俊杰</div>
            <div class="dc-sub">2023300057 / 123456</div>
          </button>
          <button
            type="button"
            class="demo-card"
            :class="{ selected: activeRole === 'teacher' && username === 'T2018042' }"
            @click="quickFillDemo('teacher')"
            @dblclick="quickEnterDemo('teacher')"
          >
            <div class="dc-title">教师 · 戴伟敏</div>
            <div class="dc-sub">T2018042 / 123456</div>
          </button>
        </div>
      </div>
    </main>

    <div class="foot-note">支持 Python 3 / C 11 / C++ 17 在线练习与智能辅导</div>

    <!-- 教师注册弹窗 -->
    <el-dialog
      v-model="registerDialogOpen"
      title="教师账号注册"
      width="430px"
      append-to-body
    >
      <div v-if="regError" class="alert-msg err" role="alert">
        {{ regError }}
      </div>

      <form class="reg-form" @submit.prevent="handleTeacherRegisterSubmit">
        <div class="field">
          <label for="reg-teacher-no"><span>教师号 *</span></label>
          <div class="input-box">
            <input
              id="reg-teacher-no"
              v-model="regTeacherNo"
              type="text"
              maxlength="64"
              placeholder="如 T2026001（用于登录）"
              @input="regError = ''"
            />
          </div>
        </div>

        <div class="field">
          <label for="reg-phone"><span>手机号 *</span></label>
          <div class="input-box">
            <input
              id="reg-phone"
              v-model="regPhone"
              type="tel"
              maxlength="11"
              placeholder="请输入 11 位手机号"
              @input="regError = ''"
            />
          </div>
        </div>

        <div class="field">
          <label for="reg-display-name"><span>教师姓名（可选）</span></label>
          <div class="input-box">
            <input
              id="reg-display-name"
              v-model="regDisplayName"
              type="text"
              maxlength="64"
              placeholder="如 张明（不填默认显示教师号）"
            />
          </div>
        </div>

        <div class="field">
          <label for="reg-password"><span>设置登录密码 *</span></label>
          <div class="input-box">
            <input
              id="reg-password"
              v-model="regPassword"
              :type="regShowPassword ? 'text' : 'password'"
              maxlength="128"
              placeholder="至少 6 位登录密码"
              @input="regError = ''"
            />
            <button
              type="button"
              class="input-action"
              @click="regShowPassword = !regShowPassword"
            >
              {{ regShowPassword ? "隐藏" : "显示" }}
            </button>
          </div>
        </div>

        <div class="field">
          <label for="reg-confirm-password"><span>确认登录密码 *</span></label>
          <div class="input-box">
            <input
              id="reg-confirm-password"
              v-model="regConfirmPassword"
              :type="regShowConfirmPassword ? 'text' : 'password'"
              maxlength="128"
              placeholder="请再次输入密码"
              @input="regError = ''"
            />
            <button
              type="button"
              class="input-action"
              @click="regShowConfirmPassword = !regShowConfirmPassword"
            >
              {{ regShowConfirmPassword ? "隐藏" : "显示" }}
            </button>
          </div>
        </div>

        <div class="reg-actions">
          <button
            type="button"
            class="ec-btn"
            :disabled="regSubmitting"
            @click="registerDialogOpen = false"
          >
            取消
          </button>
          <button
            type="submit"
            class="ec-btn ec-btn-primary"
            :disabled="regSubmitting"
          >
            {{ regSubmitting ? "正在注册..." : "完成注册并登录" }}
          </button>
        </div>
      </form>
    </el-dialog>
  </div>
</template>

<style scoped>
.login-page-wrap {
  min-height: 100vh;
  background-color: var(--bg);
  background-image:
    radial-gradient(at 14% 16%, rgba(108, 97, 138, 0.14) 0px, transparent 48%),
    radial-gradient(at 86% 84%, rgba(232, 154, 146, 0.16) 0px, transparent 48%),
    linear-gradient(to right, rgba(108, 97, 138, 0.05) 1px, transparent 1px),
    linear-gradient(to bottom, rgba(108, 97, 138, 0.05) 1px, transparent 1px);
  background-size: 100% 100%, 100% 100%, 36px 36px, 36px 36px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 28px 20px;
}

.login-card {
  width: 420px;
  max-width: 100%;
  background: rgba(255, 253, 249, 0.96);
  backdrop-filter: blur(12px);
  border: 1.5px solid var(--border);
  border-top: 3.5px solid var(--ink-ribbon);
  border-radius: var(--radius-xl);
  padding: 32px 34px 28px;
  box-shadow: var(--shadow-lg);
}

.brand {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  margin-bottom: 22px;
}

.mascot-crest {
  width: 78px;
  height: 78px;
  border-radius: 22px;
  background: linear-gradient(145deg, #ffffff 0%, #f3eff9 100%);
  border: 2px solid var(--ink-ribbon);
  padding: 4px;
  display: grid;
  place-items: center;
  margin-bottom: 12px;
  box-shadow:
    0 8px 20px -6px rgba(43, 40, 50, 0.18),
    inset 0 1px 0 rgba(255, 255, 255, 0.9);
}

.mascot-crest-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}

.brand h1 {
  margin: 0 0 5px;
  font-size: 21px;
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.02em;
}

.brand p {
  margin: 0;
  font-size: 13.2px;
  color: var(--muted);
}

.role-switch {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px;
  background: var(--subtle);
  border: 1px solid var(--border);
  padding: 4px;
  border-radius: 11px;
  margin-bottom: 20px;
}

.role-btn {
  border: none;
  background: transparent;
  height: 36px;
  border-radius: 8px;
  font-size: 13.5px;
  font-weight: 500;
  color: var(--muted);
  cursor: pointer;
  transition: all 0.18s ease;
}

.role-btn:hover {
  color: var(--text);
}

.role-btn.active {
  background: var(--surface);
  color: var(--primary-hover);
  font-weight: 600;
  box-shadow: 0 2px 6px rgba(43, 40, 50, 0.08), 0 0 0 1px rgba(43, 40, 50, 0.05);
}

.alert-msg {
  font-size: 13px;
  padding: 10px 13px;
  border-radius: 9px;
  margin-bottom: 16px;
  line-height: 1.45;
}

.alert-msg.err {
  background: var(--red-soft);
  color: var(--red-text);
  border: 1px solid var(--red-border);
}

.field {
  margin-bottom: 15px;
}

.field label {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: 6px;
}

.caps-tip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 500;
  color: var(--amber-text);
}

.input-box {
  position: relative;
  display: flex;
  align-items: center;
}

.input-box input {
  width: 100%;
  height: 42px;
  padding: 0 54px 0 13px;
  border: 1px solid var(--border-strong);
  border-radius: 10px;
  font-size: 14px;
  color: var(--text);
  background: var(--subtle-2);
  transition:
    background-color 0.15s ease,
    border-color 0.15s ease,
    box-shadow 0.15s ease;
}

.input-box input:hover {
  border-color: #b4a9be;
  background: var(--surface);
}

.input-box input:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--primary);
  box-shadow: 0 0 0 3.5px rgba(108, 97, 138, 0.16);
}

.input-action {
  position: absolute;
  right: 7px;
  border: none;
  background: transparent;
  color: var(--muted);
  font-size: 12.2px;
  font-weight: 500;
  padding: 4px 8px;
  border-radius: 6px;
  cursor: pointer;
  transition: background-color 0.14s, color 0.14s;
}

.input-action:hover {
  background: var(--subtle);
  color: var(--text);
}

.aux-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 4px 0 18px;
  font-size: 12.8px;
  color: var(--text-2);
}

.remember-lbl {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  user-select: none;
}

.remember-lbl input {
  width: 15px;
  height: 15px;
  accent-color: var(--primary);
  cursor: pointer;
}

.forgot-hint {
  font-size: 12.2px;
  color: var(--muted);
}

.submit-btn {
  width: 100%;
  height: 43px;
  border: 1.5px solid var(--ink-ribbon);
  border-radius: 11px;
  background: linear-gradient(180deg, #433e4e 0%, #2e2c34 100%);
  color: #fffdf9;
  font-size: 14.5px;
  font-weight: 600;
  letter-spacing: 0.015em;
  cursor: pointer;
  box-shadow: 0 5px 14px -4px rgba(46, 44, 52, 0.36), inset 0 1px 0 rgba(255, 255, 255, 0.14);
  transition:
    background 0.15s ease,
    box-shadow 0.15s ease,
    transform 0.08s ease;
}

.submit-btn:hover:not(:disabled) {
  background: linear-gradient(180deg, #6c618a 0%, #584d74 100%);
  border-color: #4b4166;
  box-shadow: 0 7px 18px -4px rgba(88, 77, 116, 0.42), inset 0 1px 0 rgba(255, 255, 255, 0.18);
}

.submit-btn:active:not(:disabled) {
  transform: translateY(1px);
}

.submit-btn:disabled {
  opacity: 0.65;
  cursor: wait;
}

.demo-section {
  margin-top: 22px;
  padding-top: 18px;
  border-top: 1px dashed var(--border);
}

.demo-caption {
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 10px;
  text-align: center;
}

.demo-cards {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.demo-card {
  text-align: left;
  border: 1px solid var(--border);
  background: var(--subtle-2);
  border-radius: 11px;
  padding: 10px 12px;
  cursor: pointer;
  transition:
    border-color 0.15s ease,
    background-color 0.15s ease,
    box-shadow 0.15s ease,
    transform 0.12s ease;
}

.demo-card:hover {
  border-color: var(--primary-border);
  background: var(--primary-soft);
  transform: translateY(-1px);
  box-shadow: var(--shadow-xs);
}

.demo-card.selected {
  border-color: var(--primary);
  background: var(--primary-soft);
  box-shadow: 0 0 0 1px rgba(108, 97, 138, 0.22);
}

.dc-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
  margin-bottom: 2px;
}

.dc-sub {
  font-size: 11.6px;
  color: var(--muted);
  font-family: var(--mono);
}

.foot-note {
  margin-top: 22px;
  font-size: 12.4px;
  color: var(--muted);
  letter-spacing: 0.01em;
}

.register-btn {
  margin-top: 10px;
  width: 100%;
  height: 39px;
  border-radius: 10px;
  border: 1px solid var(--primary-border);
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-size: 13.3px;
  font-weight: 600;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}

.register-btn:hover {
  background: var(--primary);
  border-color: var(--primary);
  color: #ffffff;
}

.reg-form {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.reg-actions {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--border-subtle);
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
