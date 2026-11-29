# team-bot 设计文档 v1.1

> 来源：`prd/需求文档 v1.0.md` + 设计访谈（Q1–Q31）结论。v1.1 变更：不再使用 HarnessRouter，参照 OpenMausBot 自研 harness 驱动层（Q27–Q31）。

## 1. 目标与范围

开源、可自部署的"类真人" bot 协作平台：真人与 bot 在私聊/群聊中协作，bot 绑定项目 repo 产出代码与文档。

### 1.1 首版范围（v1）

| 模块 | 内容 |
|---|---|
| 启动与部署 | `team-bot` CLI 一键启动；本地 SQLite；云端 Postgres + Docker Compose；`--tunnel` 公网访问 |
| 账号 | 邮箱 + 密码注册，强制邮件验证（见 §6） |
| bot 市场 | 创建/配置 bot，公开/私有，fork 与引用 |
| 规范市场 | 创建规范，公开/私有，bot 可挂多个规范 |
| 环境变量 | 全局 / 项目级，加密存储，敏感标记 |
| 聊天 | 私聊、群聊（绑定项目和 repo）、@ 提醒、文档上传 |
| harness | 直接驱动本机 CLI：claude、codex，及通用 ACP 驱动（gemini / qwen / opencode 等） |
| 危险动作 | 工具调用级硬拦截 + 确认卡片 + bypass 授权 |
| 定时任务 | 一句话描述 → cron，全局 / 项目级 |
| bot 邮件 | 仅发信（bot 自有 SMTP 或实例 SMTP 代发） |
| 预置 bot | bot 创建员、bot 规范师 |
| 移动端 | 响应式 PWA + Web Push 推送 |
| 头像 | 运行时 AI 生成头像（图像生成服务由部署者配置） |

### 1.2 延后（v2+）

- 日历（飞书 / Google / Microsoft 365）、bot 参会、读取会议纪要
- bot 收信（IMAP）
- 跨实例中心化市场（v1 预留导入/导出 JSON）
- bot 未被 @ 时主动插话
- 每个 bot 独立容器隔离
- HarnessRouter 作为可选后端（驱动层预留接口）

## 2. 技术栈

| 层 | 选型 |
|---|---|
| 后端 | Python 3.12（uv 管理）、FastAPI、SQLAlchemy 2 + Alembic、Pydantic v2 |
| 实时 | WebSocket（FastAPI 原生） |
| 调度 | APScheduler（进程内） |
| harness 驱动 | asyncio 子进程：claude（Claude Agent SDK for Python / stream-json）、codex（`codex app-server` JSON-RPC）、ACP（JSON-RPC over stdio） |
| 前端 | React + Vite + TypeScript + Tailwind，PWA（vite-plugin-pwa） |
| CLI | Typer |
| 数据库 | SQLite（默认）/ Postgres（云端） |
| 文件存储 | 本地目录 / S3 兼容 |
| 代码风格 | Google Python Style Guide（docstring、注释）；前端 Google TS Style |
| UI 设计 | ui-ux-pro-max-skill 指导设计；插画/头像用图像生成服务 |

## 3. 架构

```
 手机/浏览器 (PWA)
        │ HTTPS + WebSocket
 ┌──────▼─────────────────────────────────────────────────┐
 │ team-bot server (FastAPI, 单进程)                        │
 │  auth · market · specs · envvars · chats · files        │
 │  scheduler · mailer · avatar                            │
 │  ┌─────────────── harness 层 ───────────────┐           │
 │  │ driver registry → claude / codex / acp   │           │
 │  │ permission broker（规则 + bypass + 卡片） │           │
 │  │ team-bot MCP（get_secret、send_email、    │           │
 │  │   create_bot、create_spec…）              │           │
 │  └──────────────────────────────────────────┘           │
 └──────┬──────────────────────┬──────────────────────────┘
        │ SQL                  │ 子进程 (cwd = 绑定 repo)
   SQLite/Postgres     claude / codex / gemini … CLI（复用本机登录）
```

- 所有组件运行在同一台机器（本地电脑或云主机）；远程访问通过公网部署或 `--tunnel`（cloudflared）。
- 驱动层借鉴 OpenMausBot（Apache-2.0）的设计思路，用 Python 重写，不复制其代码。

## 4. harness 驱动层（Q27, Q28, Q30）

### 4.1 驱动

