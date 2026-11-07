# team-bot 设计文档 v1.0

> 来源：`prd/需求文档 v1.0.md` + 设计访谈（Q1–Q26）结论。本文档确认后作为实现基线。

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
| 危险动作 | 确认卡片（软约束）+ bypass 授权 |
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
- harness 直连本地 CLI（v1 全部经 HarnessRouter）

## 2. 技术栈

| 层 | 选型 |
|---|---|
| 后端 | Python 3.12（uv 管理）、FastAPI、SQLAlchemy 2 + Alembic、Pydantic v2 |
| 实时 | WebSocket（FastAPI 原生） |
| 调度 | APScheduler（进程内） |
| 前端 | React + Vite + TypeScript + Tailwind，PWA（vite-plugin-pwa） |
| CLI | Typer |
| 数据库 | SQLite（默认）/ Postgres（云端） |
| 文件存储 | 本地目录 / S3 兼容 |
| Agent 执行 | HarnessRouter（Docker，由 team-bot 托管或外接） |
| 代码风格 | Google Python Style Guide（docstring、注释）；前端 Google TS Style |
| UI 设计 | ui-ux-pro-max-skill 指导设计；插画/头像用图像生成服务 |

## 3. 架构

```
 手机/浏览器 (PWA)
        │ HTTPS + WebSocket
 ┌──────▼───────────────────────────────────────────┐
 │ team-bot server (FastAPI)                        │
 │  auth · market · specs · envvars · chats · files │
 │  scheduler · approvals · mailer · hr-client      │
 │  repo-sync (写回本地 repo)                        │
 └──────┬──────────────────────┬────────────────────┘
        │ SQL                  │ HTTP (UHP / Responses API, SSE)
   SQLite/Postgres     ┌───────▼──────────────────────┐
                       │ HarnessRouter (Docker)       │
                       │  gateway · runner · sessions │
                       │  /env/<project> 只读挂载      │
                       └──────────────────────────────┘
 本地项目目录 ~/team-bot/projects/<name>  ──bind mount(ro)──▶ HR Environment
```

- 所有组件运行在同一台机器（本地电脑或云主机）；远程访问通过公网部署或 `--tunnel`（cloudflared）。

## 4. HarnessRouter 集成

### 4.1 生命周期与配置（Q15=A）

- `team-bot start` 默认托管 HR：生成 `~/.team-bot/hr.env`，以 docker compose 拉起 HR 容器，并把项目根目录只读挂载进容器。
- 也支持外接已有 HR：设置页填写 HR 地址 + API key。
- 模型厂商 key：在 team-bot 设置页填写 → 写入 `hr.env`（`HR_SECRET_GLOBAL_HARNESS_CONN_*` / `POLICY_*`）→ 重启 HR 容器。提供"导入本机 key"按钮：读取 `ANTHROPIC_API_KEY`、`OPENAI_API_KEY`、`~/.codex/auth.json` 中的 API key（订阅登录态不可用，界面明示）。
- harness 下拉、模型下拉、思考强度：来自 `GET /v1/harnesses`、`GET /v1/harnesses/{id}/models`；强度使用 `reasoning.effort`（none…xhigh），展示 HR 返回的实际生效档位。

### 4.2 会话映射

- 每个 **(bot, 会话)** 对应一个 HR harness + 一个 HR session：
  - harness 承载：系统提示词（bot 描述 + 规范内容 + 危险动作规则 + 生效 bypass）、默认模型、`env`（环境变量，敏感值走 `vault:` 引用）、Environment（项目 repo）。
  - bot 配置/规范/环境变量变更时，`PUT /v1/harnesses/{id}` 同步。
- 被 @ 时：把该 bot 上次回复以来的群消息（`发言人: 内容`）+ 本次请求作为输入，`previous_response_id` 续接，SSE 流式回传前端。
- 上传文档：存储后经 `POST /v1/files` 作为 `input_file` 交给 bot。

### 4.3 Repo 同步（Q16=B）

1. 项目目录只读挂载进 HR，作为该项目的 Environment（`/env/<slug>`）。
2. 每轮开始前：检测 repo 是否变化（git HEAD + 工作区指纹），变化则触发 Environment 重建；重建过慢时降级为增量上传到 session 工作区。
3. bot 在 session 工作区产出；每轮结束后 team-bot 拉取改动，**仅写回该 bot 在本群绑定的 repo**，在聊天中展示 diff 摘要。
4. 写回中包含删除文件、或覆盖本地未提交改动 → 由代码强制弹确认卡片（不依赖 bot 自觉）。

## 5. 危险动作与审批（Q12=A, Q13=A, Q14=B, Q17=B, Q25）

- **默认危险清单**：删除文件/目录、git push / 强推、数据库 DDL 或批量 DML、远程服务器执行命令、发邮件、对外 HTTP 写请求、安装依赖、读取敏感环境变量。bot 级、项目级可增删规则。
- **执行方式（软约束）**：清单与当前生效 bypass 写入系统提示词；bot 遇到清单动作时以 `input_request(kind=confirm)` 结束本轮 → team-bot 渲染确认卡片 → 任一群内真人（私聊中为该用户）批准/拒绝 → `input_response` 续跑。
- **bypass**：授予维度 = 人 × bot × 群聊 × 动作类别，可设有效期、可撤销；生效中的 bypass 在提示词中声明"此类无需确认"。
- **硬检查**：仅 §4.3 写回本地 repo 的删除/覆盖由代码强制确认。
- 所有确认、bypass 授予/撤销写审计日志。

## 6. 账号（Q5=A, Q19=C）

