# GEMINI.md — 面向课程作业的 AI 代码评审系统开发规则

本文件为本仓库的**最高优先级开发规范与工程红线（Single Source of Truth）**。所有代码实现、重构、测试与提交均须严格遵守本规则；凡涉及需求与架构细节，以 `设计文档/面向课程作业的AI代码评审系统的设计与实现_详细设计文档.md` 及 `项目开发指导文档/phase_0.md` ~ `phase_6.md` 为准。

---

## 1. 项目定位、技术基线与严格裁剪红线

### 1.1 系统定位与研发配比
- **定位**：“AI 初审把关 + 教师人工终审”人机协同课程代码作业评审系统。
- **支持语言与模式**：
  - **Python 3**：函数模式（按 `entry_signature` 调用学生入口函数）。
  - **C / C++**：`main()` 标准输入输出（stdin/stdout）单文件模式（C11 / C++17）。
- **研发配比约束**：50% 师生业务闭环与前后端工程 + 35% 轻量 AI 评审内核与加固沙箱 + 15% 系统测试与 20 份轻量对比评测。

### 1.2 锁定技术栈
- **后端**：Python 3.11+、FastAPI、`asyncio`、Pydantic v2、SQLAlchemy 2.0 Async（`expire_on_commit=False`）、`asyncpg`、Alembic（`async` 模板）、`pyjwt`、`pwdlib[argon2,bcrypt]`、`docker`（`docker-py`）、`openai`（`AsyncOpenAI`）、`ruff`、`pytest`、`pytest-asyncio`。
- **数据库**：PostgreSQL 16（通过 `docker-compose.yml` 本地运行）。
- **沙箱镜像**：单容器定制镜像 `educode-sandbox:alpine`（基于 `python:3.11-alpine`，仅安装 `gcc g++ musl-dev`，非特权用户 `1000:1000`）。
- **前端**：Vue 3（`<script setup lang="ts">`）+ TypeScript + Pinia + Vue Router + Vite + **UI 组件库（Element Plus）** + 路由级懒加载 Monaco Editor（Python / C / C++）+ `markdown-it` + `DOMPurify`。
- **主力大模型**：**DeepSeek**（OpenAI 兼容接口，如 `LLM_BASE_URL=https://api.deepseek.com`、`LLM_MODEL=deepseek-chat`），通过 `.env` 注入配置。

### 1.3 严格裁剪红线（严禁过度设计）
以下特性已被设计文档明确裁剪，**禁止以任何理由引入**：
- ❌ Redis、Celery、RabbitMQ、独立 Worker 进程池、跨进程工具服务器（MCP/RPC Server）。
- ❌ 多轮自主探测 Agent 循环、动态分层 Token 预算器、额外二审/复核大模型。
- ❌ C/C++ 函数级反射驱动、多文件/多模块工程、`tree-sitter`、`libclang`、Valgrind。
- ❌ 已停更的 `passlib`（必须使用 `pwdlib`）。
- ❌ 超过设计文档范围的新增物理数据表（必须严格维持 5 张核心物理表）。

---

## 2. 开发环境基线（Windows 原生 PowerShell + Docker Desktop）

本项目在 **Windows 原生 PowerShell + Docker Desktop** 环境下开发与运行，必须遵守以下跨平台兼容规范：

1. **Shell 与脚本规范**：
   - 所有命令与脚本需兼容 Windows PowerShell 5.1+（不使用仅限 Bash 的 `&&`/`||` 链式语法、不依赖 `rm -rf`/`grep`/`head` 等 POSIX 命令）。
   - 优先编写跨平台 Python 脚本（置于 `scripts/`）替代 `.sh` 脚本。
2. **临时运行目录与路径兼容**：
   - `EDUCODE_RUNTIME_DIR` 不得硬编码 POSIX `/tmp/educode_runtime`，默认回退为 `Path(tempfile.gettempdir()) / "educode_runtime"`，并可通过 `.env` 覆盖。
   - 传给 Docker Desktop `volumes` 挂载的宿主机路径必须使用 `str(path.resolve())`，并做好读写权限与清理（Windows 上若文件句柄未释放可能导致删除失败，需确保先关闭文件句柄并做好异常容错清理）。
3. **换行符与输出比对兼容**：
   - 写入沙箱的源码与输入文件统一使用 UTF-8 与 LF（`\n`）换行符，避免 Windows CRLF（`\r\n`）导致容器内 `gcc`/Python 行号偏移或 `stdin`/`stdout` 比对失败。
   - `sandbox_runner` 与 `exec_runner.py` 处理文本输出时统一归一化 `\r\n` 为 `\n`。

