# GEMINI.md — 面向课程作业的 AI 代码评审系统开发规则

本文件为本项目的**最高优先级开发规范与工程红线（Single Source of Truth）**。所有代码实现、重构、测试与提交均须严格遵守本规则；凡涉及需求与架构细节，以工作区外层目录下的 `设计文档/面向课程作业的AI代码评审系统的设计与实现_详细设计文档.md` 及 `项目开发指导文档/phase_0.md` ~ `phase_6.md` 为准。**若指导文档中的局部描述（如 WSL2 / Linux Rootless 路径、单测 Mock 口径等）与本文件不一致，一律以本文件为准。**

> **目录层级约定**：
> - **外层项目总目录**：`面向课程作业的AI代码评审系统的设计与实现/`（存放 `设计文档/`、`项目开发指导文档/`、`原型预览/`、`学习文档/` 以及代码仓库目录 `Code review system/`）。
> - **代码与 Git 仓库根目录（Monorepo Root）**：`Code review system/`（所有前后端源码、沙箱镜像、脚本、测试、Docker 编排与 Git 提交均在此目录内进行；外层与仓库内两处 `GEMINI.md` 保持镜像同步）。

---

## 1. 项目定位、技术基线与严格裁剪红线

### 1.1 系统定位与研发配比
- **定位**：“AI 初审把关 + 教师人工终审”人机协同课程代码作业评审系统。
- **支持语言与模式**：
  - **Python 3**：函数模式（按 `entry_signature` 调用学生入口函数）。
  - **C / C++**：`main()` 标准输入输出（stdin/stdout）单文件模式（C11 / C++17）。
- **研发配比约束**：50% 师生业务闭环与前后端工程 + 35% 轻量 AI 评审内核与加固沙箱 + 15% 系统测试与 20 份轻量对比评测。

### 1.2 锁定技术栈
- **后端**：Python 3.11+（标准 `venv + pip` 管理）、FastAPI、`asyncio`、Pydantic v2、SQLAlchemy 2.0 Async（`expire_on_commit=False`）、`asyncpg`、Alembic（`async` 模板）、`pyjwt`、`pwdlib[argon2,bcrypt]`、`docker`（`docker-py`）、`openai`（`AsyncOpenAI`）、`ruff`、`pytest`、`pytest-asyncio`。
- **数据库**：PostgreSQL 16（通过 `docker-compose.yml` 本地运行）。
- **沙箱镜像**：单容器定制镜像 `educode-sandbox:alpine`（基于 `python:3.11-alpine`，仅安装 `gcc g++ musl-dev`，非特权用户 `1000:1000`）。
- **前端**：Vue 3（`<script setup lang="ts">`）+ TypeScript + Pinia + Vue Router + Vite + **UI 组件库（Element Plus）** + 路由级懒加载 Monaco Editor（Python / C / C++）+ `markdown-it` + `KaTeX` + `DOMPurify`。
- **主力大模型**：**DeepSeek**（OpenAI 兼容接口，如 `LLM_BASE_URL=https://api.deepseek.com`、`LLM_MODEL=deepseek-chat`），通过 `.env` 注入配置。

### 1.3 严格裁剪红线（严禁过度设计）
以下特性已被设计文档明确裁剪，**禁止以任何理由引入**：
- ❌ Redis、Celery、RabbitMQ、独立 Worker 进程池、跨进程工具服务器（MCP/RPC Server）。
- ❌ 多轮自主探测 Agent 循环、动态分层 Token 预算器、额外二审/复核大模型。
- ❌ C/C++ 函数级反射驱动、多文件/多模块工程、`tree-sitter`、`libclang`、Valgrind。
- ❌ 已停更的 `passlib`（必须使用 `pwdlib`）。
- ❌ 超过设计文档及已确认需求范围的无序扩展物理数据表（当前已确认 12 张物理表：5 张核心评审业务表 + `solution_posts` 题解社区表 + `classes` / `class_students` / `assignment_sets` / `assignment_set_classes` / `assignment_set_items` / `set_submissions` 6 张班级与组题扩展表，禁止随意新增物理表）。

---

## 2. 开发环境基线（Windows 原生 PowerShell + Docker Desktop）

