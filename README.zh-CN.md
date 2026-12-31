# team-bot

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12%2B-3776AB.svg)](pyproject.toml)
[![Node.js](https://img.shields.io/badge/node-20%2B-339933.svg)](web/package.json)

[English](README.md) | 简体中文

像真人同事一样加入团队日常协作的 AI Bot：支持单聊和项目群聊，并直接调用你本机或服务器上已有的 Agent CLI（`claude`、`codex` 以及各类 ACP 兼容 Agent）在代码仓库中干活。

![项目群聊多 Bot 协作与工具调用轨迹](docs/screenshots/chat.png)

| 多 Agent CLI 的 Bot 市场 | 项目级共享长期记忆 |
| :---: | :---: |
| ![Bot 市场](docs/screenshots/bots.png) | ![项目记忆](docs/screenshots/memory.png) |

## 核心特性

- **真正的多人多 AI 协同** — 支持私聊和绑定项目、代码仓库的群聊；多名团队成员与多个不同职责的 Bot 共享同一份对话上下文，当任务需要其他同事辅助判断或拍板时，直接在群里接着和 Bot 交互即可，告别个人单干。
- **群聊多 Bot 自动查找上下文** — 群聊中多个 Bot 会自动获取并衔接各自所需的上下文（同事发言、其他 Bot 的回复、关联仓库与项目记忆），无需手动来回复制粘贴；支持按 Bot 隔离 `git worktree`、展开思考与工具调用轨迹、引用、搜索、撤回、上下文压缩和对话分享链接。
- **项目级仓库、环境变量、Skill 与定时任务配置** — 每个 Bot 均可灵活配置项目级 Repo、分组加密环境变量、Skill / Claude Code 插件以及自然语言定时任务；内置 **Skill 助手** 与 **Bot 创建员**，支持从本机目录、GitHub、npm、skills.sh 或本地上传导入扩展。
- **多 Harness、多模型与多账号，切换引擎自动交接上下文** — 一套界面统一管理 10 种 Agent CLI、模型/推理档位以及多个共享账号池（支持后台一键安装）；对话中途切换 Harness 时，会话上下文自动衔接交接，不丢前文。
- **项目级 + 个人级长期记忆** — 项目群聊共享项目记忆、私聊独立沉淀个人记忆；支持 Bot 自主通过 MCP 记录要点、后台静默自动提炼与去重合并，也支持在面板中随时查看和编辑。
- **智能 UI、报表可视化与飞书会议日历** — 支持通过 `openui-lang`（[OpenUI](https://github.com/thesysdev/openui)）在对话中直接渲染交互式智能 UI 与数据报表；发送飞书会议或妙记链接即可自动跟踪并在会后拉取纪要与逐字稿，在内置日历页统一管理。
- **纯 Web 应用，本机部署 + Tailscale 手机端 App 体验** — 无需安装桌面客户端，直接跑在个人电脑或云服务器上；配合 `--tailscale` 一键开启安全 HTTPS 地址，在手机「添加到主屏幕」即可像原生 App 一样随时随地使用并接收推送提醒。
- **高危操作审批、加密凭证与审计日志** — 触发高危命令或敏感改动时自动在聊天内弹出审批卡片，支持按项目/Bot 定制风控规则并留存完整审计日志；API Key 与环境变量加密落盘，服务端日志自动脱敏。

## 支持的 Agent Harness

| Harness | CLI / 接入方式 | Harness | CLI / 接入方式 |
|---|---|---|---|
| **Claude Code** | `claude` (SDK) | **OpenCode** | `opencode acp` |
| **Codex** | `codex` (App Server) | **Kimi Code** | `kimi acp` |
| **Gemini CLI** | `gemini --experimental-acp` | **DeepSeek Harness** | `dsh acp` |
| **Antigravity** | `agy acp` | **CodeBuddy Code** | `codebuddy --acp` |
| **Qwen Code** | `qwen --acp` | **ZCode** | `zcode-acp-server` |

至少安装一个 Harness 即可使用。管理员可在 **系统设置 → Harness**（或在 Bot 编辑页）一键安装缺失的 CLI：点击「安装」后会在服务端执行 `npm install -g …` 并实时显示日志，安装完只需完成一次登录或配置 API Key（如运行一次 `claude` 或设置 `DEEPSEEK_API_KEY`）。如果 npm 无法写入全局目录，页面会给出具体修复指引。

## 快速开始

环境要求：**macOS 或 Linux**、**Node.js 20+**（macOS 缺失时安装脚本会通过 Homebrew 自动安装），其余依赖均自动装好。

```sh
git clone https://github.com/Cobe-Lin/team-bot.git && cd team-bot
./scripts/install.sh         # 按需安装 uv、配置 `team-bot` 命令并构建前端界面
team-bot start               # 启动在 http://127.0.0.1:8765，首个注册账号自动成为管理员
```

- 只要前端构建产物不存在或源码有更新，`team-bot start` 会自动重新构建 Web 界面（传入 `--no-build` 可跳过），所以 `git pull` 之后直接重启即可。
- 运行 `team-bot doctor` 可一键检查 Python、Node.js、前端构建以及所有 Harness 状态，并给出缺失项修复提示。

## 手机访问与 PWA

Web 界面支持作为 PWA 安装到桌面或手机主屏幕。点击侧边栏用户名旁的小铃铛即可开启浏览器推送，在收到审批请求、Bot 草稿确认或群聊 `@` 提及时提醒。Web Push 需要 HTTPS（或 `localhost`）环境，首次启动时会自动在 `TEAM_BOT_HOME/vapid.pem` 生成 VAPID 密钥。

如果服务运行在自己的电脑上（云端部署已有独立地址，无需以下配置），内置了两种快捷手机访问方式：

**Tailscale（推荐）**—— 固定 `https://<computer>.<tailnet>.ts.net` 地址，仅限你自己的设备访问：

```sh
uv run team-bot start --tailscale
```

在电脑和手机上安装 [Tailscale](https://tailscale.com/download) 并登录同一账号（macOS 可执行 `brew install --cask tailscale-app`）。首次运行时，team-bot 会打印开启 Tailscale Serve 的一次性授权链接；打开授权后，在手机浏览器访问该地址并选择「添加到主屏幕」即可安装带推送提醒的 PWA。停止 team-bot 时会自动移除 Serve 配置，本机仍可继续用 `http://127.0.0.1:<port>`。若本机 443 端口已被占用（如 Rancher Desktop 或 Docker ingress），地址会自动切换至 `:8443` 并在控制台打印。

**Cloudflare Quick Tunnel**—— 无需在手机装任何客户端，直接获取公网临时链接：

```sh
uv run team-bot start --tunnel
```

启动 [Cloudflare Quick Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/) 并打印公网 `https://….trycloudflare.com` 地址（未设置 `TEAM_BOT_PUBLIC_URL` 时，邮件链接也会使用该地址）。需提前安装 `cloudflared`（如 `brew install cloudflared`），每次重启后域名会变更。

## macOS 桌面客户端

在 macOS 13+ 上，你也可以将 `team-bot` 一键打包为原生 Swift + WebKit 桌面应用（`Team Bot.app`）及**自带独立 Python 3.12 运行时、后端依赖与前端构建产物**的可分发 `.dmg` 安装包——接收者无需安装 Python、`uv` 或 Node.js，拖入 `/Applications` 双击即用：

```sh
./scripts/build_macos_dmg.sh            # 构建 dist/Team Bot.app 与 dist/Team-Bot-<version>-<arch>.dmg
./scripts/build_macos_dmg.sh --install  # 构建并同时安装到本机 /Applications/Team Bot.app
```

主要特性（详见 [macos/README.md](macos/README.md)）：

- **本机后台智能复用与托管** — 若本机已有运行中的 `127.0.0.1:8765` 服务直接无冲突连接；未运行时自动拉起内置后端并在退出时回收。
- **多服务器 0ms 秒切与跨服感知** — 支持添加/编辑多个团队或云端服务器（`⌘1` ~ `⌘9` 秒切），后台保持实时 WebSocket 连接并在工具栏展示跨服新消息红标与运行态绿点。
- **菜单栏常驻、局域网原生通知与可缩放分栏** — 点红叉 / `⌘W` 隐藏到后台保活；顶部菜单栏图标支持三态角标（红底未读数 > 绿色运行点 > 正常）；支持局域网明文 HTTP 下的 macOS 原生系统通知与剪贴板桥接，以及三栏自由拖拽缩放和左侧纯图标导航栏折叠（`⌘\`）。

## Docker 部署

```sh
cp .env.example .env          # 填写 POSTGRES_PASSWORD、密钥、SMTP 等配置
docker compose up -d --build  # 访问 http://localhost:8765
```

镜像内置 Web 界面、Postgres 支持以及 `claude`、`codex` CLI（传入 `--build-arg AGENT_CLIS=""` 可跳过 CLI 安装）。容器内 Bot 仅可访问挂载在 `/projects` 卷下的仓库；可通过 `docker compose exec app claude` / `codex login` 登录，或在 `.env` 中传入 `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`。如果希望 Bot 直接操作你宿主机上的代码目录，建议直接在宿主机运行 `team-bot`。

## 配置与账号

所有配置通过带 `TEAM_BOT_` 前缀的环境变量（或 `.env` 文件）读取。切勿将 API Key 提交到代码仓库，请放在 `.env`（已加入 `.gitignore`）或在管理员设置页中配置。

<details>
<summary>查看全部环境变量</summary>

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `TEAM_BOT_HOME` | `~/.team-bot` | 本地数据与状态目录（数据库、密钥、上传文件、日志） |
| `TEAM_BOT_DATABASE_URL` | `TEAM_BOT_HOME` 下的 SQLite | SQLAlchemy 数据库连接串；云端部署建议使用 Postgres |
| `TEAM_BOT_HOST` / `TEAM_BOT_PORT` | `127.0.0.1` / `8765` | 服务端监听地址与端口 |
| `TEAM_BOT_PUBLIC_URL` | `http://HOST:PORT` | 邮件链接使用的外部访问地址；以 `https://` 开头时启用安全 Cookie |
| `TEAM_BOT_SECRET_KEY` | 自动生成至 `TEAM_BOT_HOME/secret.key` | JWT 签名密钥 |
| `TEAM_BOT_ENCRYPTION_KEY` | 自动生成至 `TEAM_BOT_HOME/keyfile` | 32 字节 urlsafe-base64 密钥，用于加密 API Key、环境变量和 SMTP 密码 |
| `TEAM_BOT_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` | 未设置 / `587` | 实例 SMTP 配置；未配置时邮件内容直接打印到服务端控制台 |
| `TEAM_BOT_SMTP_STARTTLS` / `TEAM_BOT_SMTP_SSL` | `true` / `false` | SMTP 传输加密方式 |
| `TEAM_BOT_PROJECTS_ROOT` | `~/.team-bot/projects` | 快速创建项目的默认根目录 |
| `TEAM_BOT_WEB_DIST` | `web/dist` | 挂载在 `/` 的前端构建目录 |
| `TEAM_BOT_IMAGE_API_BASE` / `_KEY` / `_MODEL` | 未设置 | 生成 AI 头像的 OpenAI 兼容图像 API（管理员设置页配置优先级更高） |
| `TEAM_BOT_LOGIN_RATE_LIMIT` | `10` | 同一邮箱 + IP 每 15 分钟允许的登录失败次数（设为 `0` 关闭限流） |
| `TEAM_BOT_MAX_TURNS` | `8` | 全局最大并发 Bot 回复数（设为 `0` 不限制） |
| `TEAM_BOT_FAKE_HARNESS` | `false` | 注册脚本化的 `fake` Agent，便于在无真实 CLI 时联调前端 |

</details>

**账号与验证：** 首个注册账号自动成为管理员且无需邮箱验证；后续账号需完成邮箱验证。未配置 SMTP 时，验证链接会打印在服务端控制台，管理员也可在 **用户管理** 页面手动通过，或执行 `team-bot verify-user EMAIL`。

## 本地开发与测试

```sh
# 安装依赖并启动前后端热更新
uv sync && pnpm -C web install
uv run team-bot start        # 后端监听 :8765
pnpm -C web dev              # 前端热更新监听 :5173（自动将 /api 代理到后端）

# 代码检查与单测
uv run pytest && uv run ruff check . && uv run ruff format --check .
pnpm -C web lint && pnpm -C web test
```

- **技术栈：** 后端采用 FastAPI + SQLAlchemy / Alembic（SQLite 或 PostgreSQL）+ APScheduler + MCP Proxy；前端采用 React 19 + TypeScript + Vite + Tailwind CSS + WebSocket。
- **代码规范：** 遵循 Google 风格规范（Python docstring 由 ruff 的 `pydocstyle` 检查），详细架构设计见 [docs/design.md](docs/design.md)。
- **图表渲染（OpenUI）：** Bot 回复中的 `openui-lang` 代码块通过 [OpenUI](https://github.com/thesysdev/openui) 渲染；升级 `@openuidev/*` 后运行 `node web/scripts/gen-openui-prompt.mjs` 重新生成语法说明。

## 开源协议

Apache-2.0
