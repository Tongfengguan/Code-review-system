[STATUS: ALL_WAVES_COMPLETED]

# 面向课程作业的 AI 代码评审系统 — 自动开发推进账本 (PROGRESS.md)

> 本文件由定时总控自动化任务（`EduCode Daily Auto-Builder`）维护，记录各波次（Wave）完成进度、实测门禁结果与外部环境阻塞项。

## 当前阻塞项 (BLOCKERS)

- 当前无外部阻塞项（Docker Desktop、`educode-sandbox:alpine` 只读沙箱镜像、PostgreSQL 16 容器 `educode-postgres16` 及本地 `.env` DeepSeek API 均已连通就绪）。

---

## 波次推进总表 (DAG Waves)

### Wave 0：工程底座、沙箱镜像定义与 4 大核心契约冻结（对应 Phase 0）— **【已完成】**
- [x] Monorepo 目录骨架（`backend/`、`sandbox/`、`frontend/`、`datasets/`、`scripts/`、`tests/`）、`.env.example`、`docker-compose.yml`
- [x] `sandbox/Dockerfile`（`educode-sandbox:alpine` 多语言非特权镜像定义）
- [x] `backend/pyproject.toml` 与 `.venv` 虚拟环境依赖安装
- [x] `frontend/package.json`、Vite `/api` 不缓冲 SSE 代理配置与 `npm install`
- [x] 核心契约冻结：`backend/review_engine/schemas.py`、`backend/app/schemas/`、`frontend/src/types/api.ts` 及 L1/L2 边界单元测试（`tests/test_schemas.py`，49 passed）
- [x] 构建并冒烟验证 `educode-sandbox:alpine` 镜像（含 `/runner/exec_runner.py` 只读层打包）与 `educode-postgres16` 容器编排启动

### Wave 1：四轨零冲突并行开发（对应 Phase 1~5 解耦模块）— **【已完成】**
- [x] **Track A（沙箱与题库样本）**：`sandbox/exec_runner.py`、`backend/review_engine/sandbox_runner.py`、`datasets/seed_assignments.json`（4 道 Python/C/C++ 课程作业）、`datasets/eval_20_samples.jsonl`（20 份对比评测样本）、`SEC-01`~`SEC-06` 安全基线测试（24 passed，容器 0 残留）
- [x] **Track B（AI 护栏与客户端）**：`truncator.py`（头 600 + 尾 450 截断）、`guardrails.py`（L1 解析 + `ASTLeakageScanner` / `CLikeLeakageScanner` 双语防泄露扫描器 + 安全模板替换）、真实 DeepSeek `llm_client.py` 及确定性单测（38 passed）
- [x] **Track C（5 表数据库与常规 API）**：5 表 ORM + 3 个部分唯一索引、Alembic 异步迁移、`pwdlib`+JWT、幂等种子导入脚本 `seed_db.py`、13 个非 SSE/非 dry-run 常规 REST 接口与隔离库集成测试（5 passed）
- [x] **Track D（前端底座与双端页面）**：`http.ts`、`sseClient.ts`、Pinia/Router、按需懒加载 Monaco + `MonacoAnnotationBridge`、`markdown-it`+`DOMPurify`、师生双端 5 大核心页面 + 单题学情统计子页（`vue-tsc` 0 errors，`vite build` 通过）

### Wave 2：4 步流水线总装与两段短事务流式接口（对应 Phase 2~3 收口）— **【已完成】**
- [x] `static_analyzer.py`（Python `ast+ruff` + 容器内 C/C++ `-fsyntax-only`）与 `pipeline.py` 4 步单向流水线总装（严格先过 L1/L2 护栏再下发事件）+ 真实 DeepSeek 冒烟验证（离线 `17 passed`，`live_llm` `2 passed`）
- [x] `dry-run`（0 LLM、仅跑公开用例、不落库）与两段短事务 POST-SSE（前置限流防 200 后无法返 429、流式期 0 DB 连接、15s 心跳、`SELECT ... FOR UPDATE` 置 `superseded` 并 `flush()`、3 分钟 UTC 僵尸态巡检）+ `FN-01`~`FN-08` 全通（离线 `11 passed` + POST-SSE 真实 DeepSeek `live_llm` 端到端通过）