本项目在 **Windows 原生 PowerShell + Docker Desktop** 环境下开发与运行（同时跨平台兼容 Linux Rootless Docker），必须遵守以下跨平台兼容与工具链规范：

1. **Shell 与脚本规范**：
   - 所有命令与脚本需兼容 Windows PowerShell 5.1+（不使用仅限 Bash 的 `&&`/`||` 链式语法、不依赖 `rm -rf`/`grep`/`head` 等 POSIX 命令）。
   - 优先编写跨平台 Python 脚本（置于 `Code review system/scripts/`）替代 `.sh` 脚本。
2. **临时运行目录与路径兼容**：
   - `EDUCODE_RUNTIME_DIR` 不得硬编码 POSIX `/tmp/educode_runtime`，默认回退为 `Path(tempfile.gettempdir()) / "educode_runtime"`，并可通过 `.env` 覆盖。
   - 传给 Docker Desktop `volumes` 挂载的宿主机路径必须使用 `str(path.resolve())`，确保非特权容器用户 `1000:1000` 对 `:ro` 挂载文件具备可读权限，并做好句柄释放与异常容错清理（Windows 上未关闭句柄会导致删除失败）。
3. **换行符与输出比对兼容**：
   - 写入沙箱的源码与输入文件统一使用 UTF-8 与 LF（`\n`）换行符，避免 Windows CRLF（`\r\n`）导致容器内 `gcc`/Python 行号偏移或 `stdin`/`stdout` 比对失败。
   - `sandbox_runner` 与 `exec_runner.py` 处理文本输出时统一归一化 `\r\n` 为 `\n`。
4. **Python 虚拟环境、包导入与本地联调端口**：
   - 后端统一使用标准 `venv + pip`：在 `Code review system/backend/` 下创建虚拟环境（`python -m venv .venv`），通过 `pip install -e ".[dev]"` 执行可编辑安装，确保以 `backend/` 为工作目录时 `import app` 与 `import review_engine` 路径清晰无歧义。
   - 默认开发端口锁定：PostgreSQL `5432`、FastAPI 后端 `127.0.0.1:8000`、Vite 前端 `127.0.0.1:5173`。Vite 开发服务器配置 `/api` 代理转发至 `http://127.0.0.1:8000`，并确保代理层不缓冲 `text/event-stream` SSE 响应。

---

## 3. 目录结构与模块边界

以下代码树全部位于 **`Code review system/`** 仓库根目录内：

