import { computed, ref } from "vue";
import { defineStore } from "pinia";
import type {
  LoginRequest,
  TeacherRegisterRequest,
  UserProfileResponse,
  UserRole,
} from "@/types/api";
import { getMeApi, loginApi, registerTeacherApi } from "@/api/endpoints";
import {
  ApiHttpError,
  AUTH_TOKEN_STORAGE_KEY,
  AUTH_USER_STORAGE_KEY,
  notifyUnauthorized,
} from "@/api/http";

function readInitialToken(): { token: string | null; remember: boolean } {
  if (typeof window === "undefined") {
    return { token: null, remember: true };
  }
  const localToken = window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
  if (localToken) {
    return { token: localToken, remember: true };
  }
  const sessionToken = window.sessionStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
  if (sessionToken) {
    return { token: sessionToken, remember: false };
  }
  return { token: null, remember: true };
}

function readInitialUser(): UserProfileResponse | null {
  if (typeof window === "undefined") {
    return null;
  }
  const raw =
    window.localStorage.getItem(AUTH_USER_STORAGE_KEY) ??
    window.sessionStorage.getItem(AUTH_USER_STORAGE_KEY);
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (parsed && typeof parsed === "object") {
      const u = parsed as Record<string, unknown>;
      if (
        typeof u["id"] === "string" &&
        typeof u["username"] === "string" &&
        typeof u["display_name"] === "string" &&
        (u["role"] === "student" || u["role"] === "teacher" || u["role"] === "admin")
      ) {
        return {
          id: u["id"],
          username: u["username"],
          display_name: u["display_name"],
          student_no: typeof u["student_no"] === "string" ? u["student_no"] : null,
          phone: typeof u["phone"] === "string" ? u["phone"] : null,
          role: u["role"] as UserRole,
          created_at: typeof u["created_at"] === "string" ? u["created_at"] : null,
        };
      }
    }
  } catch {
    // 忽略损坏的本地缓存
  }
  return null;
}

export const useAuthStore = defineStore("auth", () => {
  const initial = readInitialToken();
  const token = ref<string | null>(initial.token);
  const rememberMe = ref<boolean>(initial.remember);
  const user = ref<UserProfileResponse | null>(readInitialUser());
  const initialized = ref<boolean>(false);

  let restorePromise: Promise<UserProfileResponse | null> | null = null;

  const isAuthenticated = computed<boolean>(() => Boolean(token.value && user.value));
  const role = computed<UserRole | null>(() => user.value?.role ?? null);

  function persistSession(
    nextToken: string,
    nextUser: UserProfileResponse,
    remember: boolean
  ): void {
    token.value = nextToken;
    user.value = nextUser;
    rememberMe.value = remember;
    initialized.value = true;

    if (typeof window !== "undefined") {
      window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
      window.localStorage.removeItem(AUTH_USER_STORAGE_KEY);
      window.sessionStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
      window.sessionStorage.removeItem(AUTH_USER_STORAGE_KEY);

      const targetStorage = remember ? window.localStorage : window.sessionStorage;
      targetStorage.setItem(AUTH_TOKEN_STORAGE_KEY, nextToken);
      targetStorage.setItem(AUTH_USER_STORAGE_KEY, JSON.stringify(nextUser));
    }
  }

  function updateAccessToken(nextToken: string): void {
    token.value = nextToken;
    if (typeof window !== "undefined") {
      const targetStorage = rememberMe.value ? window.localStorage : window.sessionStorage;
      targetStorage.setItem(AUTH_TOKEN_STORAGE_KEY, nextToken);
    }
  }

  function clearSession(): void {
    token.value = null;
    user.value = null;
    initialized.value = true;
    if (typeof window !== "undefined") {
      window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
      window.localStorage.removeItem(AUTH_USER_STORAGE_KEY);
      window.sessionStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
      window.sessionStorage.removeItem(AUTH_USER_STORAGE_KEY);
    }
  }

  if (typeof window !== "undefined") {
    window.addEventListener("storage", (ev: StorageEvent) => {
      if (ev.storageArea !== window.localStorage || !rememberMe.value) {
        return;
      }
      if (ev.key === null || (ev.key === AUTH_TOKEN_STORAGE_KEY && !ev.newValue)) {
        const hadToken = Boolean(token.value);
        token.value = null;
        user.value = null;
        initialized.value = true;
        if (hadToken) {
          notifyUnauthorized();
        }
        return;
      }
      if (ev.key === AUTH_TOKEN_STORAGE_KEY && ev.newValue && ev.newValue !== token.value) {
        token.value = ev.newValue;
        user.value = readInitialUser();
        initialized.value = false;
        void restoreSession();
      }
    });
  }

  async function login(
    payload: LoginRequest,
    remember = true
  ): Promise<UserProfileResponse> {
    const res = await loginApi(payload);
    persistSession(res.access_token, res.user, remember);
    return res.user;
  }

  async function registerTeacher(
    payload: TeacherRegisterRequest,
    remember = true
  ): Promise<UserProfileResponse> {
    const res = await registerTeacherApi(payload);
    persistSession(res.access_token, res.user, remember);
    return res.user;
  }

  async function restoreSession(): Promise<UserProfileResponse | null> {
    if (!token.value) {
      user.value = null;
      initialized.value = true;
      return null;
    }
    if (restorePromise) {
      return restorePromise;
    }

    restorePromise = (async () => {
      try {
        const profile = await getMeApi();
        if (token.value) {
          persistSession(token.value, profile, rememberMe.value);
        }
        initialized.value = true;
        return profile;
      } catch (err: unknown) {
        if (err instanceof ApiHttpError && (err.status === 401 || err.status === 403)) {
          clearSession();
          return null;
        }
        // 网络抖动或后端 5xx 临时不可用时：若有缓存 user 保持登录态；无缓存 user 时不锁死 initialized 以便重试
        if (user.value) {
          initialized.value = true;
        }
        return user.value;
      } finally {
        restorePromise = null;
      }
    })();

    return restorePromise;
  }

  function getHomePathForRole(targetRole?: UserRole | null): string {
    const effectiveRole = targetRole ?? user.value?.role;
    if (effectiveRole === "admin") return "/admin/dashboard";
    if (effectiveRole === "teacher") return "/teacher/queue";
    return "/hall";
  }

  return {
    token,
    user,
    rememberMe,
    initialized,
    isAuthenticated,
    role,
    login,
    registerTeacher,
    restoreSession,
    updateAccessToken,
    clearSession,
    getHomePathForRole,
  };
});
