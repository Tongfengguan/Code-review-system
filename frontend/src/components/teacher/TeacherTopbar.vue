<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { getTeacherReviewQueueApi } from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import StudentImportDialog from "@/components/teacher/StudentImportDialog.vue";

const props = withDefaults(
  defineProps<{
    activeTab: "queue" | "assignments";
    pendingCount?: number | null;
  }>(),
  {
    pendingCount: null,
  }
);

const router = useRouter();
const authStore = useAuthStore();
const fetchedPendingCount = ref<number | null>(null);
const importDialogOpen = ref<boolean>(false);

const effectivePendingCount = computed<number | null>(() => {
  if (props.pendingCount !== null && props.pendingCount !== undefined) {
    return props.pendingCount;
  }
  return fetchedPendingCount.value;
});

async function loadPendingBadgeCount(): Promise<void> {
  if (props.pendingCount !== null && props.pendingCount !== undefined) {
    return;
  }
  try {
    const res = await getTeacherReviewQueueApi({
      status: "pending_teacher",
      page: 1,
      page_size: 1,
    });
    fetchedPendingCount.value = res.pending_total_count;
  } catch {
    // 顶栏计数加载失败时不阻断主页面渲染
  }
}

function goTab(tab: "queue" | "assignments"): void {
  const target = tab === "queue" ? "/teacher/queue" : "/teacher/assignments";
  void router.push(target);
}

async function handleLogout(): Promise<void> {
  authStore.clearSession();
  ElMessage.success("已安全退出教师工作台");
  await router.replace("/login");
}

onMounted(() => {
  void loadPendingBadgeCount();
});
</script>

<template>
  <header class="teacher-topbar">
    <div class="top-left">
      <div class="brand" role="button" tabindex="0" @click="goTab('queue')">
        <div class="logo">师</div>
        <span>EduCode 教师工作台</span>
      </div>

      <nav class="nav-tabs" aria-label="教师端主导航">
        <button
          type="button"
          class="nav-btn"
          :class="{ active: activeTab === 'queue' }"
          @click="goTab('queue')"
        >
          <span>人工核验台</span>
          <span
            v-if="effectivePendingCount !== null"
            class="cnt-badge"
            :class="{ zero: effectivePendingCount === 0 }"
          >
            {{ effectivePendingCount }}
          </span>
        </button>

        <button
          type="button"
          class="nav-btn"
          :class="{ active: activeTab === 'assignments' }"
          @click="goTab('assignments')"
        >
          <span>作业发布与学情</span>
        </button>
      </nav>
    </div>

    <div class="top-right">
      <slot name="actions" />

      <button
        type="button"
        class="ec-btn ec-btn-sm"
        @click="importDialogOpen = true"
      >
        一键导入学生
      </button>

      <span v-if="authStore.user" class="teacher-chip">
        <strong>{{ authStore.user.display_name }}</strong> 老师
        <span class="teacher-id">（{{ authStore.user.username }}）</span>
      </span>

      <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="handleLogout">
        退出登录
      </button>
    </div>

    <StudentImportDialog v-model="importDialogOpen" />
  </header>
</template>

<style scoped>
.teacher-topbar {
  height: 56px;
  background: var(--topbar-bg);
  backdrop-filter: saturate(180%) blur(12px);
  border-bottom: 1.5px solid var(--border);
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  position: sticky;
  top: 0;
  z-index: 40;
}

.top-left {
  display: flex;
  align-items: center;
  gap: 22px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 9px;
  font-weight: 700;
  font-size: 15.5px;
  color: var(--text);
  letter-spacing: -0.015em;
  cursor: pointer;
  user-select: none;
}

.logo {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: linear-gradient(135deg, #433e4e 0%, #2e2c34 100%);
  color: #fffdf9;
  font-size: 12.5px;
  font-weight: 700;
  display: grid;
  place-items: center;
  box-shadow: 0 2px 8px rgba(46, 44, 52, 0.24), inset 0 1px 0 rgba(255, 255, 255, 0.14);
}

.nav-tabs {
  display: flex;
  gap: 4px;
}

.nav-btn {
  border: none;
  background: transparent;
  color: var(--text-2);
  height: 35px;
  padding: 0 13px;
  border-radius: 8px;
  font-size: 13.6px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.nav-btn:hover {
  background: var(--subtle);
  color: var(--text);
}

.nav-btn.active {
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.cnt-badge {
  background: linear-gradient(180deg, #786c99 0%, #655983 100%);
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  padding: 0 6.5px;
  border-radius: 999px;
  line-height: 18px;
  font-variant-numeric: tabular-nums;
}

.cnt-badge.zero {
  background: var(--subtle);
  color: var(--muted);
}

.top-right {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--text-2);
}

.teacher-chip {
  color: var(--text);
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--subtle);
  border: 1px solid var(--border-subtle);
  font-size: 12.6px;
}

.teacher-id {
  color: var(--muted);
  font-size: 11.8px;
  font-family: var(--mono);
}
</style>