---

## 3. 目录结构与模块边界

```text
.
├── backend/
│   ├── app/                  # FastAPI 业务网关、JWT 鉴权、5 表 ORM、状态机与 15 个 API
│   │   ├── api/              # 路由层（auth / assignments / submissions / review_stream / teacher_* / leaderboard）
│   │   ├── core/             # config.py / security.py / database.py
│   │   ├── models/           # 5 张核心物理表 ORM
│   │   ├── services/         # 业务逻辑与两段短事务编排
│   │   └── scripts/          # seed_db.py 等数据库脚本
│   ├── review_engine/        # 独立轻量 AI 评审内核子包（进程内直调，零 Web/ORM 依赖）
│   │   ├── schemas.py        # 核心 Pydantic 契约与 L1 校验规则
│   │   ├── static_analyzer.py
│   │   ├── sandbox_runner.py
│   │   ├── truncator.py
│   │   ├── llm_client.py
│   │   ├── guardrails.py     # L1 错误解析 + L2 双语防泄露扫描器 + 安全模板
│   │   └── pipeline.py       # 4 步确定性单向流水线
│   ├── alembic/              # Alembic 异步迁移脚本
│   └── pyproject.toml
├── sandbox/
│   ├── Dockerfile            # educode-sandbox:alpine 多语言加固镜像
│   └── exec_runner.py        # 容器内零第三方依赖双语言执行器
├── frontend/                 # Vue 3 + TS + Pinia + Element Plus + Monaco
│   └── src/
│       ├── types/api.ts      # 与后端严格对齐的 TypeScript 镜像类型
│       ├── api/              # http.ts / sseClient.ts
│       ├── stores/
│       ├── router/
│       ├── components/
│       └── views/            # 师生双端 5 大核心页面 + 单题学情统计子页
├── datasets/                 # seed_assignments.json / eval_20_samples.jsonl
├── scripts/                  # 离线验证与 20 份轻量对比评测脚本
├── tests/                    # FN-01~08 功能测试、SEC-01~06 安全测试与单元测试
├── docker-compose.yml        # PostgreSQL 16 本地开发编排
└── .env.example              # 环境变量模板（严禁提交真实 .env）
```

**边界纪律**：
- `backend/review_engine/` 必须保持纯净，**禁止导入 `fastapi`、`sqlalchemy` 或 `backend/app/` 下任何模块**。
- 每次修改契约（Schema / 5 表字段 / 15 个接口 / SSE 事件格式），必须同步更新 `backend/review_engine/schemas.py` 与 `frontend/src/types/api.ts`。

---

## 4. 安全与加固沙箱红线（不可妥协）

1. **密钥与环境变量隔离**：
   - `LLM_API_KEY`、`JWT_SECRET`、`DATABASE_URL` 等敏感配置仅驻留宿主机后端进程，**严禁透传进任何 Docker 容器**，严禁硬编码到源码或提交至 Git。
2. **容器加固参数强制项**（所有沙箱运行与 C/C++ 容器化静态检查均须复用同一套加固封装）：
   - `network_mode="none"`
   - `cap_drop=["ALL"]`
   - `security_opt=["no-new-privileges:true"]`
   - `read_only=True`
   - `user="1000:1000"`
   - `pids_limit=64`
   - `mem_limit="256m"`、`memswap_limit="256m"`
   - `nano_cpus=500_000_000`
   - `tmpfs={"/tmp": "rw,noexec,nosuid,nodev,size=32m"}`（C/C++ 额外挂载 `"/build": "rw,nosuid,nodev,size=32m,uid=1000,gid=1000"`）
   - 统一标签 `labels={"educode.sandbox": "true", "educode.run_id": run_id}`
3. **资源回收与超时强杀**：
   - 外层必须使用 `asyncio.wait_for(..., timeout=timeout_sec)` 实施挂钟超时强杀（`container.kill()`）；C/C++ 编译阶段与 `-fsyntax-only` 静态检查阶段同样受限额与超时保护（`<= 5s`，带 `-fmax-errors=5`）。
   - `finally` 块中无条件执行 `container.remove(force=True)` 并清理宿主机临时文件；配合后台定时巡检清理存活超 60s 的孤儿容器。