| 驱动 | 接入方式 | 会话续接 | 审批挂钩 |
|---|---|---|---|
| claude | Claude Agent SDK（Python）驱动 `claude` CLI | SDK session id / `--resume` | `can_use_tool` 回调 → broker |
| codex | `codex app-server`（stdio JSON-RPC） | codex thread id | app-server 发来的 approval 请求 → broker；沙箱 `workspace-write` |
| acp | Agent Client Protocol（stdio JSON-RPC），覆盖 gemini / antigravity（`agy acp`）/ qwen / opencode / kimi / deepseek（`dsh acp`）/ codebuddy / zcode | ACP session id | `session/request_permission` → broker |

- 启动时探测本机已安装 CLI 及登录状态；下拉只列可用 harness，不可用的置灰并给出原因。
- 一键安装：每个内置驱动有固定的安装配方（`harness/install.py`，均为 `npm install -g <包>`，不拼接用户输入）。管理员在「系统设置 → Harness」或 Bot 编辑页点安装，服务器后台执行并保留日志，前端轮询进度；完成后重新探测，并提示剩余的登录步骤。没有 npm、EACCES、装完仍不在 PATH 等情况给出具体修复建议。
- 安装与启动：`scripts/install.sh` 一条命令装好 uv、`team-bot` 命令与前端；`team-bot start` 在前端缺失或源码更新时自动构建；`team-bot doctor` 体检环境与各 harness。
- 模型列表与思考强度按驱动提供（claude：模型 + thinking 档位；codex：模型 + reasoning effort；acp：取 agent 声明的配置项）。
- 驱动统一输出规范化事件流（文本增量、工具调用、审批请求、完成、错误），按会话记录为 NDJSON，便于回放与调试。
- 统一接口 `HarnessDriver`，预留 HarnessRouter 后端。

### 4.2 账号与凭据（Q30）

- 默认复用服务器机器上 CLI 的登录与配置（`~/.claude`、`~/.codex` 等），无需再次配置。
- bot 可单独填写 API key 覆盖（以环境变量注入该 bot 的子进程，改走 API 计费）。
- 文档与设置页提示：个人订阅原则上供个人使用，多人共用的云端部署建议配置 API key。

### 4.3 会话映射

- 每个 **(bot, 会话)** 对应一个驱动会话（CLI 进程按需拉起，空闲后回收，下次用续接 id 恢复）。
- 系统提示词：bot 描述 + 规范内容 + 群/项目信息 + 可用工具说明。
- 被 @ 时：把该 bot 上次回复以来的群消息（`发言人: 内容`）+ 本次请求作为输入，流式回传前端。
- 上传文档：保存到会话附件目录，以文件路径交给 bot。
- 同一 bot 在同一会话中串行执行；用户可随时中断当前轮。

### 4.4 工作目录（Q31）

- bot 子进程 `cwd` = 本群为它绑定的 repo（多个 repo 时取项目根目录，并声明可写 repo 列表）；直接在真实目录读写，无需同步。
- 写入绑定 repo 之外的路径 → 视为危险动作，弹确认卡片。
- codex 使用 `workspace-write` 沙箱；claude 由 broker 按路径规则拦截。
- 不做容器隔离（v2 再议），bot 以服务器系统用户身份运行。

## 5. 危险动作与审批（Q12=A, Q13=A, Q14=B, Q29=A）

- **默认危险清单**：删除文件/目录、写入绑定 repo 之外的路径、git push / 强推、数据库 DDL 或批量 DML、远程服务器执行命令、发邮件、对外 HTTP 写请求、安装依赖、读取敏感环境变量。bot 级、项目级可增删规则。
- **硬拦截**：每次工具调用经 permission broker 判定：
  1. 命中规则且无有效 bypass → 推送确认卡片，**一直等待**真人批准/拒绝（不超时；用户可中断该轮）；
  2. 命中规则但有有效 bypass → 放行并记录；
  3. 未命中 → 放行。
- 规则匹配基于工具名 + 参数（shell 命令模式、文件路径、MCP 工具名）。
- **bypass**：授予维度 = 人 × bot × 群聊 × 动作类别，可设有效期、可撤销。
- **确认人**：群内任一真人；私聊中为该用户。
- 所有确认、bypass 授予/撤销写审计日志。
- 等待中的卡片通过 WebSocket + Web Push 通知。

## 6. 账号（Q5=A, Q19=C）

- 邮箱 + 密码（argon2 哈希），JWT（access + refresh），强制邮件验证。
- 第一个注册用户为管理员且免验证。
- 未配置 SMTP 时：验证链接打印到服务端控制台；管理员也可在后台手动通过。

## 7. 市场

