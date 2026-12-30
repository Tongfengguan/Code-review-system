import { createRouter, createWebHistory, type RouteRecordRaw } from "vue-router";
import type { UserRole } from "@/types/api";
import { useAuthStore } from "@/stores/auth";

declare module "vue-router" {
  interface RouteMeta {
    requiresAuth?: boolean;
    role?: UserRole;
    allowedRoles?: UserRole[];
    title?: string;
  }
}

const routes: RouteRecordRaw[] = [
  {
    path: "/",
    name: "root",
    redirect: () => {
      const authStore = useAuthStore();
      if (!authStore.token) return "/login";
      return authStore.getHomePathForRole();
    },
  },
  {
    path: "/login",
    name: "login",
    component: () => import("@/views/LoginView.vue"),
    meta: {
      requiresAuth: false,
      title: "登录 · EduCode 代码作业平台",
    },
  },
  {
    path: "/hall",
    name: "student-hall",
    component: () => import("@/views/AssignmentHallView.vue"),
    meta: {
      requiresAuth: true,
      role: "student",
      title: "班级作业大厅 · EduCode 代码作业平台",
    },
  },
  {
    path: "/sets/:setId",
    name: "student-set-detail",
    component: () => import("@/views/StudentSetDetailView.vue"),
    meta: {
      requiresAuth: true,
      role: "student",
      title: "套题作答与提交 · EduCode 代码作业平台",
    },
  },
  {
    path: "/problems",
    name: "public-problems",
    component: () => import("@/views/PublicProblemsView.vue"),
    meta: {
      requiresAuth: true,
      allowedRoles: ["student", "teacher"],
      title: "公开题目列表 · EduCode 代码作业平台",
    },
  },
  {
    path: "/profile",
    name: "student-profile",
    component: () => import("@/views/StudentProfileView.vue"),
    meta: {
      requiresAuth: true,
      role: "student",
      title: "个人中心 · EduCode 代码作业平台",
    },
  },
  {
    path: "/workbench/:assignmentId",
    name: "student-workbench",
    component: () => import("@/views/StudentWorkbenchView.vue"),
    meta: {
      requiresAuth: true,
      role: "student",
      title: "编码与评审工作台 · EduCode 代码作业平台",
    },
  },
  {
    path: "/teacher/queue",
    name: "teacher-queue",
    component: () => import("@/views/TeacherReviewQueueView.vue"),
    meta: {
      requiresAuth: true,
      role: "teacher",
      title: "人工核验台 · EduCode 教师工作台",
    },
  },
  {
    path: "/teacher/classes",
    name: "teacher-classes",
    component: () => import("@/views/TeacherClassesView.vue"),
    meta: {
      requiresAuth: true,
      role: "teacher",
      title: "班级管理 · EduCode 教师工作台",
    },
  },
  {
    path: "/teacher/bank",
    name: "teacher-bank",
    component: () => import("@/views/TeacherProblemBankView.vue"),
    meta: {
      requiresAuth: true,
      role: "teacher",
      title: "私有题库 · EduCode 教师工作台",
    },
  },
  {
    path: "/teacher/sets",
    name: "teacher-sets",
    component: () => import("@/views/TeacherSetsView.vue"),
    meta: {
      requiresAuth: true,
      role: "teacher",
      title: "作业组卷与发布 · EduCode 教师工作台",
    },
  },
  {
    path: "/teacher/sets/:setId/stats",
    name: "teacher-set-stats",
    component: () => import("@/views/TeacherSetStatsView.vue"),
    meta: {
      requiresAuth: true,
      role: "teacher",
      title: "套题分班学情 · EduCode 教师工作台",
    },
  },
  {
    path: "/teacher/assignments",
    name: "teacher-assignments",
    component: () => import("@/views/TeacherAssignmentManageView.vue"),
    meta: {
      requiresAuth: true,
      role: "teacher",
      title: "公开题管理 · EduCode 教师工作台",
    },
  },
  {
    path: "/teacher/assignments/:assignmentId/stats",
    name: "teacher-assignment-stats",
    component: () => import("@/views/TeacherAssignmentStatsView.vue"),
    meta: {
      requiresAuth: true,
      role: "teacher",
      title: "单题学情统计 · EduCode 教师工作台",
    },
  },
  {
    path: "/admin/dashboard",
    name: "admin-dashboard",
    component: () => import("@/views/AdminDashboardView.vue"),
    meta: {
      requiresAuth: true,
      role: "admin",
      title: "系统运维看板 · EduCode 管理后台",
    },
  },
  {
    path: "/admin/users",
    name: "admin-users",
    component: () => import("@/views/AdminUsersView.vue"),
    meta: {
      requiresAuth: true,
      role: "admin",
      title: "账号管理 · EduCode 管理后台",
    },
  },
  {
    path: "/:pathMatch(.*)*",
    name: "not-found",
    redirect: "/",
  },
];

const router = createRouter({
  history: createWebHistory(),
  routes,
});

router.beforeEach(async (to) => {
  const authStore = useAuthStore();

  if (authStore.token && !authStore.initialized) {
    await authStore.restoreSession();
  }

  if (to.meta.title && typeof document !== "undefined") {
    document.title = to.meta.title;
  }

  if (to.name === "login") {
    if (authStore.isAuthenticated) {
      return authStore.getHomePathForRole();
    }
    return true;
  }

  if (to.meta.requiresAuth) {
    if (!authStore.isAuthenticated || !authStore.user) {
      return {
        path: "/login",
        query: to.fullPath && to.fullPath !== "/" ? { redirect: to.fullPath } : undefined,
      };
    }

    if (to.meta.role && authStore.user.role !== to.meta.role) {
      return authStore.getHomePathForRole(authStore.user.role);
    }
    if (to.meta.allowedRoles && !to.meta.allowedRoles.includes(authStore.user.role)) {
      return authStore.getHomePathForRole(authStore.user.role);
    }
  }

  return true;
});

export default router;
