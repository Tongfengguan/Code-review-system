# 面向课程作业的 AI 代码评审系统 — 自动开发推进账本 (PROGRESS.md)

> 本文件由定时总控自动化任务（`EduCode Daily Auto-Builder`）维护，记录各波次（Wave）完成进度、实测门禁结果与外部环境阻塞项。

## 当前阻塞项 (BLOCKERS)

1. **Docker Desktop 尚未启动**：`sandbox/Dockerfile` 与 `docker-compose.yml` 已编写完毕，但下次定时运行进入 **Wave 1（沙箱构建跑测 & PostgreSQL 16 建库迁移）** 前，请先在宿主机启动 **Docker Desktop**（下一轮总控启动时将自动补跑 `docker build -t educode-sandbox:alpine ./sandbox` 与 `docker compose up -d`）。
   - *注：`Code review system/.env` 已就绪并配置 `LLM_API_KEY`（已被 `.gitignore` 忽略保护）。*

---

## 波次推进总表 (DAG Waves)

### Wave 0：工程底座、沙箱镜像定义与 4 大核心契约冻结（对应 Phase 0）
- [x] Monorepo 目录骨架（`backend/`、`sandbox/`、`frontend/`、`datasets/`、`scripts/`、`tests/`）、`.env.example`、`docker-compose.yml`
- [x] `sandbox/Dockerfile`（`educode-sandbox:alpine` 多语言非特权镜像定义）
- [x] `backend/pyproject.toml` 与 `.venv` 虚拟环境依赖安装
- [x] `frontend/package.json`、Vite `/api` 不缓冲 SSE 代理配置与 `npm install`
- [x] 核心契约冻结：`backend/review_engine/schemas.py`、`backend/app/schemas/`、`frontend/src/types/api.ts` 及 L1/L2 边界单元测试（`tests/test_schemas.py`，49 passed）
- [ ] **待 Docker Desktop 启动后首步自动补跑**：构建并冒烟验证 `educode-sandbox:alpine` 镜像（`docker build -t educode-sandbox:alpine ./sandbox`）

### Wave 1：四轨零冲突并行开发（对应 Phase 1~5 解耦模块）— **【下一轮待执行】**
- [ ] **Track A（沙箱与题库样本）**：`sandbox/exec_runner.py`、`backend/review_engine/sandbox_runner.py`、`datasets/seed_assignments.json`、`datasets/eval_20_samples.jsonl`、`SEC-01`~`SEC-06` 安全基线测试
- [ ] **Track B（AI 护栏与客户端）**：`truncator.py`、`guardrails.py`（双语防泄露扫描器 + 安全模板）、真实 DeepSeek `llm_client.py` 及确定性单测
- [ ] **Track C（5 表数据库与 12 个常规 API）**：5 表 ORM + 3 个部分唯一索引、Alembic 异步迁移、`pwdlib`+JWT、种子导入脚本、12 个非 SSE 接口与测试
- [ ] **Track D（前端底座与双端页面）**：`http.ts`、`sseClient.ts`、Pinia/Router、按需懒加载 Monaco + `MonacoAnnotationBridge`、`markdown-it`+`DOMPurify`、双端 5 大核心页面 + 单题学情统计子页

### Wave 2：4 步流水线总装与两段短事务流式接口（对应 Phase 2~3 收口）
- [ ] `static_analyzer.py`（Python `ast+ruff` + 容器内 C/C++ `-fsyntax-only`）与 `pipeline.py` 4 步单向流水线总装 + 真实 DeepSeek 冒烟验证
- [ ] `dry-run`（0 LLM）与两段短事务 POST-SSE（流式期 0 DB 连接、15s 心跳、`SELECT ... FOR UPDATE` 置 `superseded`、3 分钟僵尸态巡检）+ `FN-01`~`FN-08`

### Wave 3：双端全链路联调与 20 份轻量对比评测收口（对应 Phase 5~6）
- [ ] 前后端全链路回归（`FN-01`~`FN-08` + `SEC-01`~`SEC-06` + 沙箱容器 0 残留 + 前端构建）
- [ ] `scripts/` 下 20 份样本轻量对比评测脚本执行与统计报告输出

---

## 历史运行记录

### 2026-12-15（试跑首轮 · Wave 0）
- **完成内容**：初始化 Monorepo 骨架、`.env.example`、`docker-compose.yml`、`sandbox/Dockerfile`；安装前后端依赖；冻结 `backend/review_engine/schemas.py`、`backend/app/schemas/` 与 `frontend/src/types/api.ts`。
- **验收门禁结果**：
  - `ruff check`：`All checks passed!`
  - `pytest`：`49 passed`
  - `npx vue-tsc --noEmit`：0 errors
  - `npm run build`：构建通过
- **下一步计划**：启动 Docker Desktop 后，下一轮先补跑 `educode-sandbox:alpine` 镜像构建冒烟，随即并行推进 Wave 1 四轨开发（即使 Docker 未开，Track B 与 Track D 也可先行无阻塞推进）。