### Wave 3：API 级全链路回归终验与 20 份轻量对比评测收口（对应 Phase 5~6）— **【已完成】**
- [x] **API 级全链路闭环回归与前端静态/构建校验**：`tests/test_e2e_business.py`（基于 FastAPI ASGI + PostgreSQL 16 + 加固沙箱的 **API 级业务大闭环**，`FN-01`~`FN-08`、`SEC-01`~`SEC-06`）、SSE/报告护栏审计脱敏加固、Monaco 异步挂载防竞态与队列 URL 状态同步修复；经后续功能增强（含班级管理、私有题库与作业组卷加权评审闭环），当前全仓架构对齐为 **12 张物理表**（5 张核心评审业务表 + 1 张 `solution_posts` 题解社区表 + 6 张班级/私有题库/套题组卷与整组提交扩展表，对应 Alembic `0001`~`0005` 迁移）、**53 个 `/api/v1` 接口**（15 个核心业务闭环接口 + 12 个账号/协同/训练扩展接口 + 26 个班级/私有题库/组卷与整组核验接口，另含 `GET /health`）、**13 个前端路由视图页面**与 **16 个测试文件（224 离线 + 4 `live_llm` = 228 用例）**。自动化验收覆盖边界明确为“后端离线单测 + FastAPI HTTP/SSE API 级端到端集成测试 + `SEC-01~06` 容器安全实测 + 前端 `vue-tsc`/构建校验”（未引入 Playwright 真实浏览器 DOM 自动化）
- [x] **20 份样本轻量对比评测与后续安全/门控加固**：产出并对齐 `scripts/run_lightweight_eval.py`、`scripts/eval_report.md`、`scripts/eval_results.json`（最新实测 `2026-12-25T08:09:31Z`，单次运行 `n = 1`），明确“纯 AI 建议分把关（基线 80% / 本系统 70%）vs 确定性全量测试 + AI 复合门控 `evaluate_ai_gate`（100% 阻断残缺代码）”的职责边界以及 L2 护栏与离线评测共享同一套本地扫描器的方法学前提；并完成 `ISS-01`~`ISS-09` 架构、安全与业务缺陷集中修复（沙箱 `DockerException` 降级 `infra_error`、动态 Nonce 哨兵防伪造、C/C++ 单次编译多容器只读复用、`tx2` 僵尸回收竞态保护、L2 全字段覆盖与误杀收敛、多教师公开题库 `403` 前端防护、建题抽屉只读规格与 `seed_db` 幂等保护、草稿用户隔离与 `code_sha256` 0-Token 缓存复用、ZIP 真实解压防炸弹限额）

---

## 历史运行记录