```text
Code review system/
├── backend/
│   ├── app/                  # FastAPI 业务网关、JWT 鉴权、12 表 ORM、状态机与 70 个 /api/v1 接口
│   │   ├── api/              # 16 个路由模块（auth / admin / assignments / submissions / review_stream / teacher_assignments / teacher_reviews / teacher_students / teacher_classes / teacher_bank / teacher_sets / teacher_set_reviews / student_sets / leaderboard / profile / solutions）
│   │   ├── core/             # config.py / security.py / database.py
│   │   ├── models/           # 12 张物理表 ORM（5 张核心评审表 + solution_posts + 6 张班级/套题/整组提交表）
│   │   ├── schemas/          # 业务网关 REST DTO（鉴权与注册导入/管理员运维与账号/作业/提交/排行榜/终审/学情统计/公开题库/个人中心/题解/班级/私有题库/套题组卷）
│   │   ├── services/         # _common.py 公共辅助、业务逻辑、管理员运维与账号服务、ZIP 导题解析、班级/私有题库/组题加权编排、两段短事务编排
│   │   └── scripts/          # seed_db.py（幂等种子初始化，含 admin 管理员与演示班级/私有题库/分班套题）/ seed_demo_class.py（可选 50 人演示班级数据填充）
│   ├── review_engine/        # 独立轻量 AI 评审内核子包（进程内直调，零 Web/ORM 依赖）
│   │   ├── schemas.py        # 评审流水线核心 Pydantic 契约、SSE StageEvent 与 L1 校验规则（含 L1_SCORE_OOB）
│   │   ├── redaction.py      # 换行归一化、隐藏用例脱敏与安全文本清洗公共模块
│   │   ├── static_analyzer.py
│   │   ├── sandbox_runner.py
│   │   ├── truncator.py
│   │   ├── llm_client.py
│   │   ├── guardrails.py     # L1 错误解析 + L2 双语防泄露扫描器（全字段覆盖）+ 安全模板
│   │   └── pipeline.py       # 4 步确定性单向流水线
│   ├── alembic/              # Alembic 异步迁移脚本（0001 ~ 0006）
│   └── pyproject.toml
├── sandbox/
│   ├── Dockerfile            # educode-sandbox:alpine 多语言加固镜像
│   └── exec_runner.py        # 容器内零第三方依赖双语言执行器（含动态 Nonce 哨兵与 Python 子进程隔离）
├── frontend/                 # Vue 3 + TS + Pinia + Element Plus + Monaco + KaTeX
│   └── src/
│       ├── types/api.ts      # 与后端严格对齐的 TypeScript 镜像类型
│       ├── api/              # http.ts / sseClient.ts / endpoints.ts
│       ├── stores/
│       ├── router/
│       ├── styles/theme.css  # 奶油雾紫全局设计 Token 与 Element Plus 主题变量覆写
│       ├── composables/      # useDebouncedWatch / useLogout / useMonacoBridge / useWorkbenchReviewStream
│       ├── utils/            # browser / evidence / format / markdown（含 KaTeX + DOMPurify）
│       ├── components/       # admin / common / editor / profile / review / teacher / workbench 与抽屉弹窗（含 MascotFeedbackPopup 等）
│       └── views/            # 三端共 15 个路由视图页面（通用 2 页 + 学生端 4 页 + 教师端 7 页 + 管理员端 2 页）
├── datasets/                 # seed_assignments.json（4 道课程题）/ public_problems.json（5 道 C++ 公开训练题）/ eval_20_samples.jsonl（20 份评测样本）/ demo_class_plans.json（50 人演示班级方案）
├── scripts/                  # start_dev.py（一键启动编排）与 20 份轻量对比评测脚本及报告
├── tests/                    # 17 个测试文件（250 离线 + 4 live_llm）：FN-01~08、SEC-01~06、管理员运维与安全修复、班级/私有题库/组题加权、扩展接口与 ISS 回归单元测试
├── start.ps1 / start.bat     # Windows 一键启动入口
├── docker-compose.yml        # PostgreSQL 16 本地开发编排
├── .env.example              # 环境变量模板（严禁提交真实 .env）
└── GEMINI.md                 # 与外层工作区根目录 GEMINI.md 保持镜像同步
```

**边界纪律**：
- `backend/review_engine/` 必须保持纯净，**禁止导入 `fastapi`、`sqlalchemy` 或 `backend/app/` 下任何模块**；纯 Web 业务请求/响应 DTO 统一放入 `backend/app/schemas/`，不得塞入 `review_engine/schemas.py`。
- 每次修改契约（评审 Schema / 12 张物理表字段 / 70 个 `/api/v1` 接口 DTO / SSE 事件格式），必须同步对齐 `backend/review_engine/schemas.py`、`backend/app/schemas/` 与 `frontend/src/types/api.ts`。

---

## 4. 安全与加固沙箱红线（不可妥协）

1. **密钥与环境变量隔离**：
   - `LLM_API_KEY`、`JWT_SECRET`、`DATABASE_URL` 等敏感配置仅驻留宿主机后端进程，**严禁透传进任何 Docker 容器**，严禁硬编码到源码或提交至 Git。