### 7.1 bot 市场（Q6=A, Q7=C, Q18=B, Q23=A）

- 公开范围：本实例内所有用户；预留导入/导出 JSON。
- **fork**：复制为自己的 bot，配置独立，环境变量需自行绑定。
- **引用**：直接把他人公开 bot 拉进群聊，使用所有者的规范、模型配置及所有者的 bot 级环境变量 + 当前群项目级环境变量。所有者可按 bot 开关"允许被引用"，开关旁醒目提示凭据泄露风险。
- bot 配置项：名称、头像（可 AI 生成）、邮箱/SMTP（选填）、描述、harness、模型、思考强度、API key 覆盖（选填）、规范（多选）、环境变量（多选）、定时任务、危险清单增删、公开/引用开关。
- **预置 bot**：bot 创建员（工具 `create_bot`）、bot 规范师（工具 `create_spec` / `update_spec`），均先生成草稿卡片，用户确认后落库。工具由 team-bot MCP 提供。

### 7.2 规范市场

- 规范 = 标题 + 分类（需求文档 / 数据分析报告 / 编程…）+ Markdown 正文 + 可见性。
- 预置若干模板规范；bot 挂载规范后，规范正文注入系统提示词。

## 8. 环境变量（Q8=A）

- 作用域：用户全局 / 项目级；可绑定到 bot（全局）或 bot 在某群（项目级）。
- AES-GCM 加密落库，主密钥来自 `TEAM_BOT_SECRET` 或首启生成的 `~/.team-bot/keyfile`；UI 只显示掩码。
- 非敏感变量：直接注入 bot 子进程环境。
- 敏感变量（数据库密码、SSH 密钥、平台账号默认敏感）：不进子进程环境，bot 通过 team-bot MCP 工具 `get_secret(name)` 读取，该调用属危险动作，走确认卡片（可 bypass）。

## 9. 聊天与项目

