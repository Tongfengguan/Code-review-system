import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { useAuthStore } from "@/stores/auth";

export function useLogout(message = "已安全退出登录") {
  const router = useRouter();
  const authStore = useAuthStore();

  async function handleLogout(): Promise<void> {
    authStore.clearSession();
    ElMessage.success(message);
    await router.replace("/login");
  }

  return { handleLogout };
}