2. **容器加固参数强制项**（所有沙箱运行、试运行与 C/C++ 容器化静态检查均须复用同一套加固封装）：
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
3. **异步非阻塞调用、计时边界与资源回收**：
   - **严禁阻塞事件循环**：`docker-py` 为同步 SDK，所有容器创建、启动、`wait`、`kill`、`logs` 与 `remove` 调用**必须通过 `asyncio.to_thread()` 包装执行**，防止阻塞 FastAPI 主事件循环导致超时控制与 SSE 心跳失效。
   - **挂钟超时强杀**：`timeout_sec`（默认 `5s`）从容器 `start()` 完成后开始计时（避免 Windows Docker Desktop 跨盘符挂载启动耗时误判），外层使用 `asyncio.wait_for(..., timeout=timeout_sec)` 实施超时强杀（`container.kill()`）；C/C++ 编译阶段与 `-fsyntax-only` 静态检查阶段同样受限额与超时保护（`<= 5s`，带 `-fmax-errors=5`）。
   - **沙箱全局并发保护**：所有拉起 Docker 容器的入口（正式评审跑测、`dry-run` 试运行、C/C++ `-fsyntax-only` 检查）统一受沙箱容器并发信号量（默认 `asyncio.Semaphore(4)`）保护，防止突发并发拖垮宿主机 Docker Desktop。
   - **无条件回收与 UTC 孤儿巡检**：`finally` 块中无条件执行 `container.remove(force=True)` 并清理宿主机临时文件；配合 FastAPI `lifespan` 后台巡检定期清理存活超 60s 的 `educode.sandbox=true` 孤儿容器（**时间差计算必须统一使用 UTC 时间戳**，严禁混用 Windows 本地 `UTC+8` 时间导致误杀；`pytest` 测试环境下支持禁用巡检或隔离 `run_id`）。
4. **物理防作弊、单用例容器隔离、随机 Nonce 哨兵与隐藏用例脱敏**：
   - 每条测试用例运行在独立一次性加固容器中（C/C++ 多用例采用 1 次加固编译容器 + N 次只读挂载 `/runner_bin/app_bin:ro` 隔离执行），写入容器 `/runner_input/case.json` 前必须彻底剥离 `expected`、`case_id` 及其他用例输入（防跨用例侧信道窥探）；每次执行注入独立随机 `sentinel_nonce` 哨兵且禁用非空 Nonce 下的旧哨兵回退，Python 端在独立隔离子进程内运行学生代码（杜绝学生代码窥探父进程 Nonce 或通过 `os._exit(0)` 伪造哨兵帧）；宿主机捕获 `DockerException` 统一脱敏收口为 `status="infra_error"`；断言全部在宿主机内存中完成（Python 严格区分 `bool` 与 `int`，防 `True == 1` 误判）。
   - 数据库落库证据（`review_reports.tool_evidence`）中所有 `is_public=False` 隐藏用例的输入/期望/实际值一律脱敏为 `[HIDDEN_CASE_REDACTED]`；面向学生端的 POST-SSE、报告详情与历史列表统一投影为 `StudentSandboxSummary` 与粗粒度 `hidden_test_status`（严禁暴露隐藏 `case_id`、逐用例通过状态、隐藏通过数或总通过率），AI Prompt 同样仅传入粗粒度隐藏状态；归属教师查看报告详情时服务端按题库配置动态回填隐藏用例 `input`/`expected`（隐藏 `actual` 保持沙箱脱敏）。
   - 学生端拉取作业详情时自动剔除隐藏用例及其期望输出；教师端作业与核验相关接口严格校验作业创建者归属（`assignments.teacher_id == current_user.id`）。
