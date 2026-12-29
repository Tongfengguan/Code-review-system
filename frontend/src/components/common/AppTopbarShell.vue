<script setup lang="ts">
import AppIcon from "@/components/AppIcon.vue";

export type StudentNavKey = "assignments" | "problems" | "profile";

withDefaults(
  defineProps<{
    activeNav: StudentNavKey;
    displayName?: string;
    identityNo?: string;
    courseTag?: string;
    brandClickable?: boolean;
    isTeacher?: boolean;
    assignmentsLabel?: string;
  }>(),
  {
    displayName: "",
    identityNo: "",
    courseTag: "",
    brandClickable: false,
    isTeacher: false,
    assignmentsLabel: "课程作业",
  }
);

const emit = defineEmits<{
  (e: "navigate", nav: StudentNavKey): void;
  (e: "brand-click"): void;
  (e: "profile-click"): void;
  (e: "logout"): void;
}>();
</script>

<template>
  <header class="st-topbar">
    <div class="st-topbar-inner">
      <div class="st-left">
        <button
          v-if="brandClickable"
          type="button"
          class="st-brand st-brand-btn"
          @click="emit('brand-click')"
        >
          <span class="st-logo">&lt;/&gt;</span>
          <span>EduCode</span>
          <span v-if="courseTag" class="st-course-tag">{{ courseTag }}</span>
        </button>
        <div v-else class="st-brand">
          <div class="st-logo">&lt;/&gt;</div>
          <span>EduCode</span>
          <span v-if="courseTag" class="st-course-tag">{{ courseTag }}</span>
        </div>

        <nav class="st-nav" aria-label="学生端主导航">
          <button
            type="button"
            class="st-nav-item"
            :class="{ active: activeNav === 'assignments' }"
            @click="emit('navigate', 'assignments')"
          >
            <AppIcon name="book-open" :size="14" />
            <span>{{ assignmentsLabel }}</span>
          </button>
          <button
            type="button"
            class="st-nav-item"
            :class="{ active: activeNav === 'problems' }"
            @click="emit('navigate', 'problems')"
          >
            <AppIcon name="file-code" :size="14" />
            <span>公开题库</span>
          </button>
          <button
            v-if="!isTeacher"
            type="button"
            class="st-nav-item"
            :class="{ active: activeNav === 'profile' }"
            @click="emit('navigate', 'profile')"
          >
            <AppIcon name="user" :size="14" />
            <span>个人中心</span>
          </button>
        </nav>
      </div>

      <div class="st-right">
        <button
          v-if="displayName && !isTeacher"
          type="button"
          class="st-user-chip"
          title="进入个人中心"
          @click="emit('profile-click')"
        >
          <span class="st-avatar-dot" aria-hidden="true">{{ displayName.slice(0, 1) }}</span>
          <span>{{ displayName }}</span>
          <span v-if="identityNo" class="st-user-no">{{ identityNo }}</span>
        </button>
        <span v-else-if="displayName" class="st-user-plain">{{ displayName }}</span>
        <slot name="right-actions"></slot>
        <button type="button" class="ec-btn ec-btn-ghost ec-btn-sm" @click="emit('logout')">
          退出
        </button>
      </div>
    </div>
  </header>
</template>

<style scoped>
.st-topbar {
  height: 56px;
  background: var(--topbar-bg);
  backdrop-filter: saturate(180%) blur(12px);
  border-bottom: 1.5px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 30;
}

.st-topbar-inner {
  max-width: 1180px;
  height: 100%;
  margin: 0 auto;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.st-left {
  display: flex;
  align-items: center;
  gap: 20px;
  min-width: 0;
}

.st-brand {
  display: flex;
  align-items: center;
  gap: 9px;
  font-weight: 700;
  font-size: 15.5px;
  color: var(--text);
  letter-spacing: -0.015em;
}

.st-brand-btn {
  border: none;
  background: transparent;
  padding: 0;
  cursor: pointer;
}

.st-logo {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: linear-gradient(135deg, #433e4e 0%, #2e2c34 100%);
  color: #fffdf9;
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  display: grid;
  place-items: center;
  box-shadow: 0 2px 8px rgba(46, 44, 52, 0.24);
}

.st-course-tag {
  font-weight: 500;
  color: var(--muted);
  font-size: 12.6px;
  padding-left: 10px;
  border-left: 1px solid var(--border);
  white-space: nowrap;
}

.st-nav {
  display: flex;
  align-items: center;
  gap: 3px;
}

.st-nav-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--text-2);
  font-size: 13.4px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.st-nav-item:hover {
  background: var(--subtle);
  color: var(--text);
}

.st-nav-item.active {
  background: var(--primary-soft);
  color: var(--primary-hover);
  font-weight: 600;
}

.st-right {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13.2px;
  color: var(--text-2);
}

.st-user-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 10px 4px 5px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface);
  color: var(--text);
  font-weight: 600;
  cursor: pointer;
  font-size: 12.8px;
  transition: background-color 0.14s, border-color 0.14s, box-shadow 0.14s;
}

.st-user-plain {
  font-size: 12.8px;
  font-weight: 600;
  color: var(--text);
  padding: 5px 11px;
}

.st-user-chip:hover {
  background: var(--subtle-2);
  border-color: var(--border-strong);
  box-shadow: var(--shadow-xs);
}

.st-avatar-dot {
  width: 22px;
  height: 22px;
  border-radius: 999px;
  background: linear-gradient(135deg, #6c618a 0%, #8e82ad 100%);
  color: #ffffff;
  font-size: 11.5px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.st-user-no {
  font-weight: 500;
  font-family: var(--mono);
  font-size: 11.8px;
  color: var(--muted);
}

@media (max-width: 900px) {
  .st-course-tag {
    display: none;
  }
  .st-topbar {
    height: auto;
    padding: 8px 0;
  }
  .st-topbar-inner {
    flex-wrap: wrap;
  }
}
</style>