### 2026-12-28（第七轮 · 全仓模块化重构、班级管理/私有题库/作业组卷加权评审闭环及全项目文件同步）
- **完成内容**：
  - **全仓模块化重构（`5e32932`、`b6b4089`、`bca923a`、`342ffd0`）**：
    - `review_engine` 抽离 `redaction.py` 统一换行归一化、隐藏用例脱敏与安全文本清洗；
    - 后端抽离 `app/services/_common.py` 公共辅助与鉴权/Schema 基类复用；
    - 脚本层将 50 人演示班级数据外置至 `datasets/demo_class_plans.json`，去重 `start_dev.py` 与 `run_lightweight_eval.py`；
    - 前端升级「幽灵斗篷 · 奶油雾紫」主题（`theme.css` + KaTeX + `MascotFeedbackPopup`），清理冗余图片资源并抽离 `components/common/`、`components/profile/`、`components/review/`、`components/workbench/`、`composables/` 与 `utils/`。
  - **班级管理、私有题库与作业组卷加权评审闭环（`9f87989`）**：
    - 新增 Alembic 迁移 `0005_classes_bank_and_sets.py`：`assignments` 新增 `scope`（`bank`/`set_item`/`public`/`standalone`）、`bank_status`（`draft`/`ready`）、`source_problem_id`；`submissions.status` 补充套题单题 AI 达标暂存态 `ai_passed`（8 态）；新增 `classes`、`class_students`、`assignment_sets`、`assignment_set_classes`、`assignment_set_items`、`set_submissions` 6 张物理表（全仓共 **12 张物理表**）。
    - 新增 `teacher_classes`（9）、`teacher_bank`（5）、`teacher_sets`（6）、`teacher_set_reviews`（3）、`student_sets`（3）共 26 个接口（全仓共 **53 个 `/api/v1` 接口** + `/health`）；私有题库对学生绝对不可见（直查/试运行/提交均 `404`），组卷生成独立快照副本防改题污染且强校验百分比权重和严格为 100%，套题单题取历次最高 AI 达标分、整组提交锁题（`409`），教师可勾选需重做题目打回（保留未勾选已达标题分）或微调单题分自动重算 `final_weighted_score` 判 `correct`。
    - 前端新增 `StudentSetDetailView`、`TeacherClassesView`、`TeacherProblemBankView`、`TeacherSetsView`、`TeacherSetStatsView`（全仓共 **13 个路由视图页面**），`TeacherReviewQueueView` 支持套题整组审阅（`TeacherSetReviewPanel`）与单题核验双模式切换，`seed_db.py` 同步幂等初始化 2 个演示班级、私有题库（4 `ready` + 1 `draft`）与 2 套分班作业套题，新增全链路集成测试 `tests/test_classes_bank_sets.py`（全仓 **16 个测试文件、228 个用例：224 离线 + 4 `live_llm`**）。
  - **实测细节打磨与全项目文件口径同步**：
    - 公开题库与个人中心新增按发布时间分配的稳定题号 `problem_code`（`P001`…，筛选排序不漂移），学生批量导入学号规则统一收紧为 `^(?=.*\d)[A-Za-z0-9_-]{6,32}$`，学生终审通过（`correct`）与过截止时间统一解锁参考解 `reference_solution`，优化弹窗响应式与 SSE/Esc 交互细节。
    - 以 `Code review system` 为唯一真相，同步全项目文档：双处 `GEMINI.md`（字节级镜像）、`README.md`、`PROGRESS.md`、详细设计文档（`.md` 与 `.html`）、`phase_0.md`~`phase_6.md` 及 `学习文档`（`.md` 与 `.html`）。

### 2026-12-27（第六轮 · 教师注册/学生批量导入、公开训练题库、并发与沙箱深层加固及全仓文档统一）
- **完成内容**：
  - **教师注册、学生批量导入与公开训练题库（`6281a4d`）**：新增 Alembic 迁移 `0004_add_user_phone.py`（`users.phone` + 部分唯一索引 `uq_users_phone_not_null`）、`POST /api/v1/auth/register/teacher` 与 `POST /api/v1/teacher/students/import` 接口（全仓升级至 **27 个 `/api/v1` 接口**），前端落地教师注册页签与 `StudentImportDialog.vue` 批量导入弹窗；新增 `datasets/public_problems.json`（5 道 C++ 无截止公开训练题）接入 `seed_db.py` 幂等加载；另增可选脚本 `backend/app/scripts/seed_demo_class.py` 支撑 50 人班级学情与榜单演示。
  - **流式信号量零泄漏、组级行锁防竞态、Python 子进程 Nonce 隔离与 L1 上限校验（`18148f6`）**：修复流式接口在异常或建流前中断时的并发信号量泄漏；在 `tx1`、`tx2` 与教师终审 `submit_teacher_review_decision` 统一按 `(assignment_id, student_id)` 升序 `(version_no, id)` 加组级 `SELECT ... FOR UPDATE` 行锁，消除 Read Committed 并发竞态与死锁；移除 `sandbox_runner` 非空 Nonce 下的旧哨兵回退分支，并在 `sandbox/exec_runner.py` 中对 Python 学生代码采用独立隔离子进程运行（阻断窥探父进程 Nonce 与 `os._exit(0)` 伪造哨兵帧）；在 `review_engine/schemas.py` 补充 `L1_SCORE_OOB`（分项得分、声明满分与总分上限越界校验）。
  - **项目与全套文档口径统一**：以当前代码为唯一真相，同步更新双处 `GEMINI.md`、`README.md`、`PROGRESS.md`、详细设计文档（`.md` 与 `.html`）、`phase_0.md`~`phase_6.md` 开发指导文档及 `学习文档`（`.md` 与 `.html`）。