- **私聊**：用户 ↔ 单个 bot，委派任务。
- **群聊**：必须绑定项目；成员为真人与 bot；全员可见上下文；@ 通知（站内 + Web Push）；bot 仅在被 @ 时响应（Q9=A）。
- **项目**：快捷创建于 `~/.team-bot/projects/<name>`（数据目录下，与代码分开） 并 `git init`；可挂多个本地 repo；bot 在每个群绑定一个或多个 repo，并有群级（项目级）环境变量、定时任务、repo 配置。一个 bot 可同时在多个群。
- 所有会话与项目/repo 绑定；私聊可选绑定项目。
- **翻聊天记录**：bot 每轮只收到上次之后的新消息（最近 30 条、3 万字以内全文给出，更早的只给编号区间）。缺上下文时（中途被拉进来、「按上面说的」等），bot 用 team-bot MCP 工具自己找：`search_chat`（关键词）、`read_chat_history`（按 `before_id` 往前翻页）、`read_message`（单条全文、附件、其他 bot 的工具调用与思考过程）。可见范围与群里的真人一致：整个会话，包括 bot 入群前和「新话题」之前的消息；`get_secret` 等私密工具的输入输出本就不落库，也不会读到。系统提示词里写明了先翻记录、再追问。
- **图表回复（OpenUI）**：bot 的回复涉及数据统计和分析时，可以在 Markdown 里写一个 ```` ```openui-lang ```` 代码块，前端用 [OpenUI](https://github.com/thesysdev/openui)（`@openuidev/react-lang` + `react-ui`）渲染成图表、指标卡和表格。只开放展示类组件（去掉表单、按钮等可交互组件）；写法说明放在每个 bot 的系统提示词里（约 1 万字），由 `node web/scripts/gen-openui-prompt.mjs` 从组件库生成到 `src/team_bot/chats/openui_prompt.md`，升级 OpenUI 后重新生成。渲染代码按需加载（约 530 kB gzip），只有含图表的回复才会下载；解析失败时退回显示源码。提示词要求图表纵向排列，适配手机。
- **分享链接**：聊天里勾选多条消息（最多 200 条）生成只读链接 `/s/<token>`，可选「登录用户可见」或「任何人可见」（公开链接连同附件免登录可看）。链接只包含选中消息的文字、附件和图表，不含 bot 的工具调用与思考过程；原消息删除后从分享页消失。创建者可在分享页随时停止分享，之后链接返回 404。
- **自动长期记忆**：按场景自动隔离并注入系统提示词，跨「新话题」、上下文压缩与会话重启持久保留：
  - **群聊 → 项目级记忆**（`scope=project`）：自动关联当前群的项目，同一项目下所有群聊与群内所有 bot 共享同一份项目记忆（架构决策、规范约定、环境/部署流程、踩坑结论等）。
  - **个人私聊 → bot 级记忆**（`scope=bot`）：按「用户 × Bot」严格隔离，仅当前用户与该 bot 的私聊可见（偏好、习惯、背景、长期事项等），多人共用公开或系统 bot 时互不泄露。
  - **双保险沉淀**：bot 可在对话中通过 team-bot MCP 工具（`save_memory`、`update_memory`、`delete_memory`、`list_memories`）自主维护；同时每轮对话结束后（防抖合并）以及压缩上下文、开启新话题时，由「后台助手」异步检查新增对话并补提炼遗漏的长期记忆。ACP 驱动续接会话且记忆变更时自动下发 `<memory_update>` 同步。
  - **界面管理**：聊天顶栏「记忆」按钮（含手动「从对话提炼」）、项目页「项目记忆」按钮、Bot 详情页「个人私聊记忆」卡片均支持查看、搜索、新增、编辑与删除，并随 WebSocket `memory.updated` 实时刷新。

## 10. 定时任务（Q21=A）

- 用户一句话描述 → 系统工具 bot（设置中指定 harness 与模型，默认 claude）解析为 `{cron, timezone, instruction}` → 展示给用户确认/手改 cron → 保存。
- 全局任务结果发到 bot 与所有者的私聊；项目任务结果发到对应群聊。
- APScheduler 执行，任务定义持久化在数据库，重启后恢复。

## 11. bot 邮件（Q24=A）

- bot 可配自有 SMTP；未配则使用实例 SMTP 代发（发件人显示 bot 名）。
- 由 team-bot MCP 工具 `send_email` 提供，属危险动作，走确认卡片。收信不做。

## 12. 移动端与远程访问（Q22=A）

- 响应式布局 + PWA（可添加到主屏）+ Web Push（@ 提醒、待确认卡片）。
- `team-bot start --tunnel`：调用 cloudflared 生成公网地址。

## 13. 安全备注

- PRD 中出现的图像生成 key 不进入代码与仓库，通过 `.env` / 设置页配置；建议轮换该 key。
- bot 以服务器系统用户身份直接运行，安全边界依赖 §5 硬拦截与 §4.4 路径限制；部署到多人云端时请使用专用系统用户。
- 引用他人 bot 会带上所有者的非敏感环境变量；敏感变量每次读取都需确认。

## 14. 数据模型（概要）

`users`、`email_verifications`、`bots`（owner、visibility、allow_reference、harness、model、effort、api_key_override、prompt…）、`bot_specs`（多对多）、`specs`、`env_vars`（scope、encrypted_value、sensitive）、`bot_env_bindings`、`projects`、`repos`、`chats`（type=dm/group、project_id、memory_cursor）、`chat_members`（user 或 bot、memory_digest）、`chat_bot_bindings`（repos、项目级 env、driver_session_id）、`messages`、`attachments`、`memories`（scope=project/bot、project_id、user_id、bot_id、category、title、content、source）、`approvals`、`bypass_grants`、`danger_rules`、`schedules`、`audit_logs`、`push_subscriptions`、`shares`（token、visibility、message_ids、revoked_at）、`settings`。

## 15. 里程碑（各在 `feat/*` 分支，带 pytest / vitest，确认后合并）

| # | 内容 |
|---|---|
| M1 | 工程骨架：uv 项目、FastAPI、Alembic、React/Vite/Tailwind、Typer CLI `team-bot start`、CI 基础 |
| M2 | 账号：注册、验证（SMTP / 控制台 / 管理员）、登录、JWT |
| M3 | 规范市场 + 环境变量（加密、敏感标记） |
| M4 | harness 驱动层：driver 接口、claude 与 codex 驱动、CLI 探测、模型/强度目录、事件流 |
| M5 | bot 市场：创建/配置/公开/fork/引用、AI 头像 |
| M6 | 私聊：会话映射、流式输出、文档上传、中断 |
| M7 | 项目与群聊：repo 绑定、工作目录、@ 提醒 |
| M8 | 危险动作：permission broker、确认卡片、bypass、team-bot MCP（get_secret 等）、审计 |
| M9 | 定时任务 + bot 发信 |
| M10 | 预置 bot（创建员、规范师）+ ACP 通用驱动 |
| M11 | PWA、Web Push、`--tunnel`、Docker Compose 云端部署、文档 |
