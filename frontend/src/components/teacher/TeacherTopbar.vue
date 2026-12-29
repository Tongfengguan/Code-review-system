<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { getTeacherReviewQueueApi, getTeacherSetReviewQueueApi } from "@/api/endpoints";
import { useAuthStore } from "@/stores/auth";
import { useLogout } from "@/composables/useLogout";
import StudentImportDialog from "@/components/teacher/StudentImportDialog.vue";

export type TeacherTopbarTab = "queue" | "classes" | "bank" | "sets" | "assignments";

const props = withDefaults(
  defineProps<{
    activeTab: TeacherTopbarTab;
    pendingCount?: number | null;
  }>(),
  {
    pendingCount: null,
  }
);

const router = useRouter();
const authStore = useAuthStore();
const { handleLogout } = useLogout("已安全退出教师工作台");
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
    const [setRes, singleRes] = await Promise.all([
      getTeacherSetReviewQueueApi({
        status: "pending_teacher",
        page: 1,
        page_size: 1,
      }),
      getTeacherReviewQueueApi({
        status: "pending_teacher",
        page: 1,
        page_size: 1,
      }),
    ]);
    fetchedPendingCount.value =
      (setRes.pending_total_count || 0) + (singleRes.pending_total_count || 0);
  } catch {
    // 顶栏计数加载失败时不阻断主页面渲染
  }
}

const TAB_ROUTES: Record<TeacherTopbarTab, string> = {
  queue: "/teacher/queue",
  classes: "/teacher/classes",
  bank: "/teacher/bank",
  sets: "/teacher/sets",
  assignments: "/teacher/assignments",
};

function goTab(tab: TeacherTopbarTab): void {
  void router.push(TAB_ROUTES[tab]);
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
        <span class="brand-title">EduCode <span class="brand-sub">教师工作台</span></span>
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
          :class="{ active: activeTab === 'classes' }"
          @click="goTab('classes')"
        >
          <span>班级管理</span>
        </button>

        <button
          type="button"
          class="nav-btn"
          :class="{ active: activeTab === 'bank' }"
          @click="goTab('bank')"
        >
          <span>私有题库</span>
        </button>

        <button
          type="button"
          class="nav-btn"
          :class="{ active: activeTab === 'sets' }"
          @click="goTab('sets')"
        >
          <span>作业组卷</span>
        </button>

        <button
          type="button"
          class="nav-btn"
          :class="{ active: activeTab === 'assignments' }"
          @click="goTab('assignments')"
        >
          <span>公开题管理</span>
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
  min-height: 56px;
  height: auto;
  background: var(--topbar-bg);
  backdrop-filter: saturate(180%) blur(12px);
  border-bottom: 1.5px solid var(--border);
  padding: 6px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: nowrap;
  gap: 8px 10px;
  position: sticky;
  top: 0;
  z-index: 40;
}

.top-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
}

.brand {
  display: flex;
  align-items: center;
  gap: 9px;
  font-weight: 700;
  font-size: 15px;
  color: var(--text);
  letter-spacing: -0.015em;
  cursor: pointer;
  user-select: none;
  white-space: nowrap;
  flex-shrink: 0;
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
  align-items: center;
  gap: 3px;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: none;
}

.nav-tabs::-webkit-scrollbar {
  display: none;
}

.nav-btn {
  border: none;
  background: transparent;
  color: var(--text-2);
  height: 35px;
  padding: 0 11px;
  border-radius: 8px;
  font-size: 13.4px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  flex-shrink: 0;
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
  justify-content: flex-end;
  flex-wrap: nowrap;
  gap: 6px;
  font-size: 13px;
  color: var(--text-2);
  white-space: nowrap;
  flex-shrink: 0;
  margin-left: auto;
}

.teacher-chip {
  color: var(--text);
  padding: 4px 9px;
  border-radius: 999px;
  background: var(--subtle);
  border: 1px solid var(--border-subtle);
  font-size: 12.4px;
  white-space: nowrap;
}

.teacher-id {
  color: var(--muted);
  font-size: 11.8px;
  font-family: var(--mono);
}

@media (max-width: 1460px) {
  .teacher-id,
  .brand-sub {
    display: none;
  }

  .teacher-topbar {
    padding: 5px 12px;
    gap: 6px;
  }

  .nav-btn {
    padding: 0 8px;
    font-size: 12.6px;
    height: 32px;
  }

  .teacher-chip {
    padding: 3px 8px;
    font-size: 12px;
  }

  .top-right :deep(.ec-btn-sm) {
    padding: 0 7px;
    font-size: 11.8px;
    height: 28px;
  }
}

@media (max-width: 1120px) {
  .teacher-topbar {
    flex-wrap: wrap;
  }

  .top-left {
    flex-basis: 100%;
  }

  .top-right {
    width: 100%;
    flex-wrap: wrap;
    justify-content: flex-end;
    padding-top: 2px;
    border-top: 1px solid var(--border-subtle);
  }
}
</style>