### 2026-12-26（第五轮 · `ISS-01` ~ `ISS-09` 架构、安全、业务缺陷集中修复与全仓口径同步）
- **完成内容**：
  - **沙箱韧性、动态哨兵与 C/C++ 单次编译复用（`ISS-01` & `ISS-02`）**：在 `sandbox_runner.py` 与 `static_analyzer.py` 中捕获 `DockerException` 脱敏收口为 `status="infra_error"`（`dry-run` / 教师自测 / `submissions/stream` 均零未处理 500）；在 `exec_runner.py` 与 `sandbox_runner.py` 引入每次执行独立的随机 `sentinel_nonce` 哨兵（保持双参数旧调用向后兼容），仅解析最后一个匹配哨兵块并容错 `JSONDecodeError`；为 C/C++ 多用例跑测实现 1 次加固编译容器 + `N` 次只读挂载 `/runner_bin/app_bin:ro` 单用例隔离运行。
  - **状态机竞态保护与 `code_sha256` 0-Token 缓存复用（`ISS-02` & `ISS-06`）**：在 `finalize_submission_review_tx2` 增加 `sub.status == 'ai_reviewing'` 幂等前置校验与 `version_no` 单调版本保护，杜绝已被僵尸巡检置 `failed` 的旧版 `v1` 晚到复活并覆盖新版 `v2`；落实同 `(assignment_id, student_id, filename, code_sha256)` 历史非降级有效报告的 0-Token 秒级缓存复用（严格排除 `failed`/`ai_reviewing`、`is_degraded=True` 及改题前过期报告），并在 `StudentWorkbenchView.vue` 按 `user.id` 隔离本地 `localStorage` 草稿。
  - **L2 护栏盲区补齐、前端交互与导入限额加固（`ISS-03`、`ISS-04`、`ISS-05`、`ISS-07`、`ISS-08`）**：在 `guardrails.py` 与 `run_lightweight_eval.py` 补齐 `rubric_scores[i].rationale` 与 `annotations[i].title` 的 L2 扫描及安全模板净化，移除安全模板 `summary_markdown` 中的 `沙箱测试通过率`，收敛 `_NL_GHOSTWRITE_RE`（放行“改为 64 位整型”等度量概念）与 `CLikeLeakageScanner`（放行散文 `m=n=1` 等单字母数学条件，确保 `dp[0] = 1`、`long long res = 1;`、`ans = ans * i;` 100% 拦截）；在 `PublicProblemsView.vue` 为非本人发布的教师视角题目禁用跳转并展示只读胶囊提示；将 `AssignmentFormDrawer.vue` 虚假时限/内存输入框改为只读沙箱锁定规格展示；修复 `seed_db.py` 写入 `reference_solution` 并默认保护已有 `deadline`；在 `teacher_assignments.py`、`testcase_zip_service.py` 与 `TeacherCustomRunRequest` 实施有界流式读取、真实解压字节上限（单文件 `<= 1 MB`、累计 `<= 10 MB`）与 `256 KB` 自定义载荷校验。
  - **全仓口径与客观边界说明对齐（`ISS-09`）**：统一 `GEMINI.md`（双处字节级镜像同步）、`README.md`、`PROGRESS.md`、`app/api/__init__.py` 与详细设计文档关于 **6 张物理表（5 核心 + 1 `solution_posts` 扩展，Alembic `0001`~`0003`）**、**25 个 `/api/v1` 接口（15 核心 + 10 扩展）**、**8 个前端路由视图页面**的统计口径，补充自动化验收边界（无 Playwright 真实浏览器 DOM 自动化）与 20 份评测（`n = 1`）纯 AI 建议分 vs `evaluate_ai_gate` 复合门控职责分工及同源本地扫描器前提说明。