- 邮箱 + 密码（argon2 哈希），JWT（access + refresh），强制邮件验证。
- 第一个注册用户为管理员且免验证。
- 未配置 SMTP 时：验证链接打印到服务端控制台；管理员也可在后台手动通过。

## 7. 市场

### 7.1 bot 市场（Q6=A, Q7=C, Q18=B, Q23=A）

- 公开范围：本实例内所有用户；预留导入/导出 JSON。
- **fork**：复制为自己的 bot，配置独立，环境变量需自行绑定。
- **引用**：直接把他人公开 bot 拉进群聊，使用所有者的规范、模型配置及所有者的 bot 级环境变量 + 当前群项目级环境变量。所有者可按 bot 开关"允许被引用"，开关旁醒目提示凭据泄露风险。
- bot 配置项：名称、头像（可 AI 生成）、邮箱/SMTP（选填）、描述、harness、模型、思考强度、规范（多选）、环境变量（多选）、定时任务、危险清单增删、公开/引用开关。
- **预置 bot**：bot 创建员（工具 `create_bot`）、bot 规范师（工具 `create_spec` / `update_spec`），均先生成草稿卡片，用户确认后落库。工具通过 team-bot 暴露给 HR 的远程 MCP 服务提供。

### 7.2 规范市场

- 规范 = 标题 + 分类（需求文档 / 数据分析报告 / 编程…）+ Markdown 正文 + 可见性。
- 预置若干模板规范；bot 挂载规范后，规范正文注入系统提示词。

## 8. 环境变量（Q8=A）

- 作用域：用户全局 / 项目级；可绑定到 bot（全局）或 bot 在某群（项目级）。
- AES-GCM 加密落库，主密钥来自 `TEAM_BOT_SECRET` 或首启生成的 `~/.team-bot/keyfile`；UI 只显示掩码。
- 敏感标记（数据库密码、SSH 密钥、平台账号默认敏感）：敏感值经 HR vault（`PUT /v1/mcp-secrets/{ref}` + `vault:` 引用）注入，HR 会在输出与记录中脱敏；非敏感值直接写入 harness `env`。

## 9. 聊天与项目

- **私聊**：用户 ↔ 单个 bot，委派任务。
- **群聊**：必须绑定项目；成员为真人与 bot；全员可见上下文；@ 通知（站内 + Web Push）；bot 仅在被 @ 时响应（Q9=A）。
- **项目**：快捷创建于 `~/team-bot/projects/<name>` 并 `git init`；可挂多个本地 repo；bot 在每个群绑定一个或多个 repo，并有群级（项目级）环境变量、定时任务、repo 配置。一个 bot 可同时在多个群。
- 所有会话与项目/repo 绑定；私聊可选绑定项目。

## 10. 定时任务（Q21=A）

- 用户一句话描述 → 系统工具 harness（经 HR，模型可在设置中指定）解析为 `{cron, timezone, instruction}` → 展示给用户确认/手改 cron → 保存。
- 全局任务结果发到 bot 与所有者的私聊；项目任务结果发到对应群聊。
- APScheduler 执行，任务定义持久化在数据库，重启后恢复。

## 11. bot 邮件（Q24=A）

- bot 可配自有 SMTP；未配则使用实例 SMTP 代发（发件人显示 bot 名）。
- 发信属于危险动作，走确认卡片。收信不做。

## 12. 移动端与远程访问（Q22=A）

- 响应式布局 + PWA（可添加到主屏）+ Web Push（@ 提醒、待确认卡片）。
- `team-bot start --tunnel`：调用 cloudflared 生成公网地址。

## 13. 安全备注

- PRD 中出现的图像生成 key 不进入代码与仓库，通过 `.env` / 设置页配置；建议轮换该 key。
- 软约束下，bot 可读到注入沙箱的凭据明文；HR 仅对记录脱敏。文档与 UI 中对此明示。

## 14. 数据模型（概要）

`users`、`email_verifications`、`bots`（owner、visibility、allow_reference、harness、model、effort、prompt…）、`bot_specs`（多对多）、`specs`、`env_vars`（scope、encrypted_value、sensitive）、`bot_env_bindings`、`projects`、`repos`、`chats`（type=dm/group、project_id）、`chat_members`（user 或 bot）、`chat_bot_bindings`（repos、项目级 env、hr_harness_id、hr_session_id、last_response_id）、`messages`、`attachments`、`approvals`、`bypass_grants`、`danger_rules`、`schedules`、`audit_logs`、`push_subscriptions`、`settings`。

## 15. 里程碑（各在 `feat/*` 分支，带 pytest / vitest，确认后合并）

| # | 内容 |
|---|---|
| M1 | 工程骨架：uv 项目、FastAPI、Alembic、React/Vite/Tailwind、Typer CLI `team-bot start`、CI 基础 |
| M2 | 账号：注册、验证（SMTP / 控制台 / 管理员）、登录、JWT |
| M3 | 规范市场 + 环境变量（加密、敏感标记） |
| M4 | HR 集成：托管容器、设置页 key 管理与导入、harness/模型列表 |
| M5 | bot 市场：创建/配置/公开/fork/引用、AI 头像 |
| M6 | 私聊：HR 会话映射、SSE 流式、文档上传 |
| M7 | 项目与群聊：repo 挂载、Environment 重建、写回 + diff、@ 提醒 |
| M8 | 危险动作：确认卡片、bypass、写回硬检查、审计 |
| M9 | 定时任务 + bot 发信 |
| M10 | 预置 bot（创建员、规范师）+ 远程 MCP 工具 |
| M11 | PWA、Web Push、`--tunnel`、Docker Compose 云端部署、文档 |