5. **路径穿越防护**：
   - 禁止文件名包含 `/`、`\`、`..`，经 `Path.resolve()` 与 `is_relative_to(RUNTIME_DIR)` 双重校验，违者抛出 `ERR_PATH_TRAVERSAL`。
6. **C/C++ 静态检查强制容器化**：
   - 严禁在宿主机直接执行 `gcc`/`g++` 解析学生源码，必须在无网只读容器内执行 `-fsyntax-only`。

---

## 5. 数据库、状态机与两段短事务规范

1. **12 表模型与约束（5 核心表 + 1 题解表 + 6 班级与组题扩展表，对应 Alembic `0001`~`0006` 迁移）**：
   - 严格维护 `users`（含 `admin`/`teacher`/`student` 三角色、可空 `phone` 及部分唯一索引 `uq_users_phone_not_null`、JWT 吊销水位 `token_valid_after`，迁移 `0004`/`0006`）、`assignments`（含 `reference_solution`、可空 `deadline`、`scope`/`bank_status`/`source_problem_id` 用途隔离，迁移 `0002`~`0005`）、`submissions`（含 `ai_passed` 套题达标暂存态）、`review_reports`、`teacher_reviews` 五张核心评审业务表，`solution_posts`（题解社区，迁移 `0002`），以及 `classes`、`class_students`、`assignment_sets`、`assignment_set_classes`、`assignment_set_items`、`set_submissions` 六张班级管理与组题加权扩展表（迁移 `0005`），共 12 张物理表。
   - `submissions` 必须建立 3 个部分唯一索引：
     - `uq_sub_one_correct_per_stu`（防同一生同题重复标 `correct`）
     - `uq_sub_one_pending_per_stu`（防重复入队 `pending_teacher`）
     - `uq_sub_one_reviewing_per_stu`（防并发双击同时拉起多个 `ai_reviewing`）
   - 全局会话工厂必须开启 `async_sessionmaker(..., expire_on_commit=False)`。
2. **两段短事务 POST-SSE、组级行锁与信号量时序**：
   - **并发限流前置与零泄漏（防 `200` 后无法返 `429`）**：在返回 `StreamingResponse` 开始推流前（短事务 1 之前带超时等待获取 `REVIEW_CONCURRENCY_SEM = asyncio.Semaphore(4)`；若获取超时直接返回 HTTP `429 Too Many Requests`，不产生脏提交记录；一旦获取成功无论在短事务 1 异常、建流前中止还是流式生成器退出阶段均保证可靠释放，零信号量泄漏）。
   - **短事务 1 与 0-Token 缓存复用**：按 `(assignment_id, student_id)` 升序 `(version_no, id)` 加组级 `SELECT ... FOR UPDATE` 行锁，校验截止时间、`correct` 锁定与并发 `ai_reviewing` 冲突；命中同 `(assignment_id, student_id, filename, code_sha256)` 历史非降级有效报告（且晚于作业最后修改时间 `assignments.updated_at`）时可直接 0-Token 秒级复用，否则写入 `submissions(status='ai_reviewing')` 后**立即提交并关闭 DB 会话**。
   - **流式运行期（0 DB 连接占用）**：每 15s 无业务事件时发送 `: keep-alive\n\n` 心跳，监听 `request.is_disconnected()` 及时取消后台流水线任务。
   - **短事务 2**：与 `tx1`、教师终审保持严格一致的 `(assignment_id, student_id)` 升序 `(version_no, id)` 组级 `SELECT ... FOR UPDATE` 行锁，校验 `sub.status == 'ai_reviewing'` 幂等前提及 `version_no` 单调版本保护（杜绝被僵尸巡检回收的旧版复活覆盖新版，消除 Read Committed 下与教师标 `correct` 的竞态与死锁）；落库 `review_reports`，按确定性综合门控 `evaluate_ai_gate` 裁决流转：仅当**全量公开与隐藏测试 100% 通过、非短路、非签名门控、非降级（`is_degraded=False`）且 `overall_score >= ai_pass_threshold`** 时过审——若为套题子题（`scope == 'set_item'`）则暂存为 `ai_passed`（保留历次最高 AI 分且不入单题教师队列，待整组全部题目达标后由学生调用 `POST /api/v1/sets/{set_id}/submit` 整组送审 `set_submissions(status='pending_teacher')` 并锁定各子题）；若为公开题或独立题，则先将同生同题旧 `pending_teacher` 行更新为 `superseded` 并执行 `await session.flush()`，再将本次提交更新为 `pending_teacher`；若触发模型降级（`is_degraded=True`）、测试结果缺失或沙箱基础设施异常则置为 `failed`（绝不误放行入教师队列）；其余（语法/签名短路、任一测试用例未通过或建议分未达门槛）一律置 `ai_rejected`。
   - **异常与僵尸态兜底**：流式生成器 `finally` 捕获取消或异常时执行补偿短事务将记录置 `failed`；FastAPI `lifespan` 启动时及后台定时巡检协程自动回收超过 3 分钟（统一按 `datetime.now(timezone.utc)` 比对）仍停留在 `ai_reviewing` 的僵尸记录（置为 `failed`）。
3. **试运行（Dry-Run）约束**：
   - `POST /api/v1/assignments/{id}/dry-run` 严格 0 LLM 调用、仅跑公开用例、不写入 `submissions` 表。

---

## 6. AI 评审内核与 DeepSeek 接入规范

1. **4 步确定性单向流水线与防泄题推流顺序**：
   - `Step 1`：0 Token 前置取证（Python: `ast.parse` + `ruff --isolated`；C/C++: 容器内 `gcc/g++ -fsyntax-only`），语法/编译/签名错误立即短路返回。
   - `Step 2`：单容器加固沙箱跑测 + 宿主机外置断言与隐藏用例脱敏。
   - `Step 3`：固定长度首尾截断（默认头 600 + 尾 450 字符）+ 抗注入隔离标签 + 单轮结构化生成。
   - `Step 4`：纯本地 0 Token L1（Pydantic 结构/行号/分项与总分上限 `L1_SCORE_OOB`/总分一致性/证据锚定）+ L2（`ASTLeakageScanner` / `CLikeLeakageScanner` 覆盖 `summary_markdown`、`annotations[i].title`/`diagnosis`/`socratic_hint` 与 `rubric_scores[i].rationale`）防泄露校验；首次违规回注具体 `GuardrailViolation` 定向重试 1 次；二次仍涉 L2 泄露则保留 `diagnosis` 并用安全模板整段替换引导语；上游异常或连续 L1 失败触发确定性降级（`is_degraded=True`）。
   - **先护栏后下发红线**：**严禁**在 Step 3 开启 LLM 流式吐字直接向前端转发未经校验的文本片段；所有 `annotation` 与 `summary_chunk` 事件**必须在 Step 4 L1/L2 护栏校验（及必要重试/安全模板替换）全部完成后**方可向客户端推送。
2. **DeepSeek 客户端、JSON 模式与测试 Mock 边界**：
   - `AsyncLLMClient` 封装 `AsyncOpenAI(max_retries=0, timeout=25.0)`（必须关闭 SDK 默认重试），外层实现最多 3 次 Full Jitter 指数退避重试。启用 `response_format={"type": "json_object"}` 时，Prompt 中必须显式包含 `"json"` 字样以满足 DeepSeek API 校验（不使用 DeepSeek 不支持的 `json_schema` 参数），并保留外层轻量 Markdown JSON 围栏剥离容错。
   - **生产真实调用与单测 Mock 边界**：
     - **生产代码、冒烟测试、端到端集成测试及 20 份轻量对比评测**：必须 **100% 调用真实 DeepSeek API**（需在 `.env` 配置有效 `LLM_API_KEY`，严禁在生产代码中内置伪造评审兜底替代大模型）。
     - **`tests/` 离线单元测试**：允许在测试代码中使用 `unittest.mock` 或注入测试桩模拟超时、5xx、畸形 JSON 与 L1/L2 违规输出，以零 API 费用、100% 确定性地验证重试、安全模板兜底与 `is_degraded=True` 降级分支（需真实联网调用的测试统一打上 `@pytest.mark.live_llm` 标记以便区分执行）。
3. **防护栏过拟合红线**：
   - `datasets/eval_20_samples.jsonl` 前置驱动开发时，**严禁针对评测样本中的具体变量名、函数名或题面文本写死特判规则**，必须保持脱离变量名交集的通用 AST / 词法防泄露检测能力。

---

## 7. 前端工程与交互规范

1. **Element Plus 组件库与奶油雾紫视觉主题**：
   - 统一引入 **Element Plus** 作为基础交互组件库（Table、Drawer、Dialog、Form、Select、Tag、ElMessage 等），禁止混用多套 UI 组件库。
   - **视觉主题准则**：在早期 `原型预览/*.html` 紧凑刷题平台信息密度骨架基础上，当前实现统一采用 `frontend/src/styles/theme.css` 定义的**「幽灵斗篷 · 奶油雾紫」暖象牙主题**（暖象牙画纸 `#F6F2EA`、云朵白卡片 `#FFFDF9`、雾紫主色 `#6C618A`、暖炭紫编辑器栏 `#282630` / `#1e1e1e`、`8px` 圆角、`32px` 紧凑按钮与胶囊状态徽章）覆写 Element Plus CSS 主题变量，配合 Vue `<style scoped>`、双侧独立收起展开工作台与 `MascotFeedbackPopup` 趣味贴纸互动反馈保持紧凑一致质感。
2. **POST-SSE 消费与取消**：
   - 使用原生 `fetch` + `ReadableStream` + `TextDecoder({ stream: true })` + `AbortController` 封装 `frontend/src/api/sseClient.ts`，正确忽略 `: keep-alive` 心跳并防止中文跨 Chunk 乱码。
3. **Monaco Editor 与安全渲染**：
   - 路由级按需懒加载 `monaco-editor`，注册 Python / C / C++ 高亮。
   - `MonacoAnnotationBridge` 必须通过 `model.uri` 隔离 Hover、禁用命令链接（`isTrusted: false`、`supportHtml: false`），在组件卸载及 `VersionDiffModal` 关闭时严格调用 `dispose()` 销毁实例与临时 `ITextModel`。
   - AI 总结、题面与题解 Markdown 渲染强制使用 `markdown-it({ html: false })` + `KaTeX` + `DOMPurify.sanitize(dirty, { USE_PROFILES: { html: true } })`（支持数学公式与安全净化）严防 XSS。
4. **类型安全**：
   - 前端禁止滥用 `any`，所有接口请求与 SSE 载荷均引用 `frontend/src/types/api.ts`，提交前须通过 `npx vue-tsc --noEmit`。

---

## 8. 开发推进节奏与验收门禁

严格按照文档建议的**“契约冻结 → 最小垂直切片先行 → 四轨并行与双语扩展 → Eval-Driven TDD 收口”**推进：

1. **Phase 0（契约冻结与骨架）**：在 `Code review system/` 内搭建 Monorepo、构建并验证 `educode-sandbox:alpine` 镜像、冻结 `review_engine/schemas.py` / 12 张物理表结构（5 张核心评审业务表 + `solution_posts` 题解社区表 + 6 张班级/私有题库/套题组卷与整组提交扩展表，Alembic `0001`~`0006`） / 70 个 `/api/v1` 接口 `app/schemas/`（含核心业务闭环、账号/协同/训练、班级/私有题库/套题组卷加权及管理员运维与账号管理 9 接口） / `frontend/src/types/api.ts`。
2. **最小垂直切片先行（Thin Vertical Slice）**：尽早用 1 道 Python 题打通“后端 POST-SSE 流式接口 ↔ 前端 Monaco 工作台”，提前消除行号偏移与 SSE 协议分歧。
3. **Eval-Driven TDD**：在 Phase 1 建题库时同步产出 `datasets/eval_20_samples.jsonl`（2 道 Python + 2 道 C/C++，每题 5 份），供后续护栏回归与 Phase 6 一键评测复用。
4. **Python 主干优先，C/C++ 独立分支扩展**：按 `language` 枚举清晰分发，互不侵入。
5. **验收门禁（Definition of Done）**：
   - 每个模块完成后必须运行对应检查并全部绿灯：后端 `ruff check` + `pytest`（离线确定性单测全绿，涉及 LLM 链路变更时加跑 `live_llm` 真实冒烟），前端 `npx vue-tsc --noEmit` + `npm run build`，沙箱相关改动必须复测 `SEC-01`~`SEC-06` 且确认 `docker ps -a -f label=educode.sandbox=true` 残留为 `0`。

---

## 9. Git 提交规范与 AI 协作纪律

### 9.1 Git Commit 规范
所有 Git 操作均在 `Code review system/` 仓库根目录执行，提交信息严格遵循以下格式（英文半角冒号后跟 1 个空格，可选带括号模块作用域）：

```text
# 格式: <类型>: <简短中文描述>  或  <类型>(<模块>): <简短中文描述>
git commit -m "feat: 添加单容器加固沙箱执行器"
git commit -m "fix(guardrails): 修复L2代码片段行号提取边界"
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
- 修改已冻结的核心契约（Schema、12 张物理表字段、70 个 `/api/v1` API 路径、SSE 事件格式）前，必须先说明影响范围并征得确认。
- 每次修订 `GEMINI.md` 时，必须同步更新外层工作区根目录 `GEMINI.md` 与 `Code review system/GEMINI.md`。
- 严禁向 Git 提交 `.env`、真实 `LLM_API_KEY`、数据库密码或本地临时运行文件（必须配置完善的 `.gitignore`）。
- 每次阶段性开发结束，简明汇报已完成项、实测验证命令与结果，以及下一步计划。