4. **物理防作弊与隐藏用例脱敏**：
   - 写入容器 `/runner_input/cases.json` 前必须彻底剥离所有 `expected` 字段；断言全部在宿主机内存中完成（Python 严格区分 `bool` 与 `int`，防 `True == 1` 误判）。
   - 所有 `is_public=False` 隐藏用例在学生端接口、AI Prompt 与评审报告中一律脱敏为 `[HIDDEN_CASE_REDACTED]`。
   - 学生端拉取作业详情时自动剔除隐藏用例及其期望输出。
5. **路径穿越防护**：
   - 禁止文件名包含 `/`、`\`、`..`，经 `Path.resolve()` 与 `is_relative_to(RUNTIME_DIR)` 双重校验，违者抛出 `ERR_PATH_TRAVERSAL`。
6. **C/C++ 静态检查强制容器化**：
   - 严禁在宿主机直接执行 `gcc`/`g++` 解析学生源码，必须在无网只读容器内执行 `-fsyntax-only`。

---

## 5. 数据库、状态机与两段短事务规范

1. **5 表模型与约束**：
   - 严格维护 `users`、`assignments`、`submissions`、`review_reports`、`teacher_reviews` 五张表及 Alembic 异步迁移。
   - `submissions` 必须建立 3 个部分唯一索引：
     - `uq_sub_one_correct_per_stu`（防同一生同题重复标 `correct`）
     - `uq_sub_one_pending_per_stu`（防重复入队 `pending_teacher`）
     - `uq_sub_one_reviewing_per_stu`（防并发双击同时拉起多个 `ai_reviewing`）
   - 全局会话工厂必须开启 `async_sessionmaker(..., expire_on_commit=False)`。
2. **两段短事务 POST-SSE**：
   - **短事务 1**：校验截止时间、`correct` 锁定、并发 `ai_reviewing` 冲突，写入 `submissions(status='ai_reviewing')` 后**立即提交并关闭 DB 会话**。
   - **流式运行期（0 DB 连接占用）**：获取全局 `asyncio.Semaphore(4)` 限流，每 15s 发送 `: keep-alive\n\n` 心跳，监听 `request.is_disconnected()` 及时取消。
   - **短事务 2**：落库 `review_reports`。若满足过审条件（非短路、非签名门控且 `overall_score >= ai_pass_threshold`），**必须先对同生同题旧 `pending_teacher` 行加 `SELECT ... FOR UPDATE` 行锁、将其更新为 `superseded` 并执行 `await session.flush()`**，再将本次提交更新为 `pending_teacher`；否则置 `ai_rejected`。
   - **异常与僵尸态兜底**：`finally` 捕获取消或异常执行补偿短事务将记录置 `failed`；后端启动及定时巡检协程自动回收超过 3 分钟仍停留在 `ai_reviewing` 的僵尸记录（置为 `failed`）。
3. **试运行（Dry-Run）约束**：
   - `POST /api/v1/assignments/{id}/dry-run` 严格 0 LLM 调用、仅跑公开用例、不写入 `submissions` 表。

---

## 6. AI 评审内核与 DeepSeek 接入规范

1. **4 步确定性单向流水线**：
   - `Step 1`：0 Token 前置取证（Python: `ast.parse` + `ruff --isolated`；C/C++: 容器内 `gcc/g++ -fsyntax-only`），语法/编译/签名错误立即短路返回。
   - `Step 2`：单容器加固沙箱跑测 + 宿主机外置断言与隐藏用例脱敏。
   - `Step 3`：固定长度首尾截断（默认头 600 + 尾 450 字符）+ 抗注入隔离标签 + 单轮结构化生成。
   - `Step 4`：纯本地 0 Token L1（Pydantic 结构/行号/总分/证据锚定）+ L2（`ASTLeakageScanner` / `CLikeLeakageScanner`）防泄露校验；首次违规回注具体 `GuardrailViolation` 定向重试 1 次；二次仍涉 L2 泄露则保留 `diagnosis` 并用安全模板整段替换引导语；上游异常或连续 L1 失败触发确定性降级（`is_degraded=True`）。
2. **DeepSeek 客户端与真实 API 策略**：
   - `AsyncLLMClient` 封装 `AsyncOpenAI(max_retries=0, timeout=25.0)`（必须关闭 SDK 默认重试），外层实现最多 3 次 Full Jitter 指数退避重试，并做轻量 Markdown JSON 围栏剥离容错。
   - **仅调用真实 DeepSeek API**：不编写伪造结果的 `MockLLMProvider` 替代大模型评审流程；涉及大模型生成的冒烟测试、集成测试与 20 份评测均直接调用真实 DeepSeek API（需在 `.env` 配置有效 `LLM_API_KEY`）。纯本地确定性模块（静态分析、截断器、L1/L2 护栏、沙箱安全、CRUD/状态机）仍保持独立单元测试。
3. **防护栏过拟合红线**：
   - `datasets/eval_20_samples.jsonl` 前置驱动开发时，**严禁针对评测样本中的具体变量名、函数名或题面文本写死特判规则**，必须保持脱离变量名交集的通用 AST / 词法防泄露检测能力。

---

## 7. 前端工程与交互规范

1. **组件库与视觉对齐**：
   - 统一引入 **Element Plus** 作为基础组件库（表格、抽屉、弹窗、标签、表单、消息提示等），页面布局、信息层级与交互流程严格对齐 `原型预览/登录页.html`、`学生端.html`、`教师端.html`。
   - 样式采用组件库主题变量 + Vue `<style scoped>`，禁止混用多套 UI 库。
2. **POST-SSE 消费与取消**：
   - 使用原生 `fetch` + `ReadableStream` + `TextDecoder({ stream: true })` + `AbortController` 封装 `frontend/src/api/sseClient.ts`，正确忽略 `: keep-alive` 心跳并防止中文跨 Chunk 乱码。
3. **Monaco Editor 与安全渲染**：
   - 路由级按需懒加载 `monaco-editor`，注册 Python / C / C++ 高亮。
   - `MonacoAnnotationBridge` 必须通过 `model.uri` 隔离 Hover、禁用命令链接（`isTrusted: false`、`supportHtml: false`），在组件卸载及 `VersionDiffModal` 关闭时严格调用 `dispose()` 销毁实例与临时 `ITextModel`。
   - AI 总结 Markdown 渲染强制使用 `markdown-it({ html: false })` + `DOMPurify.sanitize(dirty, { USE_PROFILES: { html: true } })` 严防 XSS。
4. **类型安全**：
   - 前端禁止滥用 `any`，所有接口请求与 SSE 载荷均引用 `frontend/src/types/api.ts`，提交前须通过 `npx vue-tsc --noEmit`。

---

## 8. 开发推进节奏与验收门禁

严格按照文档建议的**“契约冻结 → 最小垂直切片先行 → 四轨并行与双语扩展 → Eval-Driven TDD 收口”**推进：

1. **Phase 0（契约冻结与骨架）**：先搭建 Monorepo、构建并验证 `educode-sandbox:alpine` 镜像、冻结 `schemas.py` / 5 表结构 / 15 接口 / `frontend/src/types/api.ts`。
2. **最小垂直切片先行（Thin Vertical Slice）**：尽早用 1 道 Python 题打通“后端 POST-SSE 流式接口 ↔ 前端 Monaco 工作台”，提前消除行号偏移与 SSE 协议分歧。
3. **Eval-Driven TDD**：在 Phase 1 建题库时同步产出 `datasets/eval_20_samples.jsonl`（2 道 Python + 2 道 C/C++，每题 5 份），供后续护栏回归与 Phase 6 一键评测复用。
4. **Python 主干优先，C/C++ 独立分支扩展**：按 `language` 枚举清晰分发，互不侵入。
5. **验收门禁（Definition of Done）**：
   - 每个模块完成后必须运行对应检查并全部绿灯：后端 `ruff check` + `pytest`，前端 `npx vue-tsc --noEmit` + `npm run build`，沙箱相关改动必须复测 `SEC-01`~`SEC-06` 且确认 `docker ps -a -f label=educode.sandbox=true` 残留为 `0`。

---

## 9. Git 提交规范与 AI 协作纪律

### 9.1 Git Commit 规范
所有提交信息必须严格遵循以下格式：

```text
# 格式: 类型: 简短描述
git commit -m "feat: 添加XXX毕业设计项目"
```

允许的提交类型（仅限以下 7 种）：
- `feat`：新增功能或项目（毕业设计项目使用此类型）
- `fix`：修复 bug
- `docs`：文档更新
- `style`：代码格式调整（不影响功能）
- `refactor`：代码重构
- `test`：测试相关
- `chore`：其他修改（如依赖更新）

### 9.2 AI 协作纪律
- 修改已冻结的核心契约（Schema、5 表字段、API 路径、SSE 事件格式）前，必须先说明影响范围并征得确认。
- 严禁向 Git 提交 `.env`、真实 `LLM_API_KEY`、数据库密码或本地临时运行文件（必须配置完善的 `.gitignore`）。
- 每次阶段性开发结束，简明汇报已完成项、实测验证命令与结果，以及下一步计划。
