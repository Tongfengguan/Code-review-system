import { createPinia } from "pinia";
import { createApp } from "vue";
import {
  ElConfigProvider,
  ElDialog,
  ElDrawer,
  ElDropdown,
  ElDropdownItem,
  ElDropdownMenu,
  ElLoading,
  ElPagination,
  ElPopover,
  ElSelect,
  ElTooltip,
} from "element-plus";
import "element-plus/es/components/dialog/style/css";
import "element-plus/es/components/drawer/style/css";
import "element-plus/es/components/dropdown/style/css";
import "element-plus/es/components/loading/style/css";
import "element-plus/es/components/message/style/css";
import "element-plus/es/components/message-box/style/css";
import "element-plus/es/components/pagination/style/css";
import "element-plus/es/components/popover/style/css";
import "element-plus/es/components/select/style/css";
import "element-plus/es/components/tooltip/style/css";
import "@/styles/theme.css";

import App from "./App.vue";
import router from "./router";
import { registerHttpAuthHooks } from "@/api/http";
import { useAuthStore } from "@/stores/auth";

const app = createApp(App);
const pinia = createPinia();

app.use(pinia);
for (const plugin of [
  ElConfigProvider,
  ElDialog,
  ElDrawer,
  ElDropdown,
  ElDropdownItem,
  ElDropdownMenu,
  ElLoading,
  ElPagination,
  ElPopover,
  ElSelect,
  ElTooltip,
]) {
  app.use(plugin);
}
app.use(router);

const authStore = useAuthStore(pinia);
registerHttpAuthHooks({
  getToken: () => authStore.token,
  onUnauthorized: () => {
    authStore.clearSession();
    const current = router.currentRoute.value;
    if (current.name !== "login") {
      void router.replace({
        path: "/login",
        query: current.fullPath && current.fullPath !== "/" ? { redirect: current.fullPath } : undefined,
      });
    }
  },
});

app.mount("#app");