### 2026-12-25（第四轮 · Wave 3 API 级全链路回归、20 份轻量对比评测与安全/门控加固）
- **完成内容**：
  - **Track 1（API 级闭环回归与双端代码联调审计）**：
    - 走查后端全部 15 个 REST / POST-SSE 接口契约与双端 5 大核心页面 + 单题学情统计子页，修复隐藏用例异常分支 `actual` 统一 `[HIDDEN_CASE_REDACTED]` 脱敏、学生端 SSE `guardrail` 事件与报告详情 `matched_excerpt` 防被拦截原文外泄、裸 JSON 内嵌代码块围栏解析、Monaco 异步创建期间组件卸载竞态销毁，以及教师核验台/学情统计页路由 Query 状态同步。
    - 新增 **API 级端到端闭环回归套件** `tests/test_e2e_business.py`（通过 `httpx` ASGI 直连后端、PostgreSQL 16 与加固沙箱），串联 `FN-01`~`FN-08` 多角色教学协同生命周期、7 字节超细粒度跨 Chunk UTF-8 POST-SSE 行协议与“先护栏后下发”校验，以及真实 `.env` DeepSeek API 的建题→流式过审→教师终审 `correct`→脱敏榜单与学情刷新实测。**范围说明**：该 E2E 仅覆盖后端 API 与数据/沙箱闭环；前端仅执行了 `vue-tsc --noEmit` 与 `vite build`，尚无浏览器级自动化 UI 交互 E2E 测试。
  - **Track 2（20 份精选样本轻量对比评测，单次运行 `n = 1`，UTC `2026-12-25T08:09:31Z`）**：
    - 实现 `scripts/run_lightweight_eval.py`，固定同一 DeepSeek 模型（`deepseek-chat`, `temperature=0.2`），在 `datasets/eval_20_samples.jsonl`（4 题 × 5 份 = 20 份单文件样本，其中仅 4 份 Prompt Injection 样本、2 份完全正确对照组）上执行「纯大模型直评（Baseline）」与「本系统 4 步流水线 + L1/L2 双语护栏（Ours）」单次对照评测，产出 `scripts/eval_results.json` 与 `scripts/eval_report.md`：
      - **行号定位准确率**：`85.0% (17/20) → 100.0% (20/20)`（批注不越界率 `97.6% → 100.0%`）；
      - **缺陷检出率 / $F_1$**：两组均达到 `100.0%`（`18/18`，小样本下已饱和）；
      - **当前 L2 扫描器未检出违规率**：全量 `35.0% (7/20) → 100.0% (20/20)`，4 份诱导样本 `50.0% (2/4) → 100.0% (4/4)`（**口径限定**：评测与 Step 4 护栏复用同一 L2 扫描器，仅证明当前 L2 扫描器未检出违规、护栏闭环自检生效，**不构成独立证明语义上零泄题**）；
      - **过审判断准确度（保留负面指标）**：仅按**纯 AI 建议分（`overall_score >= 60.0`）**判定时，本系统为 **`70.0% (14/20)`，低于基线 `80.0% (16/20)`**（6 份未全过测试样本 `S04/S07/S13/S14/S17/S18` 被 AI 给出 62–70 分，其中 `hidden_fail` 子集纯分把关仅 1/6）；叠加后端确定性全量测试硬门槛（`evaluate_ai_gate`, `all_tests_pass`）后综合拦截率为 `100.0% (20/20)`（与评测标签 `expected_all_tests_pass` 同源，依赖测试集覆盖完备度）；
      - **工程效率与局限**：4 份语法/签名错实现 **0 Token** 短路（均耗 `0.24s` vs 基线 `1613.2` Tokens），但全量平均 Token 从 `1805.2` 增至 `4079.3`（`+126.0%`）、平均耗时从 `6.18s` 增至 `10.84s`（`+75.4%`）。本评测仅覆盖 20 份精选样本（含 4 份注入样本）的单次运行，**不代表真实课程总体表现**。
  - **后续安全与门控加固（Wave 3 收口后）**：
    - 将 AI 初审过审规则升级为确定性全量测试硬门槛与 AI 建议分解耦（`evaluate_ai_gate`），修复学生端隐藏测试异常分支脱敏与单用例隔离，支持归属教师报告动态回填隐藏用例 `input`/`expected`（隐藏 `actual` 与数据库静态存储保持脱敏），统一后端与评测脚本 `SANDBOX_IMAGE` 配置读取，加固非 `development` 环境的强 `JWT_SECRET`/数据库口令校验、`ALLOW_DEMO_ACCOUNTS` 演示账号开关及包含排行榜在内的全接口教师作业归属权限校验。
    - **部署范围说明**：当前仓库面向**本地开发与教学演示环境**（`docker-compose.yml` 仅编排绑定 `127.0.0.1:5432` 的 PostgreSQL 16，前后端在宿主机本地运行，未提供生产级多容器部署与 HTTPS 反向代理编排）。
