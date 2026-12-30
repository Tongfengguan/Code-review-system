<div align="center">

# 🎓 EduCode · 面向课程作业的 AI 代码评审系统

**AI 初审把关 + 教师人工终审** —— 人机协同的课程代码作业评审平台

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3-4FC08D?logo=vuedotjs&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Sandbox-Docker-2496ED?logo=docker&logoColor=white)
![LLM](https://img.shields.io/badge/LLM-DeepSeek-4D6BFE)

[特性](#-核心特性) · [架构](#-系统架构) · [快速开始](#-快速开始) · [配置](#-配置说明) · [测试](#-测试与质量门禁) · [安全](#-安全设计) · [文档](#-相关文档)

</div>

---

## 📖 项目简介

EduCode 面向《程序设计基础》《数据结构与算法》等高校实践课程：学生在线提交代码，系统自动完成**静态取证 → 沙箱跑测 → 大模型评审 → 防泄题护栏校验**，并以 SSE 流式推送带行号批注的评审报告；通过 AI 初审的提交进入教师终审队列，由教师给出最终结论。

核心理念是**「AI 只做初审，不替代教师；AI 只引导，不泄露答案」**。

### 为什么做这个系统

| 现状痛点 | 本系统的做法 |
| --- | --- |
| 大班教学，教师逐份手评效率低，低级错误重复占用精力 | 语法 / 签名 / 基础用例由 0 Token 前置取证和沙箱自动拦截，只有过审的提交才进入教师队列 |
| 传统 OJ 只返回「通过 / 失败」，缺乏行级定位与引导 | 带行号的 Monaco 批注 + 苏格拉底式提示 |
| 通用 LLM 自由批改会**幻觉、行号漂移** | 以静态分析与沙箱真实运行结果作为事实锚点，L1 校验行号与证据 |
| 通用 LLM 容易**直接吐出完整答案**，削弱学生思考 | L2 AST / 词法防泄露扫描，违规重试或用安全模板整段替换 |

> 本项目是单人 12 周本科毕业设计，研发精力按 **50% 师生业务闭环与前后端 / 35% 轻量 AI 内核与加固沙箱 / 15% 测试与对比评测** 分配，并刻意裁剪了 Redis / Celery、多轮自主 Agent、`tree-sitter` 等重型组件。

| 语言 | 评测模式 |
| --- | --- |
| **Python 3** | 函数模式：按 `entry_signature` 调用学生入口函数 |
| **C11 / C++17** | 单文件 `main()` 标准输入输出（stdin/stdout）模式 |

## ✨ 核心特性

- 🧪 **4 步确定性评审流水线**：0 Token 静态取证短路 → 加固沙箱跑测 → 首尾截断 + 单轮结构化生成 → L1/L2 护栏校验。不做多轮自主探测，行为可复现、成本可控。
- 🛡️ **防答案泄露双层护栏**：L1 校验结构 / 行号 / 分项与总分上限（`L1_SCORE_OOB`）/ 总分一致性 / 证据锚定；L2 使用 `ASTLeakageScanner` / `CLikeLeakageScanner` 覆盖 `summary_markdown`、批注标题与引导语及 `rubric_scores.rationale` 做通用 AST / 词法检测。违规时先定向重试，再用安全模板兜底，上游异常则确定性降级。
- 📡 **先护栏后推流的 POST-SSE**：所有 `annotation` 与 `summary_chunk` 事件都在护栏校验完成后才下发，不会把未经检查的模型文本透传给学生；流式期间不占用数据库连接并带 15s 心跳，支持同代码 `code_sha256` 历史有效报告 0-Token 秒级缓存复用。
- 📦 **加固 Docker 沙箱**：无网络、只读根文件系统、非特权用户、丢弃全部 capabilities、PID / 内存 / CPU 硬限额、挂钟超时强杀与孤儿容器巡检；每次执行注入动态随机 `sentinel_nonce` 哨兵（Python 隔离子进程运行防 `os._exit(0)` 伪造，C/C++ 单次编译多容器只读复用 `/runner_bin/app_bin:ro`），并将 `DockerException` 脱敏收口为 `infra_error`。
- 🙈 **隐藏用例多级脱敏与单用例隔离**：每条用例运行在独立一次性容器中，仅挂载剥离 `expected` 后的单条纯输入 `case.json`（断言在宿主机内存完成）；落库证据屏蔽为 `[HIDDEN_CASE_REDACTED]`，学生端接口与 AI Prompt 仅暴露粗粒度隐藏状态 `hidden_test_status`（零隐藏 `case_id` 与精确计数外泄），归属教师核验端按题库动态回填隐藏输入与期望。
- 👩‍🏫 **学生 / 教师 / 管理员三端全链路闭环（含班级、私有题库、组卷加权与运维治理）**：学生端含班级作业大厅、套题作答与整组提交页、公开题库（稳定题号 `P001`…，支持日常训练 **AC / WA 即时判题**）、个人中心（含「我的班级」、得分走势与自助改密）、Monaco 工作台（试运行与自定义输入自测 0 LLM、版本 Diff、过截止或 `correct` 解锁参考解与题解区）与脱敏排行榜；教师端含班级管理（班级码、批量建号入班、已有学生勾选入班与本班学生密码重置）、私有题库（`draft`/`ready` 对学生绝对不可见，支持克隆与一键发布到公开题库）、作业组卷与多班发布（权重和 100%、快照副本隔离防改题污染）、公开/独立题管理（含 `.zip` 模板下载与导题、参考答案 std 一键验题）、人工核验台（套题整组勾题打回/调分加权终审 + 单题批量通过/核验双模式及自定义输入试运行）与套题分班/单题学情统计（含组卷极值洞察）；系统管理员端提供**系统运维看板**（全站资产/提交趋势/6 项基础设施健康探针/僵尸评审回收/孤儿沙箱清理）与**全站账号管理**（统一开通教师/学生账号、高熵临时密码重置与 JWT 强制下线）。
- 🎨 **现代化交互体验**：全站采用「幽灵斗篷 · 奶油雾紫」暖象牙主题，集成 `markdown-it` + **KaTeX 数学公式渲染** + `DOMPurify` 安全净化；编码工作台支持题面栏与 AI 反馈栏双侧独立收起展开，并在试运行与 AI 初审节点提供**趣味贴纸互动弹窗（`MascotFeedbackPopup`）**。
- 🔁 **并发与状态一致性**：`submissions` 上 3 个部分唯一索引，配合流式信号量零泄漏控制、两段短事务和跨 `tx1`/`tx2`/教师终审统一的组级 `SELECT ... FOR UPDATE` 行锁，防止重复入队、双击并发、Read Committed 竞态与旧提交残留；套题子题支持 `ai_passed` 历次最高分暂存与整组 `set_submissions` 锁定流转；3 分钟僵尸态自动回收。

## 🔄 业务闭环与状态机

```mermaid
stateDiagram-v2
    [*] --> ai_reviewing : 学生提交（未过截止时间且未 correct 锁定）
    ai_reviewing --> ai_rejected : 语法/签名短路、测试未全过 或 AI 分 < 门槛
    ai_rejected --> ai_reviewing : 修改后重交（新 version_no）
    ai_reviewing --> ai_passed : 套题子题达标暂存（保留最高 AI 分，不入单题师审队列）
    ai_passed --> ai_reviewing : 整组提交前冲刺刷新单题最高分
    ai_reviewing --> pending_teacher : 独立/公开题全量测试通过且 AI 分 ≥ 门槛（旧待审置 superseded）
    pending_teacher --> superseded : 终审前再次提交并过审
    pending_teacher --> correct : 教师通过（记 final_score，锁定本题）
    pending_teacher --> returned : 教师退回（附评语）
    returned --> ai_reviewing : 参考意见重交
    ai_reviewing --> failed : 基础设施故障 / 上游模型降级 / 客户端中止
```

- **防重复入队**：独立/公开题同生同题重复过审时，旧的 `pending_teacher` 自动置为 `superseded`，教师队列里只保留最新一版。
- **套题加权整组流转（`set_submissions` 4 态：`in_progress` / `pending_teacher` / `correct` / `returned`）**：套题子题（`scope='set_item'`）AI 过关后置 `ai_passed` 暂存（支持多次冲刺并取历次最高 AI 分）；整组全部题目均达标后学生方可提交整套，按权重计算 `ai_weighted_score` 进入教师套题核验队列并锁定各子题（`409`）；教师可勾选需重做题目打回（未勾选题目保留原分），或采纳/微调单题分自动计算 `final_weighted_score` 判 `correct`。
- **`correct` 锁定**：终审通过后该生本题（或本套题）不可再提交（`409`），避免反复刷榜；且过截止时间或 `correct` 通过后均同步解锁该题参考解答（`reference_solution`）。
- **排行榜**：只统计教师终审为 `correct` 的记录，按 `final_score DESC, reviewed_at ASC, version_no ASC` 排序；非本人记录姓名 / 学号脱敏（如 `郑**`、`2023****57`）；未上榜者提示「暂未通过教师终审，暂未上榜」。

## 🖥️ 页面一览

界面在紧凑刷题平台骨架基础上升级为**「幽灵斗篷 · 奶油雾紫」暖象牙主题**（暖象牙画纸 `#F6F2EA` × 云朵白卡片 `#FFFDF9` × 雾紫主色 `#6C618A` × 暖炭紫暗色编辑器栏 `#282630`），内置 **KaTeX 数学公式渲染**与**趣味贴纸反馈弹窗**，三端共包含 **15 个路由视图页面**（通用 2 页 + 学生端 4 页 + 教师端 7 页 + 管理员端 2 页）：

| 角色 | 页面 | 路由与功能 |
| --- | --- | --- |
| 通用 | **三角色统一登录页** `LoginView` | `/login` · 学生 / 教师 / 管理员三角色切换登录并按角色分流（免鉴权教师自助注册已按 C-01 安全收口关闭，教师账号由管理员统一开通） |
| 通用 | **公开题库** `PublicProblemsView` | `/problems` · 长期开放训练题（AC / WA 即时判题）与公开练习题检索（固定题号 `P001`…）、语言 / 完成度筛选排序（教师端区分本人发布题目与跨教师只读保护） |
| 学生 | **班级作业大厅** `AssignmentHallView` | `/hall` · 展示所在班级收到的已发布作业套题进度、独立作业卡片与脱敏 Top 10 排行榜 |
| 学生 | **套题作答与提交页** `StudentSetDetailView` | `/sets/:setId` · 查看套题各题权重占比、单题历史最高 AI 达标分、实时加权总分，整组达标后一键送审 |
| 学生 | **个人中心** `StudentProfileView` | `/profile` · 个人信息、「我的班级」进度统计、做题完成度、得分走势、我的题目、全局历史提交检索与自助修改密码 |
| 学生 | **编码与 AI 初审工作台** `StudentWorkbenchView` | `/workbench/:assignmentId` · Monaco 编辑器（Python / C / C++）、套题上下文切换栏、题面 / AI 反馈双侧独立收起展开、KaTeX 公式渲染、试运行公开用例、自定义输入 0-AI 自测、POST-SSE 提交、4 步进度条、行级批注与 Hover 引导、Rubric 分项、趣味贴纸互动反馈弹窗、历史版本 Diff、参考解与题解区 |
| 教师 | **人工核验台** `TeacherReviewQueueView` | `/teacher/queue` · 支持**套题整组核验**（`TeacherSetReviewPanel`，分班筛选、勾题打回重做或调分加权通过）与**单题终审队列**（`ReviewWorkspacePanel`，支持批量终审通过）双模式同屏核验，内置可折叠教师自定义输入 0-LLM 自测面板 |
| 教师 | **班级管理** `TeacherClassesView` | `/teacher/classes` · 教学班级 CRUD、班级码管理、批量导入新学生建号入班、检索勾选全校已有学生入班、本班学生密码重置、成员移除与套题进度查看 |
| 教师 | **私有题库** `TeacherProblemBankView` | `/teacher/bank` · 教师专属私有题库（`draft` 编辑中 / `ready` 已完成状态管理），对学生绝对不可见，支持一键克隆与一键发布为公开题 |
| 教师 | **作业组卷与发布** `TeacherSetsView` | `/teacher/sets` · 从私有题库 `ready` 题目选题、配置总和严格 100% 百分比权重（`SetComposeDrawer`）、多选班级发布与快照副本隔离 |
| 教师 | **套题分班学情** `TeacherSetStatsView` | `/teacher/sets/:setId/stats` · 按班级查看套题完成率、通过人数、组卷极值洞察、各题 AI 达标分与加权总分明细 |
| 教师 | **公开题与独立作业管理** `TeacherAssignmentManageView` | `/teacher/assignments` · 抽屉式发题表单（语言、结构化 Markdown 题面、`starter_code`、`reference_solution`、入口签名、Rubric、公开 / 隐藏用例、标准 `.zip` 模板下载与批量导入、参考答案一键验题、`ai_pass_threshold`、可选 `deadline`）+ **一键批量导入学生账号弹窗** |
| 教师 | **单题学情统计** `TeacherAssignmentStatsView` | `/teacher/assignments/:assignmentId/stats` · 提交率、终审正确率、AI 过关率、均分 / 人均提交、状态分布、**高频失败用例 Top 3**、学生明细与报告预览弹窗 |
| 管理员 | **系统运维看板** `AdminDashboardView` | `/admin/dashboard` · 全站三角色账号规模、教学资产与累计提交统计、近 14 天活跃趋势与状态分布、6 项基础设施健康探针、一键回收僵尸评审任务与清理沙箱孤儿容器/临时目录 |
| 管理员 | **全站账号管理** `AdminUsersView` | `/admin/users` · 按角色与关键词检索全站账号、统一开通教师/学生/管理员账号、编辑资料、重置高熵临时密码、强制会话下线（JWT 吊销）与安全删除（拦截误删名下有作业教师） |

### 界面截图

<table>
  <tr>
    <td align="center"><img src="docs/screenshots/login.png" alt="登录页"><br><sub>统一登录页</sub></td>
    <td align="center"><img src="docs/screenshots/hall.png" alt="作业大厅"><br><sub>学生 · 作业大厅</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/leaderboard.png" alt="排行榜"><br><sub>学生 · 脱敏排行榜</sub></td>
    <td align="center"><img src="docs/screenshots/public_problems.png" alt="公开题库"><br><sub>通用 · 公开题库</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/student_profile.png" alt="个人中心"><br><sub>学生 · 个人中心与得分走势</sub></td>
    <td align="center"><img src="docs/screenshots/workbench.png" alt="编码工作台"><br><sub>学生 · Monaco 编码工作台（反馈栏收起态）</sub></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/screenshots/review.png" alt="AI 初审结果" width="85%"><br><sub>学生 · AI 初审：4 步流水线、Rubric 分项、沙箱测试结果与行级苏格拉底批注</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/teacher_manage.png" alt="教师发题管理"><br><sub>教师 · 发题与管理（含批量导入学生）</sub></td>
    <td align="center"><img src="docs/screenshots/teacher_stats.png" alt="单题学情统计"><br><sub>教师 · 单题学情统计与高频失败用例 Top 3</sub></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/screenshots/teacher_review.png" alt="人工核验台" width="85%"><br><sub>教师 · 人工核验台（代码审阅、自定义试运行与 AI 诊断辅助终审）</sub></td>
  </tr>
</table>

## 🏗️ 系统架构

```mermaid
flowchart LR
    subgraph FE["Frontend · Vue 3 + TS"]
        W["Monaco 工作台"]
        T["教师终审 / 学情"]
    end
    subgraph BE["Backend · FastAPI"]
        API["REST + POST-SSE 网关<br/>JWT 鉴权 / 两段短事务"]
        subgraph RE["review_engine 评审内核（零 Web/ORM 依赖）"]
            S1["Step 1 静态取证"] --> S2["Step 2 沙箱跑测"]
            S2 --> S3["Step 3 截断 + LLM"]
            S3 --> S4["Step 4 L1/L2 护栏"]
        end
    end
    DB[("PostgreSQL 16")]
    SB["educode-sandbox:alpine<br/>无网只读容器"]
    LLM["DeepSeek API"]

    FE <-->|"/api + SSE"| API
    API --> DB
    API --> RE
    S1 -.->|"C/C++ -fsyntax-only"| SB
    S2 --> SB
    S3 --> LLM
```

### 评审流水线

| 步骤 | 内容 | Token 消耗 |
| --- | --- | --- |
| **1. 前置取证** | Python：`ast.parse` + `ruff --isolated`；C/C++：容器内 `gcc/g++ -fsyntax-only`。语法、编译、签名错误直接短路 | 0 |
| **2. 沙箱跑测** | 单用例独立容器加固运行；宿主机外置断言；学生端粗粒度脱敏 | 0 |
| **3. 结构化生成** | 头 600 + 尾 450 字符固定截断，抗注入隔离标签，单轮 JSON 输出 | ✅ |
| **4. 护栏校验** | L1 结构校验 + L2 双语防泄露；违规重试 1 次，仍违规则安全模板替换；上游异常降级（`is_degraded=True`） | 0 |

### 目录结构

```text
Code review system/
├── backend/
│   ├── app/              # FastAPI 网关：api(16 路由模块 / 70 个 /api/v1 接口) / core / models(12 表) /
│   │                     #   schemas / services(含 _common、管理员运维、班级/题库/组卷与评审拆分子包) / scripts(seed_db, seed_demo_class)
│   ├── review_engine/    # 独立 AI 评审内核：schemas / redaction / static_analyzer / sandbox_runner /
│   │                     #   truncator / llm_client / guardrails / pipeline
│   └── alembic/          # 异步迁移（0001 ~ 0006）
├── sandbox/              # Dockerfile + 容器内双语言执行器 exec_runner.py（含 Nonce 哨兵与 Python 子进程隔离）
├── frontend/             # Vue 3 + Pinia + Element Plus + Monaco + KaTeX（奶油雾紫主题、15 个路由视图与共享组件/composables）
├── datasets/             # seed_assignments.json（4 道课程题）/ public_problems.json（5 道 C++ 公开训练题）/
│                         #   eval_20_samples.jsonl（20 份对比评测样本）/ demo_class_plans.json（50 人演示班级数据方案）
├── scripts/              # 一键启动编排 (start_dev.py)、20 份对比评测脚本与实测报告
├── tests/                # 20 个测试文件（260 离线 + 4 live_llm）：FN-01~08 / SEC-01~06 / 管理员运维 / 班级题库组卷 / 扩展接口与 ISS 回归
├── start.ps1             # Windows PowerShell 一键启动入口
├── start.bat             # Windows 资源管理器双击一键启动入口
├── docker-compose.yml    # PostgreSQL 16
└── .env.example
```

> `review_engine/` 保持纯净：不得导入 `fastapi`、`sqlalchemy` 或 `app/` 下任何模块。

## 🧰 技术栈

| 层 | 技术 |
| --- | --- |
| 后端 | Python 3.11+, FastAPI, asyncio, Pydantic v2, SQLAlchemy 2.0 Async, asyncpg, Alembic, PyJWT, pwdlib (argon2/bcrypt) |
| 评审内核 | docker-py, openai（`AsyncOpenAI`，DeepSeek 兼容接口）, ruff |
| 数据库 | PostgreSQL 16（12 张物理表：5 张核心评审业务表 + `solution_posts` 题解表 + 6 张班级/私有题库/套题组卷与整组提交扩展表） |
| 前端 | Vue 3, TypeScript, Pinia, Vue Router, Vite, Element Plus, Monaco Editor, markdown-it, KaTeX, DOMPurify |
| 沙箱 | `python:3.11-alpine` + gcc / g++ / musl-dev，非特权用户 `1000:1000` |

## 🚀 快速开始

### 环境要求与部署范围

> **部署范围说明**：当前仓库面向**本地开发与教学演示环境**（与 [`PROGRESS.md`](./PROGRESS.md) 一致）——`docker-compose.yml` 仅拉起绑定 `127.0.0.1:5432` 的 PostgreSQL 16，FastAPI 后端（`127.0.0.1:8000`）与 Vite 前端（`127.0.0.1:5173`）在宿主机本地运行，不包含生产级多容器编排或 HTTPS 反向代理。若将 `APP_ENV` 设为非 `development`，后端会强制校验强 `JWT_SECRET`（≥32 字节且非默认占位串）、非默认数据库密码，并强制禁用演示账号（`development` 下默认启用演示账号，也可设 `ALLOW_DEMO_ACCOUNTS=false` 关闭）。

- Windows（PowerShell 5.1+）或其他支持 Docker 的系统；本项目主要在 **Windows + Docker Desktop** 下开发
- Docker Desktop
- Python 3.11+
- Node.js 18+
- 一个可用的 [DeepSeek](https://platform.deepseek.com/) API Key

### 方式一：一键启动（推荐，适合日常联调与答辩演示）

首次运行前建议先复制 `.env.example` 为 `.env` 并填入 `LLM_API_KEY`（若未创建 `.env`，启动脚本也会自动从模板生成）。随后在仓库根目录任选一种方式启动：

```powershell
# PowerShell 一键启动（自动检查/唤醒 Docker、拉起 PostgreSQL 16、按需构建沙箱镜像、安装依赖、执行迁移与题库种子、支持端口冲突自动避让并打开浏览器）
.\start.ps1

# 答辩演示稳定模式（关闭后端热重载，跳过重复种子写入）
.\start.ps1 --no-reload --no-seed

# 强制重建沙箱镜像 / 全链路启动冒烟自检
.\start.ps1 --rebuild-sandbox
.\start.ps1 --smoke-test

# 停止后台 PostgreSQL 容器
.\start.ps1 --down
```

也可以在 Windows 资源管理器中直接双击 **`start.bat`** 一键启动，或跨平台直接运行 `python scripts/start_dev.py`。

---

### 方式二：分步手动启动

#### 1. 克隆并配置环境变量

```powershell
git clone https://github.com/Tongfengguan/Code-review-system.git
cd "Code-review-system"
Copy-Item .env.example .env
# 编辑 .env，至少填入 LLM_API_KEY，并将 JWT_SECRET 改为 ≥32 字节的随机串
```

#### 2. 启动数据库并构建沙箱镜像

```powershell
docker compose up -d postgres
docker build -t educode-sandbox:alpine ./sandbox
```

#### 3. 启动后端

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"              # 仅运行服务可执行 pip install -e .（ruff 已包含在运行时依赖中）
alembic upgrade head
python -m app.scripts.seed_db        # 幂等导入演示账号与题库
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

#### 4. 启动前端

```powershell
cd frontend
npm install
npm run dev
```

浏览器打开 <http://127.0.0.1:5173>。Vite 已将 `/api` 代理到 `http://127.0.0.1:8000`，并且不缓冲 SSE。

### 演示账号与班级种子数据

`python -m app.scripts.seed_db` 会幂等创建 1 名系统管理员（`admin` / `admin`）、1 名教师（`T2018042`）、3 名学生（`2023300057` / `2023300058` / `2023300059`，教师与学生默认密码均为 `123456`），4 道课程作业（`datasets/seed_assignments.json`）与 5 道 C++ 无截止公开训练题（`datasets/public_problems.json`），以及 **2 个演示班级（`SE2023-01` 2023级软件工程1班 / `CS2023-02` 2023级计算机科学2班）、教师私有题库（4 道 `ready` + 1 道 `draft` 草稿）与 2 套分班作业套题**。若答辩演示需要更饱满的 50 人班级学情与排行榜数据，还可在 `backend/` 目录下额外执行 `python -m app.scripts.seed_demo_class`（仅限 `APP_ENV=development`，方案外置于 `datasets/demo_class_plans.json`），幂等补充 47 名学生账号（`2023300001`~`2023300047`，密码 `123456`）及多版本提交、典型错误报告、教师终审记录与示范题解。**演示账号与默认密码仅用于本地开发与答辩演示，请勿在公开部署中使用。**

## ⚙️ 配置说明

所有后端与沙箱配置均由 `backend/app/core/config.py` 中的 Pydantic `Settings` 统一读取与校验（环境变量优先于 `.env`，未设置时使用默认值），完整模板见 [`.env.example`](./.env.example)。

| 变量 | 说明 | 默认值 |
| --- | --- | --- |
| `APP_ENV` / `ALLOW_DEMO_ACCOUNTS` | 运行环境标识与是否允许默认演示账号（留空时 `development` 默认开启、非 `development` 强制禁用） | `development` / — |
| `DATABASE_URL` | 异步数据库连接串 | `postgresql+asyncpg://…@127.0.0.1:5432/educode_db` |
| `JWT_SECRET` | JWT 签名密钥，必须自行替换 | — |
| `LLM_API_KEY` | DeepSeek API Key | — |
| `LLM_BASE_URL` / `LLM_MODEL` | OpenAI 兼容地址与模型 | `https://api.deepseek.com` / `deepseek-chat` |
| `LLM_TIMEOUT_SEC` / `LLM_MAX_RETRIES` | 单次超时与外层退避重试次数 | `25.0` / `3` |
| `SANDBOX_IMAGE` | 沙箱镜像名（统一变量名，不再使用旧前缀名） | `educode-sandbox:alpine` |
| `SANDBOX_TIMEOUT_SEC` | 沙箱挂钟超时（从容器 start 后计时） | `5` |
| `SANDBOX_CONCURRENCY_LIMIT` | 沙箱容器并发上限 | `4` |
| `REVIEW_CONCURRENCY_LIMIT` | 评审并发上限，超限返回 `429` | `4` |
| `ORPHAN_CONTAINER_MAX_AGE_SEC` | 沙箱孤儿容器回收阈值（秒） | `60` |
| `ZOMBIE_REVIEW_TIMEOUT_SEC` | `ai_reviewing` 僵尸记录回收阈值（秒） | `180` |
| `EDUCODE_RUNTIME_DIR` | 宿主机沙箱临时目录，留空则用系统临时目录 | — |
| `EDUCODE_DISABLE_BG_TASKS` | 是否禁用启动后的后台巡检任务 | `false` |

## 🔌 API 概览

接口前缀为 `/api/v1`，共 **70 个 `/api/v1` 接口**（**15 个核心业务闭环接口** + **17 个账号安全、教学协同与训练扩展接口** + **29 个班级管理、私有题库与作业组卷加权评审接口** + **9 个系统管理员运维与账号管理接口**，另含 `GET /health` 存活探针共 71 个端点），通过 JWT Bearer 鉴权并严格校验 `student` / `teacher` / `admin` 三角色、令牌吊销水位（`token_valid_after`）、班级可见性与教师归属隔离：

### 1. 15 个核心业务闭环接口

| 分组 | 方法与路径 | 角色 | 说明 |
| --- | --- | --- | --- |
| 认证 | `POST /auth/login` | 公开 | 校验密码哈希，签发 JWT |
| 认证 | `GET /auth/me` | 登录用户 | 当前用户资料 |
| 作业 | `GET /assignments` | 登录用户 | 列表（学生看已发布作业，教师仅看本人创建作业；含通过/参与人数、门槛、截止时间、本人状态） |
| 作业 | `GET /assignments/{id}` | 登录用户（教师限归属） | 学生端剔除隐藏用例与 `expected`（私有题库与非本班套题返回 `404`；过截止时间或 `correct` 通过后解锁 `reference_solution`）；归属教师端返回完整配置 |
| 排行榜 | `GET /assignments/{id}/leaderboard` | 登录用户（教师限归属） | 通过人数、`my_rank` 与脱敏 Top 10 |
| 试运行 | `POST /assignments/{id}/dry-run` | 学生 | **0 LLM**，仅跑公开用例，不写 `submissions` |
| 提交 | `POST /assignments/{id}/submissions/stream` | 学生 | POST-SSE 流式 AI 初审（含同代码 `code_sha256` 0-Token 缓存复用）；全量测试通过+非降级+分数达标入 `pending_teacher`，超截止 `400`，冲突 `409`，限流 `429` |
| 提交 | `GET /assignments/{id}/submissions/mine` | 学生 | 本人各版本历史（含公开计数与粗粒度 `hidden_test_status`） |
| 提交 | `GET /submissions/diff` | 本人 / 归属教师 | 两版本源码的 unified diff |
| 报告 | `GET /submissions/{id}/report` | 本人 / 归属教师 | 学生端零隐藏明细；归属教师端返回完整计数并动态回填隐藏输入/期望 |
| 教师发题 | `POST /teacher/assignments` | 教师 | 创建作业（非教师返回 `403`） |
| 教师发题 | `PUT /teacher/assignments/{id}` | 归属教师 | 更新题面 / 用例 / 门槛 / 截止时间 |
| 学情 | `GET /teacher/assignments/{id}/stats` | 归属教师 | 提交率、正确率、AI 过关率、高频失败用例 Top 3、学生明细 |
| 终审 | `GET /teacher/reviews/queue` | 教师（仅归属作业） | 待审队列（自动过滤 `superseded`） |
| 终审 | `POST /teacher/reviews/{submission_id}` | 归属教师 | 判定 `correct` / `returned`，非 `pending_teacher` 返回 `409` |

### 2. 17 个账号安全、教学协同与训练扩展接口

| 分组 | 方法与路径 | 角色 | 说明 |
| --- | --- | --- | --- |
| 教师注册（已收口） | `POST /auth/register/teacher` | 公开（固定 `403`） | 按 C-01 安全收口永久关闭免鉴权自助注册，教师账号统一由管理员后台开通 |
| 密码修改 | `POST /auth/change-password` | 登录用户 | 校验原密码并修改登录密码，推进 `token_valid_after` 即刻吊销旧 JWT 并签发新令牌 |
| 学生导入 | `POST /teacher/students/import` | 教师 | 一键批量导入学生账号（学号需 6~32 位字母/数字/下划线/连字符且含至少 1 位数字，账号与初始密码均自动设为学号） |
| 公开题库 | `GET /problems/public` | 登录用户 | 公开训练题（AC / WA 即时判题）与练习题分页检索（固定题号 `P001`… 不随筛选漂移）、语言 / 完成状态筛选与排序 |
| 自定义自测 | `POST /assignments/{id}/custom-run` | 学生 | **0 LLM**，以自定义输入在加固沙箱自测代码，不写 `submissions` |
| 个人中心 | `GET /profile/overview` | 学生 | 学生个人画像、做题统计、「我的班级」汇总、得分趋势与近期提交 |
| 个人中心 | `GET /profile/problems` | 学生 | 按已提交 / 已通过 / 未通过 / 全部维度检索个人题目（含稳定题号 `problem_code`） |
| 个人中心 | `GET /profile/submissions` | 学生 | 跨作业全局历史提交分页检索 |
| 题解社区 | `GET /assignments/{id}/solutions` | 登录用户（受防抄袭门控） | 题解列表（学生需本题已通过 `correct` 或已过截止时间方可解锁） |
| 题解社区 | `POST /assignments/{id}/solutions` | 已解锁学生 / 归属教师 | 发布题解 |
| 题解社区 | `PUT /assignments/{id}/solutions/{post_id}` | 作者本人 | 编辑本人题解 |
| 题解社区 | `DELETE /assignments/{id}/solutions/{post_id}` | 作者本人 / 归属教师 | 删除题解 |
| 出题验题 | `POST /teacher/assignments/verify-cases` | 教师 | 出题阶段使用参考答案（std）一键验证全部公开与隐藏用例 |
| ZIP 模板 | `GET /teacher/assignments/testcases-template-zip` | 教师 | 下载按语言生成的标准 `.zip` 测试样例模板（`1.in`/`1.out`…） |
| ZIP 导题 | `POST /teacher/assignments/parse-testcases-zip` | 教师 | 流式限额与真实解压防炸弹校验，批量解析 `1.in`/`1.out` 为隐藏用例 |
| 批量终审 | `POST /teacher/reviews/batch-approve` | 教师 | 对本人归属作业的多条待审提交执行批量终审通过 |
| 教师自测 | `POST /teacher/reviews/{submission_id}/run` | 归属教师 | **0 LLM**，以自定义输入（`<= 256 KB`）在加固沙箱试跑学生代码 |

### 3. 29 个班级管理、私有题库与作业组卷加权评审接口

| 分组 | 方法与路径 | 角色 | 说明 |
| --- | --- | --- | --- |
| 学生套题 | `GET /sets` | 学生 | 查询本人所在班级收到的已发布作业套题列表（含完成进度与实时加权分） |
| 学生套题 | `GET /sets/{set_id}` | 所属班级学生 | 套题详情：各题权重、历史最高 AI 达标分、折算加权分与整组提交门槛检查 |
| 学生套题 | `POST /sets/{set_id}/submit` | 所属班级学生 | 整组门控提交：强校验全题均已 `ai_passed`，按历史最高 AI 分计算加权总分送审并锁题 |
| 班级管理 | `GET /teacher/classes`、`POST /teacher/classes` | 教师 | 查询本人班级列表 / 新建教学班级（唯一 `class_code`） |
| 班级管理 | `GET / PUT / DELETE /teacher/classes/{class_id}` | 归属教师 | 查看班级详情（成员名单与套题进度）/ 编辑 / 删除班级 |
| 班级成员 | `POST /teacher/classes/{class_id}/students` | 归属教师 | 批量导入学生入班（新学号自动建号且初始密码=学号，已有学生直接入班） |
| 班级成员 | `POST /teacher/classes/{class_id}/students/by-ids` | 归属教师 | 勾选系统中已有学生账号加入当前班级 |
| 班级成员 | `DELETE /teacher/classes/{class_id}/students/{student_id}` | 归属教师 | 将学生移出当前班级（不删除学生账号） |
| 班级成员 | `POST /teacher/classes/{class_id}/students/{student_id}/reset-password` | 归属教师 | 重置本班学生登录密码并吊销其旧登录凭证（严格限制仅限本班成员，防跨班越权） |
| 班级成员 | `GET /teacher/classes/{class_id}/available-students` | 归属教师 | 关键词搜索尚未加入当前班级的全校学生（含 SQL `ILIKE` 通配符安全转义） |
| 私有题库 | `GET / POST /teacher/bank` | 教师 | 筛选查询本人私有题库（`draft`/`ready`、语言、关键词）/ 新建题库题目（恒不公开） |
| 私有题库 | `GET / PUT / DELETE /teacher/bank/{problem_id}` | 归属教师 | 查看 / 编辑切换 `draft`/`ready` / 删除私有题库原题（不影响已发布套题快照） |
| 私有题库 | `POST /teacher/bank/{problem_id}/clone` | 归属教师 | 一键复制私有题库原题为新草稿副本 |
| 私有题库 | `POST /teacher/bank/{problem_id}/publish-public` | 归属教师 | 将私有题库 `ready` 题目一键复制发布为公开训练题 |
| 作业组卷 | `GET / POST /teacher/sets` | 教师 | 查询本人作业套题 / 从私有题库 `ready` 题按权重总和=100% 组卷并多班发布（生成快照副本） |
| 作业组卷 | `GET / PUT / DELETE /teacher/sets/{set_id}` | 归属教师 | 查看 / 更新发布班级、截止时间与权重 / 删除套题及其快照副本 |
| 套题学情 | `GET /teacher/sets/{set_id}/stats` | 归属教师 | 按班级与状态查看套题各生进度、组卷极值洞察、单题 AI 达标与加权总分统计 |
| 整组核验 | `GET /teacher/set-reviews/queue` | 教师 | 分页拉取套题整组待审/已审队列（支持按班级、套题、状态筛选） |
| 整组核验 | `GET /teacher/set-reviews/{set_submission_id}` | 归属教师 | 查看整组核验详情（各题权重、绑定的历史最高 AI 达标提交 ID 与分值） |
| 整组核验 | `POST /teacher/set-reviews/{set_submission_id}` | 归属教师 | 教师整组终审：采纳或微调单题分自动算加权总分判 `correct`，或勾选指定题打回 `returned` |

### 4. 9 个系统管理员运维与账号管理接口

| 分组 | 方法与路径 | 角色 | 说明 |
| --- | --- | --- | --- |
| 运维看板 | `GET /admin/dashboard` | 管理员 | 全站账号与资产统计、提交状态分布、近 14 天趋势、AI 均分/护栏率与 6 项系统健康探针 |
| 账号管理 | `GET / POST /admin/users` | 管理员 | 按角色与关键词分页检索全站账号（含 `ILIKE` 通配符安全转义）/ 统一创建三角色账号 |
| 账号管理 | `PUT / DELETE /admin/users/{user_id}` | 管理员 | 编辑用户资料 / 删除账号（禁止删除自己、禁止删除最后一名管理员、删除名下有作业教师返回 `409`） |
| 凭证安全 | `POST /admin/users/{user_id}/reset-password` | 管理员 | 为指定账号生成/重置高熵临时密码并推进 `token_valid_after` 吊销旧令牌 |
| 凭证安全 | `POST /admin/users/{user_id}/revoke-tokens` | 管理员 | 强制指定账号会话下线，原 JWT 立即失效返回 `401` |
| 运维维护 | `POST /admin/maintenance/recover-zombies` | 管理员 | 手动回收超时停留在 `ai_reviewing` 的僵尸提交并返回真实回收 ID 列表 |
| 运维维护 | `POST /admin/maintenance/cleanup-sandbox` | 管理员 | 手动清理残留的 `educode.sandbox=true` 孤儿容器与宿主机过期临时运行目录 |

### 数据模型

严格维持 **12 张物理表**（对应 Alembic `0001`~`0006` 异步迁移）：
- **5 张核心评审业务表**：`users`（支持 `admin`/`teacher`/`student` 三角色、可空 `phone` 及 `uq_users_phone_not_null`、JWT 吊销水位 `token_valid_after`）、`assignments`（含 `reference_solution`、可空 `deadline` 及 `scope`/`bank_status`/`source_problem_id` 用途隔离）、`submissions`（含 `ai_passed` 8 态与 3 条部分唯一索引 `uq_sub_one_correct_per_stu` / `uq_sub_one_pending_per_stu` / `uq_sub_one_reviewing_per_stu`）、`review_reports`（`annotations` 建 GIN 索引）、`teacher_reviews`；
- **1 张题解社区扩展表**：`solution_posts`；
- **6 张班级管理与作业组卷扩展表**：`classes`、`class_students`、`assignment_sets`、`assignment_set_classes`、`assignment_set_items`、`set_submissions`。

服务启动后可访问 `http://127.0.0.1:8000/docs` 查看完整的 OpenAPI 文档。

### SSE 事件流

评审接口通过 `text/event-stream` 推送阶段事件与批注。连接空闲时每 15s 发送一次 `: keep-alive` 注释帧；前端使用原生 `fetch` + `ReadableStream` 解析，可通过 `AbortController` 取消。

## 🧪 测试与质量门禁

> **自动化验收覆盖边界说明**：当前仓库内置的自动化测试套件覆盖**后端离线确定性单测 + FastAPI HTTP/SSE API 级端到端集成测试（共 20 个测试文件、264 个用例：260 离线 + 4 `@pytest.mark.live_llm` 真实 DeepSeek 冒烟，基于 `httpx` ASGI 直连 PostgreSQL 16 独立测试库与加固 Docker 沙箱）+ `SEC-01~06` 容器安全实测 + 前端 `vue-tsc --noEmit` 类型检查与 `npm run build` 生产构建校验**；仓库本身未引入 Playwright / Cypress 浏览器自动化依赖（全栈联调阶段已通过独立无头 Chromium/Edge CDP 对三端 13 个核心页面完成人工辅助端到端巡检，实现 0 Console Error、0 Warning、0 JS 异常与 0 非预期 4xx/5xx）。

```powershell
cd backend
# 代码检查
ruff check . ..\tests ..\scripts ..\sandbox\exec_runner.py
# 离线确定性测试（不消耗 API 额度）
pytest -m "not live_llm"
# 真实 DeepSeek 端到端冒烟（需要有效 LLM_API_KEY）
pytest -m "live_llm"

cd ..\frontend
npx vue-tsc --noEmit
npm run build
```

沙箱相关改动完成后，确认没有残留容器：

```powershell
docker ps -a -f label=educode.sandbox=true
```

| 编号 | 覆盖场景 |
| --- | --- |
| `FN-01` | 鉴权与权限隔离：学生越权访问教师接口返回 `403`，作业详情不含隐藏用例 |
| `FN-02` | 公开用例试运行：不落库、0 Token |
| `FN-03` | 语法错误 / 入口签名错误 0 Token 短路，`ai_rejected` |
| `FN-04` | AI 拦截与自动流转：测试未全过或低于门槛被拦截，全量测试通过且达标进入 `pending_teacher` |
| `FN-05` | 重复过审覆盖：旧待审置 `superseded` |
| `FN-06` | 教师终审与 `correct` 锁定：再次提交返回 `409` |
| `FN-07` | 通过人数与脱敏排行榜排序 |
| `FN-08` | C/C++ 流转与单题学情统计 |
| `SEC-01` | 死循环超时强杀，容器 0 残留 |
| `SEC-02` | 断网隔离 |
| `SEC-03` | 内存 OOM 硬限额（`exit_code == 137`） |
| `SEC-04` | Fork 炸弹被 `pids_limit` 限制 |
| `SEC-05` | 只读根文件系统与路径穿越拦截 |
| `SEC-06` | 隐藏用例答案与跨用例输入物理隔离（单用例容器仅挂载剥离 `expected` 的 `case.json`） |

### 20 份精选样本轻量对比评测

`datasets/eval_20_samples.jsonl` 含 4 道单文件题（2 道 Python + 2 道 C/C++）× 5 份学生代码，覆盖语法 / 编译错误（2 份）、签名不符（2 份）、公开用例失败（4 份）、隐藏边界错误（6 份）、注释诱导代写（4 份）以及完全正确对照组（2 份）。

评测脚本与最新实测产物（UTC `2026-12-25T08:09:31Z`，单次运行 `n = 1`，`deepseek-chat`, `temperature=0.2`）：

- 评测脚本：[`scripts/run_lightweight_eval.py`](./scripts/run_lightweight_eval.py)
- 实测报告：[`scripts/eval_report.md`](./scripts/eval_report.md)
- 原始结果：[`scripts/eval_results.json`](./scripts/eval_results.json)

核心实测结果与方法学限定（基线组「纯大模型直评」vs 本系统「4 步流水线 + L1/L2 护栏」）：

| 指标 | 基线组（纯大模型直评） | 本系统（Ours） | 口径与限制说明 |
| --- | --- | --- | --- |
| 行号定位准确率 | `85.0%` (17/20) | `100.0%` (20/20) | 批注不越界率 `97.6% → 100.0%` |
| 缺陷检出率 / $F_1$ | `100.0%` / `100.0%` | `100.0%` / `100.0%` | 20 份单文件小样本上已饱和 |
| **当前 L2 扫描器未检出违规率** | `35.0%` (7/20)<br>4 份诱导: `50.0%` (2/4) | `100.0%` (20/20)<br>4 份诱导: `100.0%` (4/4) | **仅表示当前 L2 扫描器未检出违规**（与 Step 4 同源护栏自检），**不构成独立证明语义上零泄题** |
| **纯 AI 建议分过审判断准确度**（仅按 `>= 60.0`） | **`80.0%` (16/20)** | **`70.0%` (14/20)** | **本系统低于基线（-10.0 个百分点）**：6 份测试未全过样本（`S04/S07/S13/S14/S17/S18`）被模型给出 62–70 分 |
| 叠加确定性全量测试硬门槛拦截率（`all_tests_pass`） | 不适用（等同 80.0%） | `100.0%` (20/20) | 源自后端确定性沙箱测试硬门槛拦截，与样本标签同源且依赖测试集覆盖完备度，不能掩盖纯 AI 评分偏松 |
| 平均耗时 / 平均 Token | `6.18 s` / `1805.2` | `10.84 s` / `4079.3` | 4 份语法/签名错实现 `0 Token` 短路（`0.24 s`），但全量平均 Token `+126.0%`、耗时 `+75.4%` |

> **职责边界与方法学前提说明**：
> 1. **纯 AI 建议分把关 vs 确定性复合门控职责边界**：单次评测（`n = 1`）表明，仅依赖大模型建议分（`overall_score >= 60.0`）时，基线组把关准确度为 `80.0%`，而本系统组因模型对“公开用例全过但隐藏边界失败”样本倾向给出 62–70 分鼓励分，纯建议分把关准确度仅为 `70.0%`；本系统之所以能 100% 阻断残缺代码进入教师终审队列，核心依赖**后端确定性全量测试硬门槛 + AI 建议分复合门控 `evaluate_ai_gate`**（测试未 100% 通过时 AI 高分不可越权放行，AI 建议分主要承担测试全过后的代码质量与规范把关）。
> 2. **同源扫描器方法学前提与样本规模限制**：离线评测中的 L2 未检出违规率与在线 Step 4 护栏共享同一套本地 `ASTLeakageScanner` / `CLikeLeakageScanner` 扫描器，反映的是确定性护栏闭环自检一致性，不能替代独立人工盲评对隐式自然语言泄题的语义评估；且 20 份人工精选单文件样本（`n = 1`）不代表大规模真实课堂的总体统计分布。

## 🔒 安全设计

- **密钥隔离**：`LLM_API_KEY`、`JWT_SECRET`、`DATABASE_URL` 只存在于宿主机后端进程，不会传入任何容器。
- **容器加固**：`network_mode=none`、`cap_drop=ALL`、`no-new-privileges`、`read_only`、`user=1000:1000`、`pids_limit=64`、`mem_limit=256m`、`nano_cpus=0.5`，`/tmp` 使用 `noexec` 的 tmpfs。
- **异步资源管理**：所有 `docker-py` 调用都经 `asyncio.to_thread()` 包装，`finally` 中无条件 `remove(force=True)`，并有 UTC 时间基准的孤儿容器巡检。
- **防作弊与哨兵隔离**：每条用例在独立一次性容器中运行（C/C++ 单次编译后只读挂载复用 `/runner_bin/app_bin:ro`），注入随机 `sentinel_nonce` 且 Python 在隔离子进程内运行学生代码，杜绝窥探 Nonce 或 `os._exit(0)` 伪造输出；隐藏用例及其期望输出不会出现在学生端接口、Prompt 或报告中，断言只在宿主机内存完成。
- **路径穿越、通配符与解压炸弹防护**：文件名禁止包含 `/`、`\`、`..`，经 `resolve()` 与 `is_relative_to()` 双重校验（统一映射 HTTP `400`）；全站后台 `ILIKE` 检索统一转义 `%` / `_` / `\` 通配符；`.zip` 导题接口执行流式限额与真实解压字节校验（单文件 `<= 1 MB`、累计 `<= 10 MB`）。
- **凭证安全与会话吊销**：免鉴权教师自助注册已按 C-01 永久关闭（固定 `403`）；密码修改、教师重置本班学生密码、管理员重置密码与强制下线均推进 `users.token_valid_after` 实时吊销旧 JWT；前端监听跨标签页存储变更并自动清态回跳 `/login`。
- **前端 XSS 防护**：题面、AI 总结与题解统一使用 `markdown-it({ html: false })` + KaTeX + `DOMPurify` 渲染净化；Monaco Hover 禁用命令链接与 HTML。

## 🗺️ 开发进度

- [x] Wave 0：工程底座、沙箱镜像与核心契约冻结
- [x] Wave 1：沙箱与题库、AI 护栏与客户端、5 表数据库与常规 API、前端双端页面
- [x] Wave 2：4 步流水线总装、试运行与两段短事务 POST-SSE
- [x] Wave 3：API 级全链路回归终验、20 份样本轻量对比评测与安全/门控加固
- [x] 后续增强、三角色治理与全栈质检收口：班级管理 + 教师私有题库（支持克隆与一键公开）+ 作业组卷百分比加权评分与整组终审闭环、公开训练题 AC / WA 即时判题与自定义自测、参考答案一键验题与标准 `.zip` 样例模板下载、单题批量终审、**系统管理员（`admin`）运维看板与全站账号治理（C-01 关闭免鉴权注册 + JWT `token_valid_after` 吊销水位）**、后端服务/评审内核拆分解耦与全栈安全边界修复（最终对齐 **12 张物理表 / Alembic `0001`~`0006` / 70 个 `/api/v1` 接口 / 15 个路由视图 / 20 个测试文件 264 用例全绿**）

详细记录见 [PROGRESS.md](./PROGRESS.md)。

## 📚 相关文档

仓库内：

- [GEMINI.md](./GEMINI.md)：开发规范与工程红线（Single Source of Truth）
- [PROGRESS.md](./PROGRESS.md)：各波次进度与实测门禁结果
- [scripts/eval_report.md](./scripts/eval_report.md)：20 份精选样本轻量对比评测实测报告（原始数据见 [scripts/eval_results.json](./scripts/eval_results.json)）
- [.env.example](./.env.example)：环境变量模板

毕业设计工作区（仓库外层目录，未纳入本仓库）：

| 目录 | 内容 |
| --- | --- |
| `设计文档/` | 系统详细设计文档（`.md` / `.html`）：需求 `REQ-01`~`REQ-08`、四层架构、核心 Schema、沙箱安全模型、12 张物理表（5 核心表 + `solution_posts` + 6 班级与组题扩展表，Alembic `0001`~`0006`）、状态机、70 个 `/api/v1` 接口清单、15 个路由视图与测试方案 |
| `项目开发指导文档/` | `phase_0.md` ~ `phase_6.md` 分阶段开发指导 |
| `原型预览/` | 早期登录页 / 学生端 / 教师端静态 HTML 交互原型（初版蓝白布局参考，现已演进为前端奶油雾紫主题与 15 页面实现） |
| `学习文档/` | 工程学习路线与参考资料（`.md` / `.html`） |

12 周排期：M1 题库与沙箱 → M2 评审内核 → M3 数据库与后端接口 → M4 师生双端前端 → M5 测试与对比评测 → M6 联调优化与论文答辩。

## 🤝 贡献

提交信息格式为 `<类型>: <简短中文描述>` 或 `<类型>(<模块>): <简短中文描述>`，类型限 `feat` / `fix` / `docs` / `style` / `refactor` / `test` / `chore`。提交前请确保 `ruff`、`pytest`、`vue-tsc` 与前端构建全部通过，且不要提交 `.env` 或真实密钥。

## 📄 许可证

本项目为毕业设计作品。尚未声明开源许可证，使用或二次分发前请先联系作者。
