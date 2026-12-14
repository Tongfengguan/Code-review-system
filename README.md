# 面向课程作业的 AI 代码评审系统（Code Review System）

“AI 初审把关 + 教师人工终审”人机协同课程代码作业评审系统，支持 **Python 3（函数模式）** 与 **C / C++（`main()` 标准输入输出单文件模式）**。

## 核心架构

- **后端（`backend/app/`）**：FastAPI + SQLAlchemy 2.0 Async + PostgreSQL 16 + Alembic + JWT / `pwdlib` + 两段短事务 POST-SSE
- **轻量 AI 评审内核（`backend/review_engine/`）**：4 步确定性单向流水线（0 Token 静态取证短路 → 单容器加固沙箱跑测 → 固定首尾截断 + DeepSeek 单轮结构化评审 → L1/L2 确定性防答案泄露护栏）
- **加固沙箱（`sandbox/`）**：单容器多语言镜像 `educode-sandbox:alpine`（非特权只读、无网、PID/内存/CPU 硬限额、宿主机外置断言与隐藏用例脱敏）
- **前端（`frontend/`）**：Vue 3 + TypeScript + Pinia + Vue Router + Element Plus + 路由级懒加载 Monaco Editor

## 开发规范

详见仓库根目录 [GEMINI.md](./GEMINI.md)。