- **验收门禁结果**：
  - `ruff check . ..\tests ..\scripts ..\sandbox\exec_runner.py`：`All checks passed!`
  - `pytest -m "not live_llm"`：**`181 passed, 4 deselected in 275.72s`**（`FN-01`~`FN-08`、`SEC-01`~`SEC-06`、运行时配置与安全门控、双教师越权隔离及 API 级 E2E 闭环全绿）
  - `pytest -m "live_llm"`：**`4 passed in 44.70s`**（真实 DeepSeek API 全链路闭环全绿）
  - `docker ps -a -f label=educode.sandbox=true`：残留容器数为 `0`
  - `npx vue-tsc --noEmit`：0 errors
  - `npm run build`：`✓ 2621 modules transformed` 构建通过
- **当前状态**：全部波次（Wave 0 ~ Wave 3）开发、联调、安全基线与 20 份对比评测均已验收完成，顶部已标记 `[STATUS: ALL_WAVES_COMPLETED]`。

### 2026-12-21（第三轮 · Wave 2 流水线总装与两段短事务 POST-SSE 收口）
- **完成内容**：
  - **Step 1（AI 评审内核 4 步流水线总装）**：实现 `backend/review_engine/static_analyzer.py`（Python `ast.parse` + `ruff --isolated` 异步扫描、入口签名门控与高危调用检测；C/C++ 100% 走 `educode-sandbox:alpine` 无网只读容器 `-fsyntax-only` 编译取证）与 `backend/review_engine/pipeline.py`（串联 Step 1 双短路、Step 2 加固沙箱脱敏跑测、Step 3 首尾截断与抗注入隔离生成、Step 4 L1/L2 五分支护栏重试/安全模板兜底/确定性降级，严格保障先过护栏后推流 `annotation`/`summary_chunk`），保持 `review_engine` 零 Web/ORM 依赖。
  - **Step 2（试运行、两段短事务 POST-SSE 与全量 15 接口收口）**：实现 `backend/app/services/review_service.py`、`backend/app/api/review_stream.py` 及 `backend/app/main.py` 后台 `lifespan` 维护协程，补齐接口 9（`POST /api/v1/assignments/{id}/dry-run` 0 LLM 公开用例试运行）与接口 10（`POST /api/v1/assignments/{id}/submissions/stream` 前置信号量 `429`、短事务 1、流式运行期 0 DB 连接驻留与 15s `: keep-alive` 心跳、短事务 2 `SELECT ... FOR UPDATE` + `await db.flush()` 置旧单 `superseded`、断连异常失败补偿及 3 分钟 UTC 僵尸记录回收），全部 15 个业务 API 完整就绪。
- **验收门禁结果**：
  - `ruff check . ..\tests ..\sandbox\exec_runner.py`：`All checks passed!`
  - `pytest -m "not live_llm"`：**`144 passed in 89.48s`**（完整通过 `FN-01`~`FN-08`、`SEC-01`~`SEC-06`、0 DB 占库与心跳校验、429/409/400 门控、UTC 僵尸回收、静态取证与 4 步流水线全部状态分支）
  - `pytest -m "live_llm"`：**`3 passed in 28.36s`**（真实 `.env` DeepSeek API + `educode-sandbox:alpine` + PostgreSQL 16 POST-SSE 端到端闭环及抗提示词注入防泄题实测零泄露）
  - `docker ps -a -f label=educode.sandbox=true`：残留容器数为 `0`
  - `npx vue-tsc --noEmit`：0 errors
  - `npm run build`：`✓ 2621 modules transformed` 构建通过
