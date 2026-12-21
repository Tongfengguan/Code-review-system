import { createPinia } from "pinia";
import { createApp } from "vue";
import ElementPlus from "element-plus";
import "element-plus/dist/index.css";
import "@/styles/theme.css";

import App from "./App.vue";
import router from "./router";
import { registerHttpAuthHooks } from "@/api/http";
import { useAuthStore } from "@/stores/auth";

const app = createApp(App);
const pinia = createPinia();

app.use(pinia);
app.use(ElementPlus);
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