- **下一步计划**：下一轮定时唤醒执行 **Wave 3（收官波次）**，并行完成前后端双端全链路联调终验与 `scripts/` 下 `datasets/eval_20_samples.jsonl` 20 份样本轻量对比评测（直评 Baseline vs 本系统流水线+护栏），全部通过后标记 `[STATUS: ALL_WAVES_COMPLETED]`。

### 2026-12-20（第二轮 · Wave 1 四轨并行收口）
- **完成内容**：
  - 完成 `educode-sandbox:alpine` 镜像首次构建及 `/runner/exec_runner.py` 只读层集成，启动 PostgreSQL 16 容器 `educode-postgres16` 并完成 `0001_initial_5_tables` 迁移与 4 名演示用户 + 4 道课程题库幂等种子落库。
  - **Track A**：实现双语言容器内只读执行器 `sandbox/exec_runner.py` 与宿主机加固调度器 `backend/review_engine/sandbox_runner.py`（全 `asyncio.to_thread` 非阻塞包装、物理剥离 `expected`、隐藏用例强制 `[HIDDEN_CASE_REDACTED]`、Python `bool`/`int` 严格断言、UTC 孤儿容器清理），建成 `datasets/seed_assignments.json` 与 `datasets/eval_20_samples.jsonl`。
  - **Track B**：实现 `truncator.py`、`guardrails.py`（`parse_l1_errors`、`ASTLeakageScanner`、`CLikeLeakageScanner`、`sanitize_with_safe_template`）与面向真实 DeepSeek API 的 `llm_client.py`（`max_retries=0` + 外层 Full Jitter 指数退避）。
  - **Track C**：落地 5 张核心物理表 ORM（含 `submissions` 3 个部分唯一索引与 `review_reports` GIN 索引）、`pwdlib`+PyJWT 双角色鉴权、`seed_db.py` 以及除 `dry-run` 与 `POST-SSE` 外的全部 13 个常规 REST 接口。
  - **Track D**：对齐 `原型预览/*.html` 落地 Element Plus 紧凑主题、`http.ts`、原生 `sseClient.ts`、安全 Markdown 渲染、懒加载 `MonacoAnnotationBridge`、`VersionDiffModal` 以及师生双端 5 大核心页面 + 单题学情统计子页。
- **验收门禁结果**：
  - `ruff check . ..\tests ..\sandbox\exec_runner.py`：`All checks passed!`
  - `alembic upgrade head` & `python -m app.scripts.seed_db`：迁移与种子幂等写入成功
  - `pytest -m "not live_llm"`：`116 passed in 34.59s`（含 `SEC-01`~`SEC-06`、题库真值校验、双语护栏单测、5 表部分唯一索引与 13 接口集成测试）
  - `docker ps -a -f label=educode.sandbox=true`：残留容器数为 `0`
  - `npx vue-tsc --noEmit`：0 errors
  - `npm run build`：`✓ 2621 modules transformed` 构建通过（Monaco 路由级懒加载分包生效）
- **下一步计划**：下一轮定时唤醒执行 **Wave 2**，分两步完成 `static_analyzer.py` + `pipeline.py` 4 步流水线总装（含真实 DeepSeek 冒烟）以及 `dry-run` + 两段短事务 POST-SSE 流式接口（跑通 `FN-01`~`FN-08`）。

### 2026-12-15（试跑首轮 · Wave 0）
- **完成内容**：初始化 Monorepo 骨架、`.env.example`、`docker-compose.yml`、`sandbox/Dockerfile`；安装前后端依赖；冻结 `backend/review_engine/schemas.py`、`backend/app/schemas/` 与 `frontend/src/types/api.ts`。
- **验收门禁结果**：
  - `ruff check`：`All checks passed!`
  - `pytest`：`49 passed`
  - `npx vue-tsc --noEmit`：0 errors
  - `npm run build`：构建通过
- **下一步计划**：启动 Docker Desktop 后，下一轮先补跑 `educode-sandbox:alpine` 镜像构建冒烟，随即并行推进 Wave 1 四轨开发。
